"""Linking, syncing and reading through the API, against a fake Enable Banking."""

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from people import forget_nobodys_connections
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from starlette.requests import Request

from hubnisio.core.auth import Principal, get_principal
from hubnisio.core.crypto import SecretBox
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import User
from hubnisio.finance import api as finance_api
from hubnisio.finance import leaving, sync
from hubnisio.finance.alerts import joint_alerts
from hubnisio.finance.ingest.apply import APPLY_FAILED
from hubnisio.finance.ingest.renormalize import renormalize_account
from hubnisio.finance.linking import complete_connection, session_id_context
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    Connection,
    ConnectionStatus,
    Counterparty,
    ProviderAccount,
    ProviderPayload,
    SyncRun,
    SyncStatus,
    Transfer,
)
from hubnisio.finance.providers.enable_banking.client import EnableBankingClient
from hubnisio.jobs import app as job_app
from hubnisio.main import app

pytestmark = pytest.mark.anyio

APP_ID = "app-test"
BOX = SecretBox({1: bytes(range(32))})
TODAY = datetime.now(UTC).date()
IBAN_1 = "PT50000201231234567890154"
IBAN_2 = "PT50000201231234567890155"


@pytest.fixture(scope="module")
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def ok(body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=body)


def failure(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"message": "Failed", "code": status, "error": code})


def bank_account(uid: str, identification_hash: str, iban: str) -> dict[str, Any]:
    return {
        "uid": uid,
        "identification_hash": identification_hash,
        "account_id": {"iban": iban},
        "currency": "EUR",
        "cash_account_type": "CACC",
        "product": "Conta à Ordem",
        "name": "Ana Exemplo",
    }


def balance(balance_type: str, amount: str) -> dict[str, Any]:
    return {"balance_type": balance_type, "balance_amount": {"currency": "EUR", "amount": amount}}


def tx(
    reference: str | None,
    amount: str,
    days_ago: int,
    *,
    status: str = "BOOK",
    direction: str = "DBIT",
    text: str = "COMPRA SUPERMERCADO",
) -> dict[str, Any]:
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    item: dict[str, Any] = {
        "transaction_amount": {"currency": "EUR", "amount": amount},
        "credit_debit_indicator": direction,
        "status": status,
        "transaction_date": day,
        "remittance_information": [text],
    }
    if status == "BOOK":
        item["booking_date"] = day
    if reference:
        item["entry_reference"] = reference
    return item


@dataclass
class FakeBank:
    """Enable Banking as the hub sees it: answers by path and records every request.
    Transactions come in pages of two, joined by continuation keys."""

    session_accounts: list[dict[str, Any]]
    balances: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    transactions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    errors: dict[str, httpx.Response] = field(default_factory=dict)  # path -> one-off error
    requests: list[httpx.Request] = field(default_factory=list)
    sessions_created: int = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if (error := self.errors.pop(path, None)) is not None:
            return error
        if path == "/aspsps":
            return ok(
                {
                    "aspsps": [
                        {
                            "name": "Banco BPI",
                            "country": "PT",
                            "maximum_consent_validity": 180 * 86400,
                            "psu_types": ["personal"],
                        },
                        {"name": "Banco Empresas", "country": "PT", "psu_types": ["business"]},
                    ]
                }
            )
        if path == "/auth":
            return ok({"url": "https://bank.test/authorize", "authorization_id": "a1"})
        if path == "/sessions":
            self.sessions_created += 1
            return ok(
                {
                    "session_id": f"session-{self.sessions_created}",
                    "accounts": self.session_accounts,
                    "aspsp": {"name": "Banco BPI", "country": "PT"},
                    "psu_type": "personal",
                    "access": {
                        "valid_until": (datetime.now(UTC) + timedelta(days=179)).isoformat()
                    },
                }
            )
        if path.startswith("/sessions/"):
            return ok({})
        match = re.fullmatch(r"/accounts/([^/]+)/(balances|transactions)", path)
        if match is not None:
            uid, kind = match.groups()
            if kind == "balances":
                return ok({"balances": self.balances.get(uid, [])})
            items = self.transactions.get(uid, [])
            start = int(request.url.params.get("continuation_key", "0"))
            following = str(start + 2) if start + 2 < len(items) else None
            return ok({"transactions": items[start : start + 2], "continuation_key": following})
        return httpx.Response(404, json={"message": "Unknown", "error": "NOT_FOUND"})

    def calls(self, pattern: str) -> list[httpx.Request]:
        return [request for request in self.requests if re.fullmatch(pattern, request.url.path)]

    def state(self, index: int = -1) -> str:
        return json.loads(self.calls("/auth")[index].content)["state"]


@dataclass(frozen=True)
class People:
    owner: Principal  # Ana
    member: Principal  # Rui


@pytest.fixture
async def people(migrated_database: str) -> People:
    async with get_sessionmaker()() as session, session.begin():
        ana = User(email=f"ana-{uuid.uuid4().hex[:8]}@example.com", display_name="Ana")
        rui = User(email=f"rui-{uuid.uuid4().hex[:8]}@example.com", display_name="Rui")
        session.add_all([ana, rui])
        await session.flush()
        result = People(
            owner=Principal(ana.id, is_admin=True),
            member=Principal(rui.id, is_admin=False),
        )
    return result


@dataclass
class Hub:
    bank: FakeBank
    jobs: InMemoryConnector
    private_key: rsa.RSAPrivateKey

    def client(self) -> EnableBankingClient:
        return EnableBankingClient(
            APP_ID, self.private_key, transport=httpx.MockTransport(self.bank)
        )

    @asynccontextmanager
    async def api(self, principal: Principal) -> AsyncIterator[httpx.AsyncClient]:
        app.dependency_overrides[get_principal] = lambda: principal
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.pop(get_principal, None)

    async def link(self, principal: Principal) -> dict[str, Any]:
        async with self.api(principal) as client:
            started = await client.post(
                "/api/finance/connections", json={"institution_name": "Banco BPI", "country": "PT"}
            )
            assert started.status_code == 201, started.text
            completed = await client.post(
                "/api/finance/connections/complete",
                json={"code": "code-1", "state": self.bank.state()},
            )
            assert completed.status_code == 200, completed.text
            return completed.json()

    async def sync(
        self, connection: dict[str, Any], trigger: sync.SyncTrigger = sync.SyncTrigger.SCHEDULED
    ) -> sync.SyncOutcome:
        return await sync.sync_connection(
            uuid.UUID(connection["id"]), trigger=trigger, client_factory=lambda _: self.client()
        )


@pytest.fixture
def hub(private_key: rsa.RSAPrivateKey) -> Iterator[Hub]:
    bank = FakeBank(
        session_accounts=[
            bank_account("uid-1", "hash-1", IBAN_1),
            bank_account("uid-2", "hash-2", IBAN_2),
        ]
    )
    jobs = InMemoryConnector()
    hub = Hub(bank, jobs, private_key)

    async def banking() -> AsyncIterator[EnableBankingClient]:
        async with hub.client() as client:
            yield client

    async def opened() -> EnableBankingClient:
        return hub.client()

    app.dependency_overrides[finance_api.get_enable_banking] = banking
    app.dependency_overrides[finance_api.bank_opener] = lambda: opened
    app.dependency_overrides[finance_api.get_box] = lambda: BOX
    finance_api._bank_cache.clear()  # pyright: ignore[reportPrivateUsage]
    with job_app.replace_connector(jobs):
        yield hub
    app.dependency_overrides.clear()


async def account_for(connection: dict[str, Any], uid: str) -> uuid.UUID:
    async with get_sessionmaker()() as session:
        account_id = await session.scalar(
            select(ProviderAccount.account_id).where(
                ProviderAccount.connection_id == uuid.UUID(connection["id"]),
                ProviderAccount.provider_account_uid == uid,
            )
        )
    assert account_id is not None
    return account_id


async def test_link_sync_and_read(hub: Hub, people: People) -> None:
    ana = people.owner
    async with hub.api(ana) as client:
        banks = (await client.get("/api/finance/banks", params={"country": "PT"})).json()
    assert [bank["name"] for bank in banks] == ["Banco BPI"]  # business-only banks left out

    connection = await hub.link(ana)

    auth = json.loads(hub.bank.calls("/auth")[0].content)
    assert auth["redirect_url"] == "https://localhost:5173/finance/connections/callback"
    consent = datetime.fromisoformat(auth["access"]["valid_until"]) - datetime.now(UTC)
    assert timedelta(days=179) < consent < timedelta(days=180)
    assert connection["status"] == "active"
    assert len(connection["account_ids"]) == 2
    (job,) = hub.jobs.jobs.values()
    assert job["task_name"] == "finance:sync_connection"
    assert job["args"]["trigger"] == "initial"

    async with get_sessionmaker()() as session:
        row = await session.get_one(Connection, uuid.UUID(connection["id"]))
        assert row.session_id_encrypted is not None
        assert BOX.decrypt(row.session_id_encrypted, session_id_context(row.id)) == "session-1"
        payload = await session.scalar(
            select(ProviderPayload).where(
                ProviderPayload.connection_id == row.id, ProviderPayload.kind == "session"
            )
        )
        assert payload is not None
        assert "session-1" not in json.dumps(payload.response)

    hub.bank.balances["uid-1"] = [balance("CLBD", "100.00"), balance("ITAV", "90.00")]
    hub.bank.transactions["uid-1"] = [
        tx("R1", "10.00", 3),
        tx("R2", "5.00", 2),
        tx("R3", "2100.00", 1, direction="CRDT", text="SALARIO OUTUBRO"),
        tx(None, "3.50", 0, status="PDNG"),
    ]
    outcome = await hub.sync(connection, sync.SyncTrigger.INITIAL)

    assert (outcome.succeeded, outcome.failed) == (2, 0)
    transaction_calls = hub.bank.calls(r"/accounts/.+/transactions")
    assert {call.url.params["strategy"] for call in transaction_calls} == {"longest"}
    assert len(hub.bank.calls("/accounts/uid-1/transactions")) == 2  # two pages

    async with hub.api(ana) as client:
        accounts = (await client.get("/api/finance/accounts")).json()
        (with_balance,) = [account for account in accounts if account["balance"]]
        assert with_balance["balance"]["balance_type"] == "ITAV"  # spendable first
        assert with_balance["balance"]["amount"] == "90.0000"
        assert with_balance["iban_masked"] == "PT50 •••• 0154"
        assert with_balance["name"] == "Conta à Ordem"

        items: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"limit": 2} | ({"cursor": cursor} if cursor else {})
            page = (await client.get("/api/finance/transactions", params=params)).json()
            items += page["items"]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert [item["amount"] for item in items] == ["-3.5000", "2100.0000", "-5.0000", "-10.0000"]

        found = await client.get("/api/finance/transactions", params={"q": "salario"})
        assert [item["amount"] for item in found.json()["items"]] == ["2100.0000"]
        pending = await client.get("/api/finance/transactions", params={"status": "pending"})
        assert [item["status"] for item in pending.json()["items"]] == ["pending"]

        reloaded = await client.post(
            "/api/finance/connections/complete",
            json={"code": "code-1", "state": hub.bank.state()},
        )
        assert reloaded.json()["id"] == connection["id"]
    assert hub.bank.sessions_created == 1
    assert len(hub.jobs.jobs) == 1

    await hub.sync(connection)
    latest = hub.bank.calls("/accounts/uid-1/transactions")[-1]
    expected_from = TODAY - timedelta(days=1) - sync.OVERLAP  # latest booked, minus two weeks
    assert latest.url.params["date_from"] == expected_from.isoformat()
    assert latest.url.params["strategy"] == "default"


async def test_the_same_account_linked_by_two_people_stays_apart(hub: Hub, people: People) -> None:
    """A bank sending the same account to both isn't enough to show one's data to the other: a
    joint account is shared only once both agree (ADR-0011). Until then each has a copy."""
    ana_connection = await hub.link(people.owner)
    hub.bank.session_accounts = [bank_account("uid-9", "hash-1", IBAN_1)]  # a new session's UID
    rui_connection = await hub.link(people.member)

    (his,) = rui_connection["account_ids"]
    assert his != str(await account_for(ana_connection, "uid-1"))
    async with get_sessionmaker()() as session:
        owners = set(
            await session.scalars(
                select(AccountOwner.user_id).where(AccountOwner.account_id == uuid.UUID(his))
            )
        )
    assert owners == {people.member.user_id}

    async with hub.api(people.member) as client:
        connections = (await client.get("/api/finance/connections")).json()
        accounts = (await client.get("/api/finance/accounts")).json()
    assert [connection["id"] for connection in connections] == [rui_connection["id"]]
    assert [account["id"] for account in accounts] == [his]


async def test_accounts_are_hidden_from_other_users(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)
    hub.bank.transactions["uid-1"] = [tx("R1", "10.00", 1)]
    await hub.sync(connection, sync.SyncTrigger.INITIAL)
    private_id = str(await account_for(connection, "uid-1"))
    url = f"/api/finance/accounts/{private_id}"

    async with hub.api(people.member) as client:
        refused = await client.patch(url, json={"display_name": "Mine"})
    assert refused.status_code == 404  # only owners can change an account

    async with hub.api(people.owner) as client:
        changed = await client.patch(url, json={"display_name": "Conta da Ana"})
    assert changed.status_code == 200
    assert changed.json()["name"] == "Conta da Ana"

    async with hub.api(people.member) as client:
        accounts = (await client.get("/api/finance/accounts")).json()
        everything = (await client.get("/api/finance/transactions")).json()
        targeted = await client.get("/api/finance/transactions", params={"account_id": private_id})
    assert private_id not in [account["id"] for account in accounts]
    assert everything["items"] == []
    assert targeted.json()["items"] == []

    async with hub.api(people.owner) as client:
        own = (await client.get("/api/finance/transactions")).json()
    assert len(own["items"]) == 1


async def test_an_ended_session_expires_the_connection(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)
    hub.bank.errors["/accounts/uid-1/balances"] = failure(401, "EXPIRED_SESSION")

    outcome = await hub.sync(connection)

    assert outcome.session_ended
    assert hub.bank.calls("/accounts/uid-2/.*") == []  # no point trying the other account
    async with hub.api(people.owner) as client:
        (listed,) = (await client.get("/api/finance/connections")).json()
        retry = await client.post(f"/api/finance/connections/{connection['id']}/sync")
    assert (listed["status"], listed["last_error"]) == ("expired", "EXPIRED_SESSION")
    assert retry.status_code == 409


async def test_a_rate_limit_fails_that_account_only(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)
    hub.bank.errors["/accounts/uid-1/transactions"] = failure(429, "ASPSP_RATE_LIMIT_EXCEEDED")

    outcome = await hub.sync(connection)

    assert outcome.rate_limited
    assert (outcome.succeeded, outcome.failed) == (1, 1)
    async with get_sessionmaker()() as session:
        failed = await session.scalar(
            select(SyncRun).where(
                SyncRun.account_id == await account_for(connection, "uid-1"),
                SyncRun.status == SyncStatus.FAILED,
            )
        )
    assert failed is not None
    assert failed.error_code == "ASPSP_RATE_LIMIT_EXCEEDED"


async def test_a_period_the_bank_no_longer_has_falls_back_to_the_longest(
    hub: Hub, people: People
) -> None:
    connection = await hub.link(people.owner)
    hub.bank.transactions["uid-1"] = [tx("R1", "10.00", 200)]
    await hub.sync(connection, sync.SyncTrigger.INITIAL)
    hub.bank.errors["/accounts/uid-1/transactions"] = failure(422, "WRONG_TRANSACTIONS_PERIOD")

    outcome = await hub.sync(connection)

    assert outcome.failed == 0
    last = hub.bank.calls("/accounts/uid-1/transactions")[-1]
    assert last.url.params["strategy"] == "longest"


async def test_payloads_survive_a_failed_apply(
    hub: Hub, people: People, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await hub.link(people.owner)
    hub.bank.transactions["uid-1"] = [tx("R1", "10.00", 1)]

    async def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("parser bug")

    monkeypatch.setattr(sync, "apply_payloads", broken)
    outcome = await hub.sync(connection, sync.SyncTrigger.INITIAL)
    monkeypatch.undo()

    assert outcome.failed == 2
    account_id = await account_for(connection, "uid-1")
    async with get_sessionmaker()() as session, session.begin():
        run = await session.scalar(select(SyncRun).where(SyncRun.account_id == account_id))
        assert run is not None
        assert run.error_code == APPLY_FAILED
        result = await renormalize_account(session, account_id)  # after the "fix"
    assert result.transactions == 1


async def test_closing_a_connection(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)

    async with hub.api(people.owner) as client:
        closed = await client.delete(f"/api/finance/connections/{connection['id']}")
        listed = (await client.get("/api/finance/connections")).json()

    assert closed.status_code == 204
    assert [call.method for call in hub.bank.calls("/sessions/session-1")] == ["DELETE"]
    assert listed == []
    async with get_sessionmaker()() as session:
        row = await session.get_one(Connection, uuid.UUID(connection["id"]))
    assert (row.status, row.session_id_encrypted) == (ConnectionStatus.REVOKED, None)


async def test_sync_now_queues_one_sync_at_a_time(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)
    hub.jobs.reset()  # forget the initial sync
    url = f"/api/finance/connections/{connection['id']}/sync"

    async with hub.api(people.owner) as client:
        first = await client.post(url)
        second = await client.post(url)
    async with hub.api(people.member) as client:
        not_theirs = await client.post(url)

    assert (first.status_code, first.json()) == (202, {"queued": True})
    assert second.json() == {"queued": False}
    assert not_theirs.status_code == 404
    (job,) = hub.jobs.jobs.values()
    assert (job["args"]["trigger"], job["args"]["psu_headers"]) == ("user", None)


async def test_opening_the_app_syncs_ones_own_banks(hub: Hub, people: People) -> None:
    await hub.link(people.owner)
    hub.jobs.reset()  # forget the initial sync, which never ran

    async with hub.api(people.member) as client:
        nothing = await client.post("/api/finance/sync")
    async with hub.api(people.owner) as client:
        first = await client.post("/api/finance/sync")
        second = await client.post("/api/finance/sync")

    assert (nothing.status_code, nothing.json()) == (202, {"queued": 0})
    assert first.json() == {"queued": 1}
    assert second.json() == {"queued": 0}  # one is waiting already
    (job,) = hub.jobs.jobs.values()
    assert job["args"]["trigger"] == "user"


async def test_bad_requests(hub: Hub, people: People) -> None:
    async with hub.api(people.owner) as client:
        unknown_bank = await client.post(
            "/api/finance/connections", json={"institution_name": "Nope", "country": "PT"}
        )
        await client.post(
            "/api/finance/connections", json={"institution_name": "Banco BPI", "country": "PT"}
        )
        bad_cursor = await client.get("/api/finance/transactions", params={"cursor": "%%%"})
    async with hub.api(people.member) as client:
        someone_elses = await client.post(
            "/api/finance/connections/complete", json={"code": "c", "state": hub.bank.state()}
        )
        unknown_state = await client.post(
            "/api/finance/connections/complete", json={"code": "c", "state": "made-up"}
        )

    assert unknown_bank.status_code == 404
    assert bad_cursor.status_code == 400
    assert someone_elses.status_code == 404
    assert unknown_state.status_code == 404
    assert hub.bank.sessions_created == 0


def test_psu_headers_only_for_public_addresses() -> None:
    def request(host: str) -> Request:
        return Request(
            {
                "type": "http",
                "client": (host, 1234),
                "headers": [(b"user-agent", b"Firefox"), (b"accept-language", b"pt-PT")],
            }
        )

    psu = finance_api._psu_headers  # pyright: ignore[reportPrivateUsage]
    assert psu(request("172.18.0.5")) is None
    assert psu(request("127.0.0.1")) is None
    assert psu(request("8.8.8.8")) == {
        "Psu-Ip-Address": "8.8.8.8",
        "Psu-User-Agent": "Firefox",
        "Psu-Accept-language": "pt-PT",
    }


async def test_two_simultaneous_callbacks_link_once(hub: Hub, people: People) -> None:
    async with hub.api(people.owner) as client:
        await client.post(
            "/api/finance/connections", json={"institution_name": "Banco BPI", "country": "PT"}
        )
        body = {"code": "code-1", "state": hub.bank.state()}
        first, second = await asyncio.gather(
            client.post("/api/finance/connections/complete", json=body),
            client.post("/api/finance/connections/complete", json=body),
        )

    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json()["status"] == second.json()["status"] == "active"
    assert hub.bank.sessions_created == 1
    assert len(hub.jobs.jobs) == 1


async def test_linking_again_replaces_the_expired_connection(hub: Hub, people: People) -> None:
    expired = await hub.link(people.owner)
    hub.bank.errors["/accounts/uid-1/balances"] = failure(401, "EXPIRED_SESSION")
    await hub.sync(expired)

    hub.bank.session_accounts = [
        bank_account("uid-3", "hash-1", IBAN_1),
        bank_account("uid-4", "hash-2", IBAN_2),
    ]
    relinked = await hub.link(people.owner)

    async with hub.api(people.owner) as client:
        listed = (await client.get("/api/finance/connections")).json()
    assert [connection["id"] for connection in listed] == [relinked["id"]]
    assert relinked["account_ids"] == expired["account_ids"]


async def test_a_hidden_account_is_not_synced_and_a_relink_keeps_it_hidden(
    hub: Hub, people: People
) -> None:
    connection = await hub.link(people.owner)
    hidden = await account_for(connection, "uid-2")
    async with hub.api(people.owner) as client:
        response = await client.patch(f"/api/finance/accounts/{hidden}", json={"hidden": True})
        assert response.status_code == 200, response.text

    outcome = await hub.sync(connection, sync.SyncTrigger.INITIAL)
    assert (outcome.succeeded, outcome.failed) == (1, 0)
    assert hub.bank.calls(r"/accounts/uid-1/.*") != []
    assert hub.bank.calls(r"/accounts/uid-2/.*") == []

    # A new session matches the account by its hash: still the same, still hidden.
    hub.bank.session_accounts = [
        bank_account("uid-3", "hash-1", IBAN_1),
        bank_account("uid-4", "hash-2", IBAN_2),
    ]
    relinked = await hub.link(people.owner)
    assert await account_for(relinked, "uid-4") == hidden
    await hub.sync(relinked)
    assert hub.bank.calls(r"/accounts/uid-4/.*") == []
    async with hub.api(people.owner) as client:
        listed = (await client.get("/api/finance/accounts")).json()
        everything = (
            await client.get("/api/finance/accounts", params={"include_hidden": True})
        ).json()
    assert str(hidden) not in {account["id"] for account in listed}
    [retired] = [account for account in everything if account["id"] == str(hidden)]
    assert retired["hidden_at"] is not None


async def test_accounts_get_the_banks_label_or_a_distinct_default_name(
    hub: Hub, people: People
) -> None:
    holder = {"product": None, "name": "ANA EXEMPLO", "details": "ANA EXEMPLO"}  # like BPI
    hub.bank.session_accounts = [
        {**bank_account("uid-1", "hash-1", IBAN_1), **holder},
        {**bank_account("uid-2", "hash-2", IBAN_2), **holder},
        {  # like a Revolut savings account: no IBAN, its name in `details`
            **bank_account("uid-3", "hash-3", ""),
            "account_id": {"other": {"identification": "x", "scheme_name": "OTHI"}},
            "cash_account_type": "SVGS",
            "product": None,
            "details": "Mensal",
        },
        {  # a currency account with neither
            **bank_account("uid-4", "hash-4", ""),
            "account_id": None,
            "currency": "MAD",
            "product": None,
        },
    ]
    await hub.link(people.owner)

    async with hub.api(people.owner) as client:
        accounts = (await client.get("/api/finance/accounts")).json()
    assert sorted(account["name"] for account in accounts) == [
        "Banco BPI MAD",
        "Banco BPI ••0154",
        "Banco BPI ••0155",
        "Mensal",
    ]


async def test_a_sync_pairs_transfers_and_names_counterparties(hub: Hub, people: People) -> None:
    connection = await hub.link(people.owner)
    hub.bank.transactions["uid-1"] = [
        tx("O1", "250.00", 2, text="TRF PARA REVOLUT"),
        {**tx("O2", "4.20", 1, text="COMPRA"), "creditor": {"name": "Pastelaria Exemplo"}},
    ]
    hub.bank.transactions["uid-2"] = [
        {**tx("I1", "250.00", 2, direction="CRDT", text="Top-up"), "debtor": {"name": "Ana"}},
    ]

    await hub.sync(connection, sync.SyncTrigger.INITIAL)

    async with get_sessionmaker()() as session:
        transfers = await session.scalar(
            select(func.count())
            .select_from(Transfer)
            .where(Transfer.user_id == people.owner.user_id)
        )
        names = set(
            await session.scalars(
                select(Counterparty.name).where(Counterparty.user_id == people.owner.user_id)
            )
        )
    assert transfers == 1
    assert names == {"Pastelaria Exemplo", "Ana"}


# Joint accounts (finance/joint.py)


@dataclass(frozen=True)
class Joint:
    """Ana and Rui each linked the joint account; Rui also linked one of his own."""

    ana: dict[str, Any]  # connections
    rui: dict[str, Any]
    account: str  # Ana's, the first
    copy: str  # Rui's


SHARED = [
    tx("J1", "10.00", 20, text="CAFE"),
    tx("J2", "25.00", 9, text="PINGO DOCE"),
    tx("J3", "500.00", 8, direction="CRDT", text="TRANSFERENCIA"),
]


async def both_link(hub: Hub, people: People, *, ruis: list[dict[str, Any]] | None = None) -> Joint:
    """The IBAN is new each time: the database isn't reset between tests."""
    iban = f"PT50{uuid.uuid4().int % 10**21:021d}"
    hub.bank.session_accounts = [bank_account("ana-1", uuid.uuid4().hex, iban)]
    hub.bank.transactions["ana-1"] = SHARED
    ana = await hub.link(people.owner)
    await hub.sync(ana, sync.SyncTrigger.INITIAL)
    own = f"PT50{uuid.uuid4().int % 10**21:021d}"
    hub.bank.session_accounts = [
        bank_account("rui-1", uuid.uuid4().hex, iban),
        bank_account("rui-2", uuid.uuid4().hex, own),
    ]
    hub.bank.transactions["rui-1"] = SHARED if ruis is None else ruis
    hub.bank.transactions["rui-2"] = [tx("P1", "500.00", 8, text="TRANSFERENCIA")]
    rui = await hub.link(people.member)
    await hub.sync(rui, sync.SyncTrigger.INITIAL)
    return Joint(
        ana=ana,
        rui=rui,
        account=str(await account_for(ana, "ana-1")),
        copy=str(await account_for(rui, "rui-1")),
    )


async def asked(hub: Hub, principal: Principal) -> list[tuple[str, str, str | None]]:
    async with hub.api(principal) as client:
        response = await client.get("/api/finance/joint-requests")
    return [(item["step"], item["account_id"], item["person"]) for item in response.json()]


async def answer(hub: Hub, principal: Principal, what: str, body: Any = None) -> httpx.Response:
    async with hub.api(principal) as client:
        (request,) = (await client.get("/api/finance/joint-requests")).json()
        return await client.post(f"/api/finance/joint-requests/{request['id']}/{what}", json=body)


async def share(hub: Hub, people: People, **body: Any) -> None:
    assert (await answer(hub, people.owner, "agree")).status_code == 204
    joined = await answer(hub, people.member, "join", body)
    assert joined.status_code == 200, joined.text


async def items_on(hub: Hub, principal: Principal, account: str) -> list[dict[str, Any]]:
    async with hub.api(principal) as client:
        page = await client.get("/api/finance/transactions", params={"account_id": account})
    return page.json()["items"]


async def test_a_joint_account_is_shared_once_both_agree(hub: Hub, people: People) -> None:
    joint = await both_link(hub, people)
    assert await asked(hub, people.owner) == [("confirm", joint.account, "Rui")]
    # The newcomer isn't told who has it, nor that they do anything with it.
    assert await asked(hub, people.member) == [("waiting", joint.copy, None)]
    async with hub.api(people.member) as client:  # nor can they answer for the owner
        (request,) = (await client.get("/api/finance/joint-requests")).json()
        for what, body in (("agree", None), ("decline", None), ("join", {})):
            url = f"/api/finance/joint-requests/{request['id']}/{what}"
            assert (await client.post(url, json=body)).status_code == 404, what
    assert await items_on(hub, people.member, joint.account) == []

    notes = {}
    for person, account in ((people.owner, joint.account), (people.member, joint.copy)):
        item = next(
            i for i in await items_on(hub, person, account) if i["description"] == "PINGO DOCE"
        )
        async with hub.api(person) as client:
            await client.patch(
                f"/api/finance/transactions/{item['id']}", json={"note": f"of {person.user_id}"}
            )
        notes[person.user_id] = f"of {person.user_id}"

    assert (await answer(hub, people.owner, "agree")).status_code == 204
    assert await asked(hub, people.owner) == []
    assert await asked(hub, people.member) == [("join", joint.copy, "Ana")]
    joined = await answer(hub, people.member, "join", {})
    assert joined.status_code == 200, joined.text
    assert (joined.json()["id"], joined.json()["is_pot"]) == (joint.account, True)
    assert joined.json()["shared_with"] == ["Ana"]
    assert await asked(hub, people.member) == []

    ids = []
    for person in (people.owner, people.member):
        items = await items_on(hub, person, joint.account)
        assert sorted(i["description"] for i in items) == ["CAFE", "PINGO DOCE", "TRANSFERENCIA"]
        assert [i["note"] for i in items if i["note"]] == [notes[person.user_id]]
        ids.append({i["id"] for i in items})
    assert ids[0] == ids[1]
    assert await items_on(hub, people.member, joint.copy) == []

    # What each put in: Rui's deposit is paired with his own account, which Ana can't see.
    month = (TODAY - timedelta(days=8)).isoformat()
    async with hub.api(people.owner) as client:
        put_in = await client.get(
            f"/api/finance/accounts/{joint.account}/contributions", params={"month": month}
        )
        accounts = (await client.get("/api/finance/accounts")).json()
    assert put_in.json() == {
        "currency": "EUR",
        "owners": [
            {"name": "Ana", "is_you": True, "amount": "0"},
            {"name": "Rui", "is_you": False, "amount": "500.0000"},
        ],
        "other": "0",
    }
    assert [(a["id"], a["shared_with"], a["is_pot"]) for a in accounts] == [
        (joint.account, ["Rui"], False)
    ]

    # Renormalizing replays both people's fetches and changes nothing.
    async with get_sessionmaker()() as session, session.begin():
        result = await renormalize_account(session, uuid.UUID(joint.account))
    assert (result.syncs, result.transactions, result.removed) == (2, 3, 0)


async def test_a_declined_joint_account_stays_two(hub: Hub, people: People) -> None:
    joint = await both_link(hub, people)
    async with hub.api(people.owner) as client:
        (request,) = (await client.get("/api/finance/joint-requests")).json()
    url = f"/api/finance/joint-requests/{request['id']}"
    assert (await answer(hub, people.owner, "decline")).status_code == 204
    assert (await asked(hub, people.owner), await asked(hub, people.member)) == ([], [])
    async with hub.api(people.member) as client:
        assert (await client.post(f"{url}/join", json={})).status_code == 404
    assert len(await items_on(hub, people.member, joint.copy)) == 3
    assert await items_on(hub, people.member, joint.account) == []

    # Linking again doesn't ask again, but the first owner can change their mind.
    await hub.link(people.member)
    assert await asked(hub, people.owner) == []
    async with hub.api(people.owner) as client:
        assert (await client.post(f"{url}/agree")).status_code == 204
    # The newcomer can say no too.
    assert (await answer(hub, people.member, "decline")).status_code == 204
    assert (await asked(hub, people.owner), await asked(hub, people.member)) == ([], [])


async def test_the_newcomers_older_history_comes_along(hub: Hub, people: People) -> None:
    """With a rule and a pot category of theirs; the reference and the text a bank gives each
    holder can differ, and the transaction is still one."""
    ruis = [
        tx("OLD", "7.00", 200, text="ANTIGA"),
        tx("RUI-1", "10.00", 20, text="CAFE"),
        tx("RUI-2", "25.00", 9, text="Compra Pingo"),
        tx("RUI-3", "500.00", 8, direction="CRDT", text="TRANSFERENCIA"),
    ]
    joint = await both_link(hub, people, ruis=ruis)
    async with hub.api(people.member) as client:
        rent, food = [
            (
                await client.post("/api/finance/categories", json={"name": name, "kind": "expense"})
            ).json()["id"]
            for name in ("Rent", "Food")
        ]
        rule = {
            "name": "Conta",
            "conditions": [{"field": "account", "op": "is", "value": joint.copy}],
            "actions": [{"type": "set_category", "category_id": food}],
        }
        made = await client.post("/api/finance/rules", json=rule)
        assert made.status_code == 201, made.text
    await share(hub, people, is_pot=True, pot_category_id=rent)

    for person in (people.owner, people.member):
        assert len(await items_on(hub, person, joint.account)) == 4
    async with hub.api(people.member) as client:
        (rule_now,) = [
            r for r in (await client.get("/api/finance/rules")).json() if r["name"] == "Conta"
        ]
        (account, _) = (await client.get("/api/finance/accounts")).json()
    assert rule_now["conditions"][0]["value"] == joint.account
    assert (account["id"], account["pot_category_id"]) == (joint.account, rent)

    # Ana's bank access ends: Rui's connection takes over, and nothing is stored twice.
    async with hub.api(people.owner) as client:
        await client.delete(f"/api/finance/connections/{joint.ana['id']}")
    hub.bank.transactions["rui-1"] = [*ruis, tx("RUI-4", "10.00", 9, text="CAFE")]
    await hub.sync(joint.rui)
    assert len(await items_on(hub, people.owner, joint.account)) == 5
    async with get_sessionmaker()() as session, session.begin():
        result = await renormalize_account(session, uuid.UUID(joint.account))
    assert (result.transactions, result.removed) == (5, 0)


async def test_one_connection_at_a_time_syncs_a_joint_account(hub: Hub, people: People) -> None:
    joint = await both_link(hub, people)
    await share(hub, people)

    async def fetched(connection: dict[str, Any]) -> list[str]:
        hub.bank.requests.clear()
        outcome = await hub.sync(connection)
        assert outcome.failed == 0
        return sorted({r.url.path.split("/")[2] for r in hub.bank.calls("/accounts/.+")})

    # Rui's synced it last, before joining: it keeps the account, and Ana's leaves it alone.
    assert await fetched(joint.ana) == []
    assert await fetched(joint.rui) == ["rui-1", "rui-2"]
    async with hub.api(people.owner) as client:
        (connection,) = (await client.get("/api/finance/connections")).json()
    assert connection["last_synced_at"] is not None  # up to date all the same

    # Hidden by Rui, it's only Ana's to sync.
    async with hub.api(people.member) as client:
        await client.patch(f"/api/finance/accounts/{joint.account}", json={"hidden": True})
    assert await fetched(joint.rui) == ["rui-2"]
    assert await fetched(joint.ana) == ["ana-1"]

    # When it leaves the account, the other's stays as it was.
    async with hub.api(people.member) as client:
        url = f"/api/finance/accounts/{joint.account}"
        assert (await client.delete(url, params={"confirm": True})).status_code == 204
    assert await fetched(joint.rui) == ["rui-2"]
    async with hub.api(people.owner) as client:
        (account,) = (await client.get("/api/finance/accounts")).json()
    assert (account["shared_with"], account["transaction_count"]) == ([], 3)


async def test_only_two_people_share_an_account(hub: Hub, people: People) -> None:
    joint = await both_link(hub, people)
    async with get_sessionmaker()() as session, session.begin():
        eva = User(email=f"eva-{uuid.uuid4().hex[:8]}@example.com", display_name="Eva")
        session.add(eva)
    third = Principal(eva.id, is_admin=False)
    async with get_sessionmaker()() as session:
        account = await session.get_one(Account, uuid.UUID(joint.account))
        iban = account.iban
    hub.bank.session_accounts = [bank_account("eva-1", uuid.uuid4().hex, iban or "")]
    await hub.link(third)
    assert sorted(p for _, _, p in await asked(hub, people.owner) if p) == ["Eva", "Rui"]

    async with hub.api(people.owner) as client:
        for request in (await client.get("/api/finance/joint-requests")).json():
            await client.post(f"/api/finance/joint-requests/{request['id']}/agree")
    async with hub.api(third) as client:
        (evas,) = (await client.get("/api/finance/joint-requests")).json()
    # An agreed request is only its newcomer's to answer: not Eva's, nor the first owner's.
    async with hub.api(people.member) as client:
        (ruis,) = (await client.get("/api/finance/joint-requests")).json()
    for person in (third, people.owner):
        async with hub.api(person) as client:
            taken = await client.post(f"/api/finance/joint-requests/{ruis['id']}/join", json={})
        assert taken.status_code == 404
    assert (await answer(hub, people.member, "join", {})).status_code == 200
    # Rui was first: there's nothing left for Eva to join, or to see.
    assert await asked(hub, third) == []
    async with hub.api(third) as client:
        url = f"/api/finance/joint-requests/{evas['id']}/join"
        assert (await client.post(url, json={})).status_code == 404
    assert await items_on(hub, third, joint.account) == []


async def test_two_people_linking_at_once_are_still_asked(hub: Hub, people: People) -> None:
    """Whoever stores the account second finds the first one's."""
    iban = f"PT50{uuid.uuid4().int % 10**21:021d}"
    hub.bank.session_accounts = [bank_account("x-1", uuid.uuid4().hex, iban)]
    states = []
    for person in (people.owner, people.member):
        async with hub.api(person) as client:
            body = {"institution_name": "Banco BPI", "country": "PT"}
            await client.post("/api/finance/connections", json=body)
            states.append((person, hub.bank.state()))

    async def finish(person: Principal, state: str) -> None:
        async with get_sessionmaker()() as session, session.begin(), hub.client() as client:
            await complete_connection(session, client, BOX, person, code="c", state=state)
            await asyncio.sleep(0.2)

    await asyncio.gather(*(finish(*pair) for pair in states))
    steps = [step for p in (people.owner, people.member) for step, _, _ in await asked(hub, p)]
    assert sorted(steps) == ["confirm", "waiting"]


async def test_the_joint_account_alert_goes_to_whose_turn_it_is(hub: Hub, people: People) -> None:
    await both_link(hub, people)

    async def alerts() -> list[list[str]]:
        async with get_sessionmaker()() as session:
            return [
                [alert.body for alert in await joint_alerts(session, person.user_id)]
                for person in (people.owner, people.member)
            ]

    assert await alerts() == [["Rui linked Conta à Ordem too. Share it?"], []]
    await answer(hub, people.owner, "agree")
    assert await alerts() == [[], ["Ana agreed to share Conta à Ordem."]]


async def test_removing_a_person_leaves_a_joint_account_whole(
    hub: Hub, people: People, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even one mostly fetched through their connection, which stays as nobody's."""
    joint = await both_link(hub, people, ruis=[tx("OLD", "7.00", 200, text="ANTIGA"), *SHARED])
    await share(hub, people)
    hub.bank.requests.clear()

    async def client(_session: object, _user_id: object) -> EnableBankingClient:
        return hub.client()

    monkeypatch.setattr(leaving, "bank_client", client)
    monkeypatch.setattr(leaving, "get_secret_box", lambda: BOX)
    async with hub.api(people.owner) as api:
        removed = await api.delete(f"/api/people/{people.member.user_id}")
    assert removed.status_code == 204, removed.text
    assert [call.method for call in hub.bank.calls("/sessions/.+")] == ["DELETE"]

    assert len(await items_on(hub, people.owner, joint.account)) == 4
    async with get_sessionmaker()() as session:
        connection = await session.get_one(Connection, uuid.UUID(joint.rui["id"]))
        kinds = set(
            await session.scalars(
                select(ProviderPayload.kind).where(ProviderPayload.connection_id == connection.id)
            )
        )
        account = await session.get_one(Account, uuid.UUID(joint.account))
        assert (connection.user_id, connection.session_id_encrypted) == (None, None)
        assert connection.status is ConnectionStatus.REVOKED
        # What the bank listed at linking named all of Rui's accounts.
        assert kinds == {"balances", "transactions"}
        assert account.iban is not None

    # Ana's connection takes over, even where the bank names things differently for her.
    hub.bank.transactions["ana-1"] = [
        {**item, "entry_reference": f"ANA-{item['entry_reference']}"} for item in SHARED
    ]
    outcome = await hub.sync(joint.ana)
    assert (outcome.succeeded, outcome.failed) == (1, 0)
    assert len(await items_on(hub, people.owner, joint.account)) == 4
    async with get_sessionmaker()() as session, session.begin():
        result = await renormalize_account(session, uuid.UUID(joint.account))
    assert (result.transactions, result.removed) == (4, 0)
    await forget_nobodys_connections()

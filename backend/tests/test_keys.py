"""Keys entered in the app (M10 U5): tried first, kept encrypted and bound to their row, and
never shown again."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from analytics_data import email_of
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from health_data import seed_health
from people import Home, api
from psycopg import sql
from sqlalchemy import select, update
from test_auth import browser, clean, enrol, production  # noqa: F401 (fixtures)
from test_people import administrator

from hubnisio import cli
from hubnisio.cli import check_secrets, keys_import
from hubnisio.core.crypto import SecretBox, get_box
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import AuditEvent, LoginSession
from hubnisio.core.settings import get_settings
from hubnisio.finance import keys, keys_api
from hubnisio.finance.models import BankApp, Connection, ConnectionStatus, ProviderName
from hubnisio.finance.providers.enable_banking.client import EnableBankingClient
from hubnisio.finance.providers.trading212.client import Trading212Client
from hubnisio.health import sync as health_sync
from hubnisio.health.models import Connection as HealthConnection
from hubnisio.health.models import ConnectionStatus as HealthStatus
from hubnisio.health.models import ProviderName as HealthProvider
from hubnisio.main import app

pytestmark = pytest.mark.anyio

APP_ID = "11111111-2222-3333-4444-555555555555"
OTHER_APP = "99999999-2222-3333-4444-555555555555"
BOX = SecretBox({1: bytes(32)})


def pem_of(key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


@pytest.fixture(scope="module")
def pem() -> str:
    return pem_of(rsa.generate_private_key(public_exponent=65537, key_size=2048))


@asynccontextmanager
async def bank_answering(
    status: int, monkeypatch: pytest.MonkeyPatch, **application: Any
) -> AsyncIterator[None]:
    """Enable Banking, answering every request this way."""
    fine = {
        "active": True,
        "environment": "PRODUCTION",
        "redirect_urls": [get_settings().enable_banking_redirect_url],
        "countries": ["PT", "LT"],
    }

    def answer(_request: httpx.Request) -> httpx.Response:
        body = {**fine, **application} if status == 200 else {"error": "NO", "message": "no"}
        return httpx.Response(status, json=body)

    real = keys.bank_app_client

    def fake(app_id: str, private_key: str) -> EnableBankingClient:
        real(app_id, private_key)  # refuses what isn't a key
        return EnableBankingClient(
            app_id,
            keys._rsa_key(private_key),
            transport=httpx.MockTransport(answer),  # pyright: ignore[reportPrivateUsage]
        )

    app.dependency_overrides[keys_api.bank_app_factory] = lambda: fake
    monkeypatch.setattr(keys, "bank_app_client", fake)
    app.dependency_overrides[get_box] = lambda: BOX
    monkeypatch.setattr(keys, "get_secret_box", lambda: BOX)
    try:
        yield
    finally:
        app.dependency_overrides.pop(keys_api.bank_app_factory)
        app.dependency_overrides.pop(get_box)


async def app_of(user_id: uuid.UUID) -> BankApp | None:
    async with get_sessionmaker()() as session:
        return await session.get(BankApp, user_id)


async def test_a_bank_key_is_kept_encrypted_and_never_shown(
    home: Home, pem: str, monkeypatch: pytest.MonkeyPatch, migrated_database: str
) -> None:
    async with bank_answering(200, monkeypatch), api(home.owner) as client:
        before = (await client.get("/api/finance/bank-app")).json()
        assert before["app_id"] is None
        assert before["redirect_url"].endswith("/finance/connections/callback")
        # Without a key there is no bank to ask.
        assert (await client.get("/api/finance/banks?country=PT")).status_code == 409

        body = {"app_id": f" {APP_ID} ", "private_key": pem}
        saved = await client.put("/api/finance/bank-app", json=body)
        assert saved.status_code == 204, saved.text
        shown = await client.get("/api/finance/bank-app")
        assert shown.json()["app_id"] == APP_ID
        assert "PRIVATE" not in shown.text
    async with api(home.member) as client:
        assert (await client.get("/api/finance/bank-app")).json()["app_id"] is None

    row = await app_of(home.owner.user_id)
    assert row is not None
    context = keys.bank_app_context(home.owner.user_id, APP_ID)
    assert BOX.decrypt(row.key_encrypted, context) == pem
    # Copied onto another person, it doesn't open.
    with pytest.raises(InvalidTag):
        BOX.decrypt(row.key_encrypted, keys.bank_app_context(home.member.user_id, APP_ID))
    async with get_sessionmaker()() as session:
        opened = await keys.bank_client(session, home.owner.user_id)
        await opened.aclose()
        with pytest.raises(keys.NoBankApp):
            await keys.bank_client(session, home.member.user_id)
        events = list(
            await session.scalars(
                select(AuditEvent.detail).where(
                    AuditEvent.user_id == home.owner.user_id, AuditEvent.event == "key_saved"
                )
            )
        )
    assert events == ["enable_banking"]
    # Nowhere in the database, whatever the table.
    needle = pem.splitlines()[1]
    with psycopg.connect(migrated_database) as connection:
        for schema, table in connection.execute(
            "SELECT schemaname, tablename FROM pg_tables"
            " WHERE schemaname IN ('core', 'finance', 'health', 'procrastinate')"
        ).fetchall():
            found = connection.execute(
                sql.SQL("SELECT count(*) FROM {}.{} t WHERE position(%s in t::text) > 0").format(
                    sql.Identifier(schema), sql.Identifier(table)
                ),
                (needle,),
            ).fetchone()
            assert found == (0,), table


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_bank_key_is_not_saved(
    home: Home, pem: str, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    async with bank_answering(status, monkeypatch), api(home.owner) as client:
        body = {"app_id": APP_ID, "private_key": pem}
        refused = await client.put("/api/finance/bank-app", json=body)
    assert refused.status_code == 400
    assert "refused this key" in refused.json()["detail"]
    assert await app_of(home.owner.user_id) is None


@pytest.mark.parametrize(
    ("application", "says"),
    [
        ({"environment": "SANDBOX"}, "Production"),
        ({"redirect_urls": ["https://elsewhere.test/callback"]}, "/finance/connections/callback"),
        ({"active": False}, "Activate by linking accounts"),
    ],
)
async def test_an_application_that_cant_link_banks_says_what_to_do(
    home: Home, pem: str, monkeypatch: pytest.MonkeyPatch, application: dict[str, Any], says: str
) -> None:
    async with bank_answering(200, monkeypatch, **application), api(home.owner) as client:
        body = {"app_id": APP_ID, "private_key": pem}
        refused = await client.put("/api/finance/bank-app", json=body)
    assert refused.status_code == 400
    assert says in refused.json()["detail"]
    assert await app_of(home.owner.user_id) is None


async def test_the_countries_are_those_of_the_persons_own_application(
    home: Home, pem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with bank_answering(200, monkeypatch), api(home.owner) as client:
        assert (await client.get("/api/finance/bank-countries")).status_code == 409
        body = {"app_id": APP_ID, "private_key": pem}
        assert (await client.put("/api/finance/bank-app", json=body)).status_code == 204
        assert (await client.get("/api/finance/bank-countries")).json() == ["LT", "PT"]
        async with api(home.member) as other:
            assert (await other.get("/api/finance/bank-countries")).status_code == 409


async def test_what_is_not_a_bank_key_is_refused_without_repeating_it(
    home: Home, pem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    curve = pem_of(ec.generate_private_key(ec.SECP256R1()))
    weak = pem_of(rsa.generate_private_key(public_exponent=65537, key_size=1024))  # noqa: S505
    async with bank_answering(200, monkeypatch), api(home.owner) as client:
        for body in (
            {"app_id": APP_ID, "private_key": "SECRETVALUE"},
            {"app_id": APP_ID, "private_key": curve},
            {"app_id": APP_ID, "private_key": weak},
            {"app_id": APP_ID, "private_key": pem + "SECRETVALUE" * 3000},
            {"app_id": "../x", "private_key": pem},
            {"private_key": "SECRETVALUE"},  # FastAPI would send the whole body back
            {"app_id": APP_ID, "private_key": ["SECRETVALUE"]},
        ):
            refused = await client.put("/api/finance/bank-app", json=body)
            assert refused.status_code in (400, 422)
            assert "SECRETVALUE" not in refused.text
            assert pem.splitlines()[1] not in refused.text
    assert await app_of(home.owner.user_id) is None


async def test_another_application_needs_the_banks_linked_again(home: Home, pem: str) -> None:
    async def save(app_id: str) -> tuple[ConnectionStatus, str | None]:
        async with get_sessionmaker()() as session, session.begin():
            await keys.save_bank_app(session, BOX, home.owner.user_id, app_id, pem)
        async with get_sessionmaker()() as session:
            found = await session.get_one(Connection, connection_id)
            return found.status, found.session_id_encrypted

    async with get_sessionmaker()() as session, session.begin():
        connection = Connection(
            user_id=home.owner.user_id,
            provider=ProviderName.ENABLE_BANKING,
            institution_name="Banco",
            status=ConnectionStatus.ACTIVE,
            session_id_encrypted="sealed",
        )
        session.add(connection)
        await session.flush()
        connection_id = connection.id
    assert await save(APP_ID) == (ConnectionStatus.ACTIVE, "sealed")
    assert await save(APP_ID) == (ConnectionStatus.ACTIVE, "sealed")  # the same one, a new key
    assert await save(OTHER_APP) == (ConnectionStatus.EXPIRED, None)


async def test_key_files_move_into_the_database_once(
    home: Home,
    pem: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    files = {"bank.pem": pem, "invest": "key=T-KEY\nsecret=T-SECRET\n", "garmin": "key=G-KEY\n"}
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    monkeypatch.setenv("HUBNISIO_ENABLE_BANKING_APP_ID", APP_ID)
    monkeypatch.setenv("HUBNISIO_ENABLE_BANKING_KEY_FILE", str(tmp_path / "bank.pem"))
    monkeypatch.setenv("HUBNISIO_TRADING212_KEYS_DIR", str(tmp_path))
    monkeypatch.setenv("HUBNISIO_GARMIN_KEYS_DIR", str(tmp_path))
    get_settings.cache_clear()
    for module in (cli, keys, health_sync):
        monkeypatch.setattr(module, "get_secret_box", lambda: BOX)
    async with get_sessionmaker()() as session, session.begin():
        broker = Connection(
            user_id=home.owner.user_id,
            provider=ProviderName.TRADING212,
            institution_name="Trading 212",
            status=ConnectionStatus.ACTIVE,
            key_file="invest",
        )
        watch = HealthConnection(
            user_id=home.owner.user_id,
            provider=HealthProvider.GARMIN,
            status=HealthStatus.ACTIVE,
            key_file="missing",
            backfill_from=date.today(),
            key_expires_on=date.today() + timedelta(days=90),
        )
        session.add_all([broker, watch])
    # Somebody else's missing file is no concern of this person's.
    await seed_health(home.member.user_id)
    email = await email_of(home.owner)
    try:
        # One file missing: nothing moves.
        assert await keys_import(email) == 1
        assert await app_of(home.owner.user_id) is None
        async with get_sessionmaker()() as session, session.begin():
            (await session.get_one(HealthConnection, watch.id)).key_file = "garmin"

        assert await keys_import(email) == 0
        assert await keys_import(email) == 0
        out = capsys.readouterr()
        assert out.out.splitlines() == [
            "Moved into the database: Enable Banking, Trading 212, Garmin.",
            "Moved into the database: nothing new.",
        ]
        for secret in ("T-KEY", "T-SECRET", "G-KEY", pem.splitlines()[1]):
            assert secret not in out.out + out.err

        async with get_sessionmaker()() as session:
            stored = await session.get_one(Connection, broker.id)
            opened = await keys.open_client(session, stored)
            assert isinstance(opened, Trading212Client)
            await opened.aclose()
            context = keys.connection_key_context(broker.id)
            assert json.loads(BOX.decrypt(stored.key_encrypted or "", context)) == {
                "key": "T-KEY",
                "secret": "T-SECRET",
            }
            garmin = await session.get_one(HealthConnection, watch.id)
            sealed = BOX.decrypt(garmin.key_encrypted or "", health_sync.key_context(watch.id))
            assert sealed == "G-KEY"
            await health_sync.default_client(garmin).aclose()

        # After a restore, `check-secrets` counts these too.
        monkeypatch.setattr(cli, "get_secret_box", lambda: SecretBox({1: bytes([1]) * 32}))
        assert await check_secrets() == 1
    finally:
        async with get_sessionmaker()() as session, session.begin():
            for found in (
                await session.get(BankApp, home.owner.user_id),
                await session.get(Connection, broker.id),
                await session.get(HealthConnection, watch.id),
            ):
                if found is not None:
                    await session.delete(found)
        get_settings.cache_clear()


@pytest.mark.usefixtures("production", "clean")
async def test_saving_a_key_asks_for_the_passkey_again(capsys: pytest.CaptureFixture[str]) -> None:
    async with browser() as client:
        await enrol(client, await administrator(capsys))
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(
                update(LoginSession).values(verified_at=datetime.now(UTC) - timedelta(minutes=6))
            )
        expires = (date.today() + timedelta(days=9)).isoformat()
        for response in (
            await client.put("/api/finance/bank-app", json={"app_id": APP_ID, "private_key": "x"}),
            await client.post("/api/finance/trading212", json={"key": "k", "secret": "s"}),
            await client.put(
                "/api/health/connection", json={"key": "k", "key_expires_on": expires}
            ),
        ):
            assert response.status_code == 403
            assert response.headers["x-hubnisio-reauth"] == "required"

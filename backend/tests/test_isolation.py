"""Independent users (ADR-0011): with two people on the hub, no route and no AI view gives one of
them anything of the other's, and nothing one sends changes the other's data.

A new route has to be covered here: `test_every_route_is_covered` fails until it is."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, LiteralString

import psycopg
import pytest
from analytics_data import Login, email_of, forget, new_account, populate
from health_data import seed_health
from people import Home, add, api, make_home
from procrastinate.testing import InMemoryConnector
from psycopg import sql
from sqlalchemy import select

from hubnisio.cli import ai_login, ai_role_name
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.settings import get_settings
from hubnisio.finance import api as finance_api
from hubnisio.finance.models import (
    Connection,
    Counterparty,
    JointRequest,
    Person,
    RecurringSeries,
    Rule,
    Settlement,
    Split,
    SplitGroup,
    Transfer,
)
from hubnisio.health.models import Activity
from hubnisio.jobs import app as job_app
from hubnisio.main import app

pytestmark = pytest.mark.anyio

# About the caller alone, with nobody's IDs to give, or covered elsewhere.
EXEMPT = {
    "/api/health": "the liveness check",
    "/api/auth": "by session, not user: tests/test_auth.py",
    "/api/people": "for the administrator, about people, not data: tests/test_people.py",
    "/api/finance/bank-app": "the caller's own key, never shown: tests/test_keys.py",
    "/api/finance/trading212": "the caller's own key, never shown: tests/test_keys.py",
    "/api/health/connection": "the caller's own: tests/test_keys.py, tests/test_health_flow.py",
    "/api/push": "by session, not user: tests/test_push.py",
    "/api/finance/bank-countries": "asks the bank provider with the caller's own key",
    "/api/finance/banks": "asks the bank provider, not the database",
    "/api/finance/connections POST": "starts a link at the bank: tests/test_finance_flow.py",
    "/api/finance/connections/complete POST": "tests/test_finance_flow.py",
    "/api/health/sync POST": "the caller's own watch: tests/test_health_flow.py",
}


@dataclass(frozen=True)
class Theirs:
    """IDs of the first person's things, to ask for as the second."""

    account: uuid.UUID
    transaction: uuid.UUID
    other_transaction: uuid.UUID
    transfer: uuid.UUID
    category: uuid.UUID
    group: uuid.UUID
    counterparty: uuid.UUID
    rule: uuid.UUID
    series: uuid.UUID
    connection: uuid.UUID
    request: uuid.UUID
    activity: int
    person: uuid.UUID
    split: uuid.UUID
    settlement: uuid.UUID
    paid_by_other: uuid.UUID
    split_group: uuid.UUID


def routes() -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }


def exempt(method: str, path: str) -> bool:
    return any(
        f"{path} {method}" == rule or (" " not in rule and (path + "/").startswith(rule + "/"))
        for rule in EXEMPT
        if rule != "/api/health" or path == "/api/health"
    )


# Every write that takes an ID: as the first person's, it must be refused. (path, body)
Write = Callable[[Theirs, Home], tuple[str, Any]]
RULE = {"conditions": [{"field": "description", "op": "contains", "value": "x"}]}
BUDGET = {"amount": "10", "from_month": "2026-10-01"}


def rule_setting(category: uuid.UUID) -> dict[str, Any]:
    action = {"type": "set_category", "category_id": str(category)}
    return RULE | {"name": "Taken", "actions": [action]}


def rule_splitting(person: uuid.UUID) -> dict[str, Any]:
    action = {"type": "split", "shares": [{"person_id": str(person)}]}
    return RULE | {"name": "Taken", "actions": [action]}


def paid_by(person: uuid.UUID, category: uuid.UUID) -> dict[str, str]:
    entry = {"title": "Taken", "on": "2026-10-01", "amount": "1"}
    return entry | {"person_id": str(person), "category_id": str(category)}


MINE: dict[uuid.UUID, uuid.UUID] = {}  # my payment, by its account

REFUSED: dict[tuple[str, str], list[Write]] = {
    ("PATCH", "/api/finance/accounts/{account_id}"): [
        lambda t, me: (f"accounts/{t.account}", {"display_name": "Mine"}),
        lambda t, me: (f"accounts/{me.private}", {"pot_category_id": str(t.category)}),
    ],
    ("PUT", "/api/finance/accounts/order"): [
        lambda t, me: ("accounts/order", {"account_ids": [str(me.private), str(t.account)]})
    ],
    ("DELETE", "/api/finance/accounts/{account_id}"): [
        lambda t, me: (f"accounts/{t.account}?confirm=true", None)
    ],
    ("DELETE", "/api/finance/connections/{connection_id}"): [
        lambda t, me: (f"connections/{t.connection}", None)
    ],
    ("POST", "/api/finance/connections/{connection_id}/sync"): [
        lambda t, me: (f"connections/{t.connection}/sync", None)
    ],
    ("POST", "/api/finance/joint-requests/{request_id}/agree"): [
        lambda t, me: (f"joint-requests/{t.request}/agree", None)
    ],
    ("POST", "/api/finance/joint-requests/{request_id}/decline"): [
        lambda t, me: (f"joint-requests/{t.request}/decline", None)
    ],
    ("POST", "/api/finance/joint-requests/{request_id}/join"): [
        lambda t, me: (f"joint-requests/{t.request}/join", {}),
        lambda t, me: (f"joint-requests/{t.request}/join", {"pot_category_id": str(t.category)}),
    ],
    ("PATCH", "/api/finance/transactions/{transaction_id}"): [
        lambda t, me: (f"transactions/{t.transaction}", {"note": "mine"}),
    ],
    ("POST", "/api/finance/transfers"): [
        lambda t, me: (
            "transfers",
            {"outgoing_id": str(t.transaction), "incoming_id": str(t.other_transaction)},
        )
    ],
    ("DELETE", "/api/finance/transfers/{transfer_id}"): [
        lambda t, me: (f"transfers/{t.transfer}", None)
    ],
    ("POST", "/api/finance/categories"): [
        lambda t, me: ("categories", {"name": "Taken", "parent_id": str(t.group)})
    ],
    ("PATCH", "/api/finance/categories/{category_id}"): [
        lambda t, me: (f"categories/{t.category}", {"name": "Taken"}),
        lambda t, me: (
            f"categories/{me.categories['Groceries']}",
            {"parent_id": str(t.group)},
        ),
    ],
    ("DELETE", "/api/finance/categories/{category_id}"): [
        lambda t, me: (f"categories/{t.category}", None)
    ],
    ("POST", "/api/finance/counterparties"): [
        lambda t, me: (
            "counterparties",
            {"name": "Taken", "default_category_id": str(t.category)},
        )
    ],
    ("PATCH", "/api/finance/counterparties/{counterparty_id}"): [
        lambda t, me: (f"counterparties/{t.counterparty}", {"name": "Taken"})
    ],
    ("POST", "/api/finance/counterparties/{counterparty_id}/merge"): [
        lambda t, me: (
            f"counterparties/{t.counterparty}/merge",
            {"into_id": str(uuid.uuid4())},
        )
    ],
    ("POST", "/api/finance/rules"): [
        lambda t, me: ("rules", rule_setting(t.category)),
        lambda t, me: ("rules", rule_splitting(t.person)),
    ],
    ("PUT", "/api/finance/rules/{rule_id}"): [
        lambda t, me: (f"rules/{t.rule}", rule_setting(me.categories["Groceries"]))
    ],
    ("DELETE", "/api/finance/rules/{rule_id}"): [lambda t, me: (f"rules/{t.rule}", None)],
    ("PUT", "/api/finance/rules-order"): [
        lambda t, me: ("rules-order", {"ids": [str(t.rule)]}),
    ],
    ("PUT", "/api/finance/budgets/{category_id}"): [
        lambda t, me: (f"budgets/{t.category}", BUDGET)
    ],
    ("PATCH", "/api/finance/splits/people/{person_id}"): [
        lambda t, me: (f"splits/people/{t.person}", {"name": "Taken"})
    ],
    ("DELETE", "/api/finance/splits/people/{person_id}"): [
        lambda t, me: (f"splits/people/{t.person}", None)
    ],
    ("POST", "/api/finance/splits/people/{person_id}/settlements"): [
        lambda t, me: (
            f"splits/people/{t.person}/settlements",
            {"method": "cash", "amount": "1", "on": "2026-10-01"},
        )
    ],
    ("DELETE", "/api/finance/splits/settlements/{settlement_id}"): [
        lambda t, me: (f"splits/settlements/{t.settlement}", None)
    ],
    ("DELETE", "/api/finance/splits/{split_id}"): [lambda t, me: (f"splits/{t.split}", None)],
    ("PUT", "/api/finance/transactions/{transaction_id}/split"): [
        lambda t, me: (
            f"transactions/{t.transaction}/split",
            {"method": "equal", "shares": [{"person_id": str(t.person)}]},
        ),
        # My own payment, with their person.
        lambda t, me: (
            f"transactions/{MINE[me.private]}/split",
            {"method": "equal", "shares": [{"person_id": str(t.person)}]},
        ),
    ],
    ("POST", "/api/finance/transactions/{transaction_id}/settlements"): [
        lambda t, me: (
            f"transactions/{t.transaction}/settlements",
            {"person_id": str(t.person), "amount": "1"},
        ),
        lambda t, me: (
            f"transactions/{MINE[me.private]}/settlements",
            {"person_id": str(t.person), "amount": "1"},
        ),
    ],
    ("PUT", "/api/finance/transactions/{transaction_id}/refund"): [
        lambda t, me: (f"transactions/{t.transaction}/refund", {"split_id": str(t.split)}),
        lambda t, me: (f"transactions/{MINE[me.private]}/refund", {"split_id": str(t.split)}),
    ],
    ("POST", "/api/finance/splits/paid-by-others"): [
        lambda t, me: ("splits/paid-by-others", paid_by(t.person, me.categories["Groceries"])),
        lambda t, me: ("splits/paid-by-others", paid_by(t.person, t.category)),
    ],
    ("PUT", "/api/finance/splits/paid-by-others/{split_id}"): [
        lambda t, me: (
            f"splits/paid-by-others/{t.paid_by_other}",
            paid_by(t.person, me.categories["Groceries"]),
        )
    ],
    ("POST", "/api/finance/splits/groups"): [
        lambda t, me: ("splits/groups", {"name": "X", "members": [{"person_id": str(t.person)}]})
    ],
    ("PUT", "/api/finance/splits/groups/{group_id}"): [
        lambda t, me: (
            f"splits/groups/{t.split_group}",
            {"name": "X", "members": [{"person_id": str(t.person)}]},
        )
    ],
    ("DELETE", "/api/finance/splits/groups/{group_id}"): [
        lambda t, me: (f"splits/groups/{t.split_group}", None)
    ],
    ("POST", "/api/finance/splits/dismissals"): [
        lambda t, me: (
            "splits/dismissals",
            {"transaction_id": str(t.transaction), "person_id": str(t.person)},
        ),
        lambda t, me: (
            "splits/dismissals",
            {"transaction_id": str(MINE[me.private]), "person_id": str(t.person)},
        ),
    ],
    ("PATCH", "/api/finance/recurring/{series_id}"): [
        lambda t, me: (f"recurring/{t.series}", {"name": "Taken"})
    ],
}
# Writes that succeed on whatever is the caller's own, which here is nothing of the first's.
HARMLESS: dict[tuple[str, str], Write] = {
    ("POST", "/api/finance/transactions/approve-suggestions"): lambda t, me: (
        "transactions/approve-suggestions",
        {"transaction_ids": [str(t.transaction)]},
    ),
    ("POST", "/api/finance/sync"): lambda t, me: ("sync", None),
    # Names are each user's own: theirs doesn't clash with mine.
    ("POST", "/api/finance/splits/people"): lambda t, me: ("splits/people", {"name": "Rita"}),
    ("POST", "/api/finance/rules/preview"): lambda t, me: ("rules/preview", RULE),
    ("POST", "/api/finance/rules/run"): lambda t, me: ("rules/run", None),
    ("PUT", "/api/finance/budgets/overall"): lambda t, me: ("budgets/overall", BUDGET),
    ("DELETE", "/api/finance/budgets/overall"): lambda t, me: ("budgets/overall", None),
    ("DELETE", "/api/finance/budgets/{category_id}"): lambda t, me: (
        f"budgets/{t.category}",
        None,
    ),
}
# What each read takes, to ask for the first person's things by ID.
READS: dict[str, Callable[[Theirs], list[dict[str, Any]]]] = {
    "/api/finance/accounts": lambda t: [{"include_hidden": True}],
    "/api/finance/transactions": lambda t: [
        {"account_id": str(t.account)},
        {"category_id": str(t.category)},
        {"counterparty_id": str(t.counterparty)},
    ],
    "/api/finance/insights/spending/month": lambda t: [
        {"month": "2026-10-01"},
        {"month": "2026-10-01", "account_id": str(t.account)},
        {"month": "2026-10-01", "category_id": str(t.category)},
        {"month": "2026-10-01", "merchant": str(t.counterparty)},
    ],
    "/api/finance/accounts/{account_id}/contributions": lambda t: [
        {"account_id": str(t.account), "month": "2026-10-01"}
    ],
    "/api/finance/splits/people/{person_id}": lambda t: [{"person_id": str(t.person)}],
    "/api/finance/splits/people/{person_id}/payments": lambda t: [{"person_id": str(t.person)}],
    "/api/finance/transactions/{transaction_id}/refundable": lambda t: [
        {"transaction_id": str(t.transaction)}
    ],
    "/api/health/activities/{activity_id}": lambda t: [{"activity_id": str(t.activity)}],
    "/api/health/activities/{activity_id}/file": lambda t: [{"activity_id": str(t.activity)}],
}


def test_every_route_is_covered() -> None:
    missing = {
        (method, path)
        for method, path in routes()
        if method != "GET"
        and not exempt(method, path)
        and (method, path) not in REFUSED
        and (method, path) not in HARMLESS
    }
    assert missing == set()
    # A read with an ID in its path has to say whose to ask for.
    assert {p for m, p in routes() if m == "GET" and "{" in p and not exempt(m, p)} <= set(READS)


async def fill(home: Home) -> Theirs:
    """Everything the hub can hold, for the first person."""
    data = await populate(home)
    await seed_health(home.owner.user_id)
    owner = home.owner.user_id
    # The second person linked the first's own account too, and waits for an answer.
    copy = await new_account(home, "Pessoal", home.member)
    async with get_sessionmaker()() as session, session.begin():
        request = JointRequest(account_id=copy, target_account_id=home.private)
        session.add(request)
    async with get_sessionmaker()() as session:

        async def one(query: Any) -> Any:
            found = await session.scalar(query.limit(1))
            assert found is not None, query
            return found

        transaction, other = sorted(data.owner_private)[:2]
        return Theirs(
            account=home.private,
            transaction=transaction,
            other_transaction=other,
            transfer=await one(select(Transfer.id).where(Transfer.user_id == owner)),
            category=home.categories["Groceries"],
            group=home.categories["Food"],
            counterparty=await one(select(Counterparty.id).where(Counterparty.user_id == owner)),
            rule=await one(select(Rule.id).where(Rule.user_id == owner)),
            series=await one(select(RecurringSeries.id).where(RecurringSeries.user_id == owner)),
            connection=await one(select(Connection.id).where(Connection.user_id == owner)),
            request=request.id,
            activity=await one(
                select(Activity.activity_id)
                .where(Activity.user_id == owner)
                .order_by(Activity.activity_id)
            ),
            person=await one(select(Person.id).where(Person.user_id == owner)),
            split=await one(select(Split.id).where(Split.user_id == owner)),
            paid_by_other=await one(
                select(Split.id).where(Split.user_id == owner, Split.paid_by.is_not(None))
            ),
            split_group=await one(select(SplitGroup.id).where(SplitGroup.user_id == owner)),
            settlement=await one(select(Settlement.id).where(Settlement.user_id == owner)),
        )


async def reads(home: Home) -> dict[str, tuple[int, str]]:
    """Every read without an ID, as this person."""
    found: dict[str, tuple[int, str]] = {}
    async with api(home.owner) as client:
        for method, path in sorted(routes()):
            if method != "GET" or "{" in path or exempt(method, path):
                continue
            params: dict[str, Any] = {}
            if path.endswith("spending/month"):
                params = {"month": "2026-10-01"}
            elif path.endswith("other-spending"):
                params = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
            elif path.endswith("sleep/night"):
                params = {"date": date.today().isoformat()}
            response = await client.get(path, params=params)
            assert response.status_code != 422, (path, response.text)
            found[path] = (response.status_code, response.text)
    return found


def rows_about(database_url: str, ids: set[str]) -> dict[str, set[str]]:
    """Each table's rows that name any of these IDs, as text."""
    found: dict[str, set[str]] = {}
    with psycopg.connect(database_url) as connection:
        tables = connection.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
            " WHERE table_schema IN ('core', 'finance', 'health') AND table_type = 'BASE TABLE'"
        ).fetchall()
        for schema, table in tables:
            query = sql.SQL("SELECT t::text FROM {}.{} t").format(
                sql.Identifier(schema), sql.Identifier(table)
            )
            rows = {row for (row,) in connection.execute(query).fetchall()}
            if about := {row for row in rows if any(id_ in row for id_ in ids)}:
                found[f"{schema}.{table}"] = about
    return found


async def belongings(database_url: str, home: Home) -> set[str]:
    """The IDs of everything two people sharing accounts have between them."""
    people = [home.owner.user_id, home.member.user_id]
    ids = {str(id_) for id_ in people}
    with psycopg.connect(database_url) as connection:
        queries: tuple[LiteralString, ...] = (
            "SELECT account_id FROM finance.account_owners WHERE user_id = ANY(%(who)s)",
            "SELECT t.id FROM finance.transactions t JOIN finance.account_owners o"
            " USING (account_id) WHERE o.user_id = ANY(%(who)s)",
            *(
                f"SELECT id FROM finance.{table} WHERE user_id = ANY(%(who)s)"  # noqa: S608
                for table in (
                    "connections",
                    "categories",
                    "counterparties",
                    "rules",
                    "transfers",
                    "budgets",
                    "recurring_series",
                    "people",
                    "splits",
                    "settlements",
                )
            ),
        )
        for query in queries:
            ids |= {str(id_) for (id_,) in connection.execute(query, {"who": people}).fetchall()}
    return ids


async def test_two_people_never_meet(
    migrated_database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HUBNISIO_AI_SECRETS_DIR", str(tmp_path))
    get_settings.cache_clear()
    # The bank is never reached: nothing here is the caller's to close.
    for provider in (finance_api.get_enable_banking, finance_api.bank_opener, finance_api.get_box):
        monkeypatch.setitem(app.dependency_overrides, provider, object)
    me = await make_home()  # their own accounts and one payment, before the other arrives
    MINE[me.private] = await add(me, "-12.34", 7, account=me.private, description="PADARIA")
    assert await ai_login(await email_of(me.owner), revoke=False) == 0
    role = ai_role_name(me.owner.user_id)
    login = Login(role, (tmp_path / role).read_text().strip())
    alone, views_alone = await reads(me), view_rows(login)

    home = await make_home()
    try:
        theirs = await fill(home)
        ids = await belongings(migrated_database, home)
        assert len(ids) > 150
        before = rows_about(migrated_database, ids)

        # What I read is, byte for byte, what I read before the other person came.
        assert await reads(me) == alone
        assert view_rows(login) == views_alone
        assert not any(id_ in row for rows in views_alone.values() for row in rows for id_ in ids)

        async with api(me.owner) as client:
            # Asked for by ID, theirs is empty or not there.
            for path, cases in READS.items():
                for params in cases(theirs):
                    url = path.format(**params)
                    query = {name: v for name, v in params.items() if f"{{{name}}}" not in path}
                    response = await client.get(url, params=query)
                    assert response.status_code in (200, 404), (path, response.text)
                    echoed = set(params.values())
                    leaked = [id_ for id_ in ids - echoed if id_ in response.text]
                    assert not leaked, (path, params)
                    if "{" in path:
                        assert response.status_code == 404, path

            for (method, path), writes in REFUSED.items():
                for write in writes:
                    url, body = write(theirs, me)
                    response = await client.request(method, f"/api/finance/{url}", json=body)
                    context = (method, path, response.text)
                    assert response.status_code in (404, 422), context
                    # Refused for what it names, not for its shape.
                    assert isinstance(response.json()["detail"], str), context
            jobs = InMemoryConnector()
            with job_app.replace_connector(jobs):
                for (method, _), write in HARMLESS.items():
                    url, body = write(theirs, me)
                    response = await client.request(method, f"/api/finance/{url}", json=body)
                    assert response.status_code in (200, 201, 202, 204, 404), (url, response.text)
            # Syncing the banks queued my own, and only mine.
            queued = [job["args"]["connection_id"] for job in jobs.jobs.values()]
            assert queued and not ids.intersection(queued)

        assert rows_about(migrated_database, ids) == before
    finally:
        await forget(home)
        await forget(me)
        get_settings.cache_clear()


def view_rows(login: Login) -> dict[str, list[str]]:
    """Every row the AI login can read. Exchange rates are the hub's, not a person's."""
    with psycopg.connect(login.dsn, autocommit=True) as connection:
        names = connection.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'analytics' AND c.relkind = 'v' AND c.relname <> 'fx_rates'"
        ).fetchall()
        assert len(names) > 25
        return {
            name: sorted(
                row
                for (row,) in connection.execute(
                    sql.SQL("SELECT v::text FROM analytics.{} v").format(sql.Identifier(name))
                ).fetchall()
            )
            for (name,) in names
        }

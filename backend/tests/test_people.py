"""The People page (M10 U4): the administrator adds somebody, who lands in an empty hub, and
removes them with all their data."""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from analytics_data import email_of, forget, populate
from health_data import seed_health
from passkeys import Authenticator
from people import Home, api, forget_nobodys_connections
from psycopg import sql
from sqlalchemy import select, update
from sqlalchemy.engine import make_url
from test_auth import browser, clean, enrol, production  # noqa: F401 (fixtures)
from test_isolation import exempt, routes
from test_roles import PASSWORD, clear

from hubnisio.cli import APP_LOGIN, ai_login, ai_role_name, app_login, bootstrap
from hubnisio.core.db import get_engine, get_sessionmaker
from hubnisio.core.models import AuditEvent, LoginSession, User
from hubnisio.core.settings import get_settings
from hubnisio.finance.models import AccountOwner

pytestmark = pytest.mark.anyio


def token_of(url: str) -> str:
    found = re.fullmatch(r"https://hub\.test/enrol#(\S+)", url)
    assert found
    return found[1]


def lasts(expires_at: str) -> timedelta:
    left = datetime.fromisoformat(expires_at) - datetime.now(UTC)
    return timedelta(minutes=round(left.total_seconds() / 60))


async def administrator(capsys: pytest.CaptureFixture[str]) -> str:
    """A link for a new administrator."""
    from hubnisio.cli import enrol_link

    email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
    assert await bootstrap(email, "Ana") == 0
    capsys.readouterr()
    assert await enrol_link(email, reset=False) == 0
    found = re.search(r"/enrol#(\S+)", capsys.readouterr().out)
    assert found
    return found[1]


@pytest.mark.usefixtures("production", "clean")
async def test_a_new_person_lands_in_an_empty_hub(capsys: pytest.CaptureFixture[str]) -> None:
    email = f"rui-{uuid.uuid4().hex[:8]}@example.com"
    async with browser() as admin, browser() as theirs:
        await enrol(admin, await administrator(capsys))
        body = {"name": " Rui ", "email": f" {email.upper()} "}
        added = await admin.post("/api/people", json=body)
        assert added.status_code == 201, added.text
        assert lasts(added.json()["expires_at"]) == timedelta(hours=24)
        assert (await admin.post("/api/people", json=body)).status_code == 409

        async def rui() -> dict[str, object]:
            people = (await admin.get("/api/people")).json()
            return next(person for person in people if person["email"] == email)

        waiting = await rui()
        assert (waiting["name"], waiting["is_admin"], waiting["is_you"]) == ("Rui", False, False)
        assert waiting["last_sign_in"] is None
        assert waiting["link_expires_at"] is not None

        await enrol(theirs, token_of(added.json()["url"]))
        me = (await theirs.get("/api/auth/me")).json()
        assert me == {"name": "Rui", "email": email, "signed_in": True, "is_admin": False}
        joined = await rui()
        assert joined["last_sign_in"] is not None
        assert joined["link_expires_at"] is None  # used up

        # Every page has something to say about nothing.
        for method, path in sorted(routes()):
            if method != "GET" or "{" in path or exempt(method, path):
                continue
            params = {"month": "2026-10-01"} if path.endswith("spending/month") else {}
            if path.endswith("sleep/night"):
                params = {"date": date.today().isoformat()}
            if path.endswith("other-spending"):
                params = {"date_from": "2026-10-01", "date_to": "2026-10-31"}
            response = await theirs.get(path, params=params)
            assert response.status_code in (200, 404), (path, response.text)
        assert (await theirs.get("/api/finance/accounts")).json() == []
        categories = (await theirs.get("/api/finance/categories")).json()
        assert "Food" in [group["name"] for group in categories]
        assert len((await theirs.get("/api/finance/rules")).json()) > 5

        # A link into a hub with somebody in it is short, and can shut out a lost device.
        url = f"/api/people/{joined['id']}/link"
        kept = await admin.post(url, json={})
        assert lasts(kept.json()["expires_at"]) == timedelta(minutes=15)
        assert (await theirs.get("/api/auth/me")).status_code == 200
        reset = await admin.post(url, json={"reset": True})
        assert (await theirs.get("/api/auth/me")).status_code == 401
        # Without passkeys, their data is still in there: a next link is as short.
        assert (await rui())["last_sign_in"] is not None
        reset = await admin.post(url, json={"reset": True})
        assert lasts(reset.json()["expires_at"]) == timedelta(minutes=15)
        replaced = {"token": token_of(kept.json()["url"])}
        assert (await theirs.post("/api/auth/enrol/options", json=replaced)).status_code == 404
        await enrol(theirs, token_of(reset.json()["url"]))

        assert (await admin.delete(f"/api/people/{joined['id']}")).status_code == 204
        assert (await theirs.get("/api/auth/me")).status_code == 401
        assert (await admin.delete(f"/api/people/{joined['id']}")).status_code == 404
    async with get_sessionmaker()() as session:
        events = list(
            await session.scalars(
                select(AuditEvent.event).where(AuditEvent.detail == str(joined["id"]))
            )
        )
    assert sorted(events) == ["person_added", "person_removed"]


async def test_only_the_administrator_and_never_themselves(home: Home) -> None:
    owner, member = home.owner.user_id, home.member.user_id
    person = {"name": "Eva", "email": "eva@example.com"}
    async with api(home.member) as client:
        for response in (
            await client.get("/api/people"),
            await client.post("/api/people", json=person),
            await client.post(f"/api/people/{owner}/link", json={}),
            await client.post(f"/api/people/{member}/link", json={}),
            await client.delete(f"/api/people/{owner}"),
            await client.delete(f"/api/people/{member}"),
        ):
            assert response.status_code == 403
    async with api(home.owner) as client:
        assert (await client.post(f"/api/people/{owner}/link", json={})).status_code == 409
        assert (await client.delete(f"/api/people/{owner}")).status_code == 409
        for bad in ({"name": "Eva", "email": "eva"}, {"name": "  ", "email": "eva@example.com"}):
            assert (await client.post("/api/people", json=bad)).status_code == 422


@pytest.mark.usefixtures("production", "clean")
async def test_changes_ask_for_the_passkey_again(capsys: pytest.CaptureFixture[str]) -> None:
    async with browser() as admin:
        device: Authenticator = await enrol(admin, await administrator(capsys))
        assert device
        someone = uuid.uuid4()
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(
                update(LoginSession).values(verified_at=datetime.now(UTC) - timedelta(minutes=6))
            )
        person = {"name": "Eva", "email": "eva@example.com"}
        for response in (
            await admin.post("/api/people", json=person),
            await admin.post(f"/api/people/{someone}/link", json={}),
            await admin.delete(f"/api/people/{someone}"),
        ):
            assert response.status_code == 403
            assert response.headers["x-hubnisio-reauth"] == "required"
        assert (await admin.get("/api/people")).status_code == 200


def rows(database_url: str) -> dict[str, set[str]]:
    """Every row a person's data can be in, as text."""
    with psycopg.connect(database_url) as connection:
        tables = connection.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
            " WHERE table_schema IN ('core', 'finance', 'health') AND table_type = 'BASE TABLE'"
        ).fetchall()
        return {
            f"{schema}.{table}": {
                row
                for (row,) in connection.execute(
                    sql.SQL("SELECT t::text FROM {}.{} t").format(
                        sql.Identifier(schema), sql.Identifier(table)
                    )
                ).fetchall()
            }
            for schema, table in tables
        }


async def test_removing_a_person_deletes_theirs_and_nothing_else(
    home: Home, migrated_database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HUBNISIO_AI_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("HUBNISIO_APP_DB_PASSWORD", PASSWORD)
    get_settings.cache_clear()
    before_them = rows(migrated_database)
    await populate(home)
    await seed_health(home.member.user_id)
    gone = home.member.user_id
    assert await ai_login(await email_of(home.member), revoke=False) == 0
    role = ai_role_name(gone)
    async with get_sessionmaker()() as session:
        accounts = select(AccountOwner.account_id).where(AccountOwner.user_id == gone)
        shared = accounts.where(AccountOwner.account_id.in_([home.shared, home.savings]))
        alone = {str(id_) for id_ in await session.scalars(accounts)} - {
            str(id_) for id_ in await session.scalars(shared)
        }
    assert alone
    before = rows(migrated_database)
    try:
        # As on the server, where the API's login can change rows and little else.
        assert await app_login() == 0
        await get_engine().dispose()
        url = make_url(migrated_database).set(username=APP_LOGIN, password=PASSWORD)
        with monkeypatch.context() as server:
            server.setenv("HUBNISIO_DATABASE_URL", url.render_as_string(hide_password=False))
            clear()
            async with api(home.owner) as client:
                assert (await client.delete(f"/api/people/{gone}")).status_code == 204
            await get_engine().dispose()
        clear()
        after = rows(migrated_database)
        # Nothing names them or their accounts any more, but the audit log's record of it.
        for table, found in after.items():
            for row in found - before_them[table]:
                about = [id_ for id_ in ({str(gone), role} | alone) if id_ in row]
                assert not about or (table == "core.audit_log" and "person_removed" in row), table
        # And only what named them went: the rest is as it was.
        lost = {table: before[table] - after[table] for table in before}
        owned = str(home.owner.user_id)
        assert not any(owned in row for found in lost.values() for row in found)
        kept = {str(home.shared), str(home.savings), str(home.private)}
        for table in ("finance.transactions", "finance.accounts", "finance.balance_snapshots"):
            assert not any(id_ in row for row in lost[table] for id_ in kept), table

        with psycopg.connect(migrated_database) as connection:
            exists = "SELECT count(*) FROM pg_roles WHERE rolname = %s"
            assert connection.execute(exists, (role,)).fetchone() == (1,)
            # The next migration run drops their AI login, which showed nothing already.
            assert await app_login() == 0
            assert connection.execute(exists, (role,)).fetchone() == (0,)
        assert not (tmp_path / role).exists()
        async with get_sessionmaker()() as session:
            assert await session.get(User, gone) is None
    finally:
        await forget(home)
        await forget_nobodys_connections()
        get_settings.cache_clear()

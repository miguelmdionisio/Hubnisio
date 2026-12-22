"""The API and worker log in as a role that changes rows, not tables (M5 S3, migration 0023)."""

import os
from collections.abc import AsyncIterator

import psycopg
import pytest
from households import Home, add, api, refresh
from sqlalchemy.engine import make_url

from hubnisio.cli import APP_LOGIN, ai_login, app_login
from hubnisio.core.db import get_engine, get_sessionmaker
from hubnisio.core.settings import get_settings
from hubnisio.jobs import app as job_app

PASSWORD = "app-test-password"  # noqa: S105 (made up, for the test database)
CACHES = (get_settings, get_engine, get_sessionmaker)


def clear() -> None:
    for cached in CACHES:
        cached.cache_clear()


@pytest.fixture
async def app_url(migrated_database: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """The login made as the migrations' service makes it, and its connection string."""
    monkeypatch.setenv("HUBNISIO_APP_DB_PASSWORD", PASSWORD)
    clear()
    assert await app_login() == 0
    assert await app_login() == 0  # every start runs it again
    await get_engine().dispose()
    url = make_url(migrated_database).set(username=APP_LOGIN, password=PASSWORD)
    yield url.render_as_string(hide_password=False)


@pytest.mark.anyio
async def test_the_app_role_cannot_change_tables(app_url: str) -> None:
    async with await psycopg.AsyncConnection.connect(app_url, autocommit=True) as connection:
        for statement in (
            "CREATE TABLE core.mine (id int)",
            "CREATE TABLE public.mine (id int)",
            "CREATE TEMPORARY TABLE mine (id int)",
            "CREATE SCHEMA mine",
            "DROP TABLE core.users",
            "DROP TABLE procrastinate.procrastinate_jobs",
            "ALTER TABLE finance.transactions ADD COLUMN mine int",
            "TRUNCATE finance.transactions",
            "CREATE ROLE mine",
            "UPDATE core.audit_log SET event = 'x'",
            "DELETE FROM core.audit_log",
            "INSERT INTO core.ai_logins (role_name, user_id) VALUES ('x', gen_random_uuid())",
            "SELECT * FROM public.alembic_version",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await connection.execute(statement)


@pytest.mark.anyio
async def test_the_app_role_reads_and_writes_every_table(
    app_url: str, migrated_database: str
) -> None:
    async with await psycopg.AsyncConnection.connect(migrated_database) as owner:
        # A table a later migration adds is granted too.
        await owner.execute("CREATE TABLE core.added_later (id int)")
        rows = await owner.execute(
            """
            SELECT schemaname || '.' || tablename,
                   has_table_privilege(%s, format('%%I.%%I', schemaname, tablename), 'SELECT'),
                   has_table_privilege(%s, format('%%I.%%I', schemaname, tablename), 'INSERT'),
                   has_table_privilege(%s, format('%%I.%%I', schemaname, tablename), 'DELETE')
            FROM pg_tables WHERE schemaname IN ('core', 'finance', 'health', 'procrastinate')
            """,
            (APP_LOGIN,) * 3,
        )
        grants = {name: (read, insert, delete) async for name, read, insert, delete in rows}
        await owner.rollback()
    assert len(grants) > 40
    assert grants.pop("core.audit_log") == (True, True, False)
    assert grants.pop("core.ai_logins") == (True, False, False)
    assert grants.pop("core.ai_calls") == (True, False, False)
    assert grants.pop("core.backups") == (True, False, False)
    assert {name for name, value in grants.items() if value != (True, True, True)} == set()


@pytest.mark.anyio
async def test_the_app_and_its_job_queue_work_as_that_role(home: Home, app_url: str) -> None:
    await add(home, "-12.50", 3, description="Padaria")
    previous = os.environ["HUBNISIO_DATABASE_URL"]
    os.environ["HUBNISIO_DATABASE_URL"] = app_url
    clear()
    try:
        await refresh(home)  # categorization: reads and writes across the finance tables
        async with api(home.owner) as client:
            assert (await client.get("/api/finance/accounts")).status_code == 200
            assert (await client.get("/api/health")).json()["database"] == "ok"
        async with job_app.open_async():
            task = job_app.tasks["remove_old_jobs"]
            job_id = await task.configure(schedule_in={"hours": 1}).defer_async(timestamp=0)
            await job_app.job_manager.cancel_job_by_id_async(job_id, delete_job=True)
        # ai-login makes roles, so it says to run as the owner.
        assert await ai_login("nobody@example.com", revoke=False) == 1
    finally:
        await get_engine().dispose()
        os.environ["HUBNISIO_DATABASE_URL"] = previous
        clear()

"""The hub's side of the nightly backup (M5 S4): its login, the alert when it is overdue, and
checking provider secrets after a restore."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from people import Home
from sqlalchemy import delete, select, update
from sqlalchemy.engine import make_url

from hubnisio import cli
from hubnisio.cli import BACKUP_LOGIN, app_login
from hubnisio.core import backups
from hubnisio.core.crypto import SecretBox
from hubnisio.core.db import get_engine, get_sessionmaker
from hubnisio.core.models import AlertKind, Backup
from hubnisio.core.settings import get_settings
from hubnisio.finance import linking
from hubnisio.finance.models import BankApp, Connection
from hubnisio.health.models import Connection as HealthConnection

CACHES = (get_settings, get_engine, get_sessionmaker)


@pytest.fixture
async def backup_url(migrated_database: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """The backup's login, made as the migrations' service makes it."""
    monkeypatch.setenv("HUBNISIO_APP_DB_PASSWORD", "app-test-password")
    monkeypatch.setenv("HUBNISIO_BACKUP_DB_PASSWORD", "backup-test-password")
    for cached in CACHES:
        cached.cache_clear()
    assert await app_login() == 0
    await get_engine().dispose()
    url = make_url(migrated_database).set(username=BACKUP_LOGIN, password="backup-test-password")  # noqa: S106
    yield url.render_as_string(hide_password=False)


@pytest.mark.anyio
async def test_the_backup_login_reads_everything_and_adds_only_its_record(backup_url: str) -> None:
    async with await psycopg.AsyncConnection.connect(backup_url, autocommit=True) as connection:
        unreadable = await connection.execute(
            """
            SELECT format('%I.%I', schemaname, tablename) FROM pg_tables
            WHERE schemaname IN ('core', 'finance', 'health', 'procrastinate', 'public')
              AND NOT has_table_privilege(format('%I.%I', schemaname, tablename), 'SELECT')
            """
        )
        assert await unreadable.fetchall() == []
        await connection.execute("INSERT INTO core.backups (snapshot_id) VALUES ('test')")
        for statement in (
            "DELETE FROM core.backups",
            "UPDATE core.backups SET finished_at = now()",
            "UPDATE core.users SET email = 'x'",
            "DELETE FROM finance.transactions",
            "CREATE TABLE core.mine (id int)",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await connection.execute(statement)


@pytest.mark.anyio
async def test_an_overdue_backup_alerts_the_administrators(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "backups_expected", True)
    now = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        await session.execute(delete(Backup))
        never = await backups.backup_alerts(session, now)
        owners = {alert.user_id for alert in never}
        assert home.owner.user_id in owners
        assert home.member.user_id not in owners
        assert {alert.kind for alert in never} == {AlertKind.BACKUP_STALE}

        session.add(Backup(snapshot_id="a", finished_at=now - timedelta(hours=47)))
        await session.flush()
        assert await backups.backup_alerts(session, now) == []

        late = await backups.backup_alerts(session, now + timedelta(hours=2))
        assert {alert.user_id for alert in late} == owners
        assert late[0].key != never[0].key

        monkeypatch.setattr(get_settings(), "backups_expected", False)
        assert await backups.backup_alerts(session, now + timedelta(days=9)) == []
        await session.rollback()


@pytest.mark.anyio
async def test_check_secrets_finds_one_that_does_not_decrypt(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    box = SecretBox({1: bytes(32)})
    async with get_sessionmaker()() as session, session.begin():
        # Other tests' connections hold made-up values; count this one alone.
        await session.execute(
            update(Connection).values(session_id_encrypted=None, key_encrypted=None)
        )
        await session.execute(update(HealthConnection).values(key_encrypted=None))
        await session.execute(delete(BankApp))
        connection = await session.scalar(
            select(Connection).where(Connection.user_id == home.owner.user_id)
        )
        assert connection is not None
        context = linking.session_id_context(connection.id)
        connection.session_id_encrypted = box.encrypt("made-up", context)

    monkeypatch.setattr(cli, "get_secret_box", lambda: box)
    assert await cli.check_secrets() == 0
    monkeypatch.setattr(cli, "get_secret_box", lambda: SecretBox({1: bytes([1]) * 32}))
    assert await cli.check_secrets() == 1
    assert capsys.readouterr().out.splitlines() == [
        "Provider secrets: 1 of 1 decrypt.",
        "Provider secrets: 0 of 1 decrypt.",
    ]

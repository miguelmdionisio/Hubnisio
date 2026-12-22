"""Admin commands: `python -m hubnisio.cli <command> --help`."""

import argparse
import asyncio
import os
import re
import secrets
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import LiteralString

import httpx
import psycopg
from cryptography.exceptions import InvalidTag
from psycopg import sql
from psycopg.rows import TupleRow
from pydantic import ValidationError
from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import push, sessions
from hubnisio.core.auth import Principal
from hubnisio.core.auth_api import ENROLMENT_TTL
from hubnisio.core.crypto import get_secret_box
from hubnisio.core.db import get_engine, get_sessionmaker
from hubnisio.core.models import (
    AiLogin,
    EnrolmentLink,
    Household,
    HouseholdMember,
    HouseholdRole,
    LoginSession,
    Passkey,
    PushSubscription,
    User,
)
from hubnisio.core.settings import get_settings
from hubnisio.finance import linking, tasks
from hubnisio.finance.categorize.run import run_all
from hubnisio.finance.defaults import seed_household
from hubnisio.finance.fx.sources import FxClient
from hubnisio.finance.fx.store import earliest_transaction_day, rate_summary, refresh_rates
from hubnisio.finance.ingest.renormalize import renormalize_account
from hubnisio.finance.linking import link_trading212
from hubnisio.finance.models import Account, Connection, RecurringSeries
from hubnisio.finance.prices.sources import PriceClient
from hubnisio.finance.prices.store import price_summary, refresh_prices, set_symbol
from hubnisio.finance.providers.trading212.client import Trading212Client
from hubnisio.finance.providers.trading212.errors import (
    KeyFileError,
    KeyRejected,
    MissingPermission,
    Trading212Error,
)
from hubnisio.finance.recurring.run import detect_recurring
from hubnisio.finance.sync import SyncTrigger
from hubnisio.health import sync as health_sync
from hubnisio.health import tasks as health_tasks
from hubnisio.health.ingest import fact_counts, renormalize_member
from hubnisio.health.models import Connection as HealthConnection
from hubnisio.health.models import ConnectionStatus as HealthStatus
from hubnisio.health.models import ProviderName as HealthProvider
from hubnisio.health.providers.garmin import errors as garmin
from hubnisio.health.providers.garmin.client import GarminClient
from hubnisio.health.providers.garmin.normalize import normalize as garmin_normalize
from hubnisio.health.scoping import of_member
from hubnisio.jobs import app as job_app


async def bootstrap(email: str, name: str, household_name: str) -> int:
    """Create the first user, their household (with default categories and rules) and their
    owner membership."""
    email = email.strip().lower()
    async with get_sessionmaker()() as session, session.begin():
        if await session.scalar(select(User.id).where(User.email == email)) is not None:
            print(f"A user with email {email} already exists.", file=sys.stderr)
            return 1
        user = User(email=email, display_name=name)
        household = Household(name=household_name)
        session.add_all([user, household])
        await session.flush()
        session.add(
            HouseholdMember(household_id=household.id, user_id=user.id, role=HouseholdRole.OWNER)
        )
        await seed_household(session, household.id)
    print(f"Created {email}, owner of household {household_name!r}.")
    return 0


async def renormalize(account_id: uuid.UUID | None) -> int:
    """Rebuild transactions, balances, fills and holdings from stored payloads, one account per
    transaction."""
    sessionmaker = get_sessionmaker()
    if account_id is None:
        async with sessionmaker() as session:
            account_ids = list(await session.scalars(select(Account.id).order_by(Account.id)))
    else:
        account_ids = [account_id]
    for current in account_ids:
        async with sessionmaker() as session, session.begin():
            result = await renormalize_account(session, current)
        fills = f", {result.fills} fills" if result.fills else ""
        print(
            f"Account {current}: replayed {result.syncs} syncs, {result.transactions} "
            f"transactions, {result.removed} removed{fills}."
        )
    return 0


async def recategorize(household_id: uuid.UUID | None) -> int:
    """Pair transfers and categorize every transaction again, one household per transaction."""
    sessionmaker = get_sessionmaker()
    if household_id is None:
        async with sessionmaker() as session:
            household_ids = list(await session.scalars(select(Household.id).order_by(Household.id)))
    else:
        household_ids = [household_id]
    for current in household_ids:
        async with sessionmaker() as session, session.begin():
            result = await run_all(session, current)
        print(
            f"Household {current}: {result.processed} transactions, {result.categorized} with a "
            f"category, {result.counterparties_created} new counterparties."
        )
    return 0


async def detect_recurring_series(household_id: uuid.UUID | None) -> int:
    """Re-detect recurring series, then count them by cadence, kind, status and review."""
    sessionmaker = get_sessionmaker()
    if household_id is None:
        async with sessionmaker() as session:
            household_ids = list(await session.scalars(select(Household.id).order_by(Household.id)))
    else:
        household_ids = [household_id]
    for current in household_ids:
        async with sessionmaker() as session, session.begin():
            result = await detect_recurring(session, current, date.today())
            counts = await session.execute(
                select(
                    RecurringSeries.cadence,
                    RecurringSeries.kind,
                    RecurringSeries.status,
                    RecurringSeries.review,
                    func.count(),
                )
                .where(RecurringSeries.household_id == current)
                .group_by(
                    RecurringSeries.cadence,
                    RecurringSeries.kind,
                    RecurringSeries.status,
                    RecurringSeries.review,
                )
                .order_by(RecurringSeries.cadence, RecurringSeries.kind, RecurringSeries.status)
            )
            print(f"Household {current}: {result.series} series detected, {result.created} new.")
            for cadence, kind, status, review, count in counts:
                print(f"  {cadence} {kind}, {status}, {review}: {count}")
    return 0


async def fx_backfill(since: date | None) -> int:
    """Fetch the exchange rates the hub's currencies are missing since `since` (default: the
    earliest transaction), then show what is stored."""
    async with FxClient() as client, get_sessionmaker()() as session, session.begin():
        if since is None:
            since = await earliest_transaction_day(session)
        result = await refresh_rates(session, client, since=since)
        stored = await rate_summary(session)
    print(f"Fetched rates since {since or 'the first day each currency appears'}.")
    for (currency, source), rows in sorted(result.written.items()):
        print(f"{currency} ({source}): {rows} rows written.")
    if not result.written:
        print("Nothing new to write.")
    for item in stored:
        print(
            f"Stored {item.currency} ({item.source}): {item.rows} rows, "
            f"{item.first} to {item.last}."
        )
    for currency, error in sorted(result.failed.items()):
        print(f"{currency} failed: {error}", file=sys.stderr)
    return 1 if result.failed else 0


async def prices_backfill(since: date | None) -> int:
    """Rebuild the prices from trades and positions, find the instruments' symbols, and fetch
    their missing closes since `since` (default: each one's first day held). Then show what is
    stored."""
    async with PriceClient() as client, get_sessionmaker()() as session, session.begin():
        result = await refresh_prices(session, client, since=since or date.min)
        stored = await price_summary(session)
    for ticker, symbol in sorted(result.found.items()):
        print(f"{ticker}: found as {symbol}.")
    for ticker, rows in sorted(result.written.items()):
        print(f"{ticker}: {rows} closes written.")
    if not result.written:
        print("No new closes to write.")
    for item in stored:
        print(
            f"Stored {item.source}: {item.rows} prices of {item.instruments} instruments, "
            f"{item.first} to {item.last}."
        )
    for ticker in sorted(result.unmapped):
        print(f"{ticker}: no symbol found; set one with prices-symbol.", file=sys.stderr)
    for ticker, error in sorted(result.failed.items()):
        print(f"{ticker} failed: {error}", file=sys.stderr)
    return 1 if result.failed or result.unmapped else 0


async def prices_symbol(ticker: str, symbol: str | None) -> int:
    """Set an instrument's symbol at the price source by hand, or let it be found again, then
    fetch its closes."""
    async with get_sessionmaker()() as session, session.begin():
        if not await set_symbol(session, ticker, symbol):
            print(f"No instrument has the ticker {ticker}.", file=sys.stderr)
            return 1
    print(f"{ticker}: {f'symbol set to {symbol}' if symbol else 'symbol to be found again'}.")
    return await prices_backfill(None)


# A file in the keys folder: no path, no hidden files.
KEY_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


async def t212_link(
    email: str,
    key_file: str,
    *,
    client_factory: Callable[[Path], Trading212Client] = Trading212Client,
) -> int:
    """Link the Trading 212 account a key file reads for a member (ADR-0008), then queue its
    first sync. Prints no key, value or account number."""
    email = email.strip().lower()
    if not KEY_FILE_NAME.fullmatch(key_file):
        print("--key-file takes a file's name in the keys folder, e.g. invest.", file=sys.stderr)
        return 1
    path = get_settings().trading212_keys_dir / key_file
    async with get_sessionmaker()() as session:
        member = (
            await session.execute(
                select(HouseholdMember.user_id, HouseholdMember.household_id, HouseholdMember.role)
                .join(User, User.id == HouseholdMember.user_id)
                .where(User.email == email)
            )
        ).one_or_none()
    if member is None:
        print(f"No household member has the email {email}.", file=sys.stderr)
        return 1
    principal = Principal(member.user_id, member.household_id, member.role)

    try:
        async with client_factory(path) as client:
            summary = await client.get_summary()
    except KeyFileError as exc:
        print(f"{exc.message} See the README for the format.", file=sys.stderr)
        return 1
    except KeyRejected:
        print(
            "Trading 212 rejected the key. Check it, and the IP addresses it's limited to.",
            file=sys.stderr,
        )
        return 1
    except MissingPermission:
        print("The key lacks the Account data permission.", file=sys.stderr)
        return 1
    except (Trading212Error, httpx.HTTPError, ValidationError) as exc:
        print(f"Couldn't read the account summary: {exc}.", file=sys.stderr)
        return 1

    async with get_sessionmaker()() as session, session.begin():
        connection, account = await link_trading212(
            session, principal, key_file=key_file, summary=summary
        )
    async with job_app.open_async():
        await tasks.defer_sync(connection.id, trigger=SyncTrigger.INITIAL)
    print(
        f"Linked Trading 212 for {email}: account {account.id}. Its first sync is queued; "
        "the worker fetches the whole history."
    )
    return 0


async def _member_id(email: str) -> uuid.UUID | None:
    async with get_sessionmaker()() as session:
        return await session.scalar(
            select(User.id).where(
                User.email == email, exists().where(HouseholdMember.user_id == User.id)
            )
        )


async def garmin_link(
    email: str,
    key_file: str,
    key_expires: date,
    *,
    client_factory: Callable[[Path], GarminClient] = GarminClient,
) -> int:
    """Link a member's Garmin account from a personal API key file (ADR-0009), then queue its
    first sync. Garmin doesn't say when a key lapses, so the member gives the date. Prints no
    key or value."""
    email = email.strip().lower()
    if not KEY_FILE_NAME.fullmatch(key_file):
        print("--key-file takes a file's name in the keys folder, e.g. garmin.", file=sys.stderr)
        return 1
    if key_expires <= date.today():
        print("--key-expires must be a day after today.", file=sys.stderr)
        return 1
    user_id = await _member_id(email)
    if user_id is None:
        print(f"No household member has the email {email}.", file=sys.stderr)
        return 1
    path = get_settings().garmin_keys_dir / key_file
    try:
        async with client_factory(path) as client:
            profile = await client.get_profile()
    except garmin.KeyFileError as exc:
        print(f"{exc.message} See the README for the format.", file=sys.stderr)
        return 1
    except garmin.KeyRejected:
        print("Garmin rejected the key. Check it, or make a new one.", file=sys.stderr)
        return 1
    except (garmin.GarminError, httpx.HTTPError) as exc:
        print(f"Couldn't read the Garmin profile: {exc}.", file=sys.stderr)
        return 1
    time_zone = garmin_normalize("profile", profile.raw, None).time_zone

    async with get_sessionmaker()() as session, session.begin():
        connection = await session.scalar(
            select(HealthConnection).where(
                of_member(HealthConnection, user_id),
                HealthConnection.provider == HealthProvider.GARMIN,
            )
        )
        if connection is None:
            connection = HealthConnection(user_id=user_id, provider=HealthProvider.GARMIN)
            session.add(connection)
        connection.key_file = key_file
        connection.key_expires_on = key_expires
        connection.status = HealthStatus.ACTIVE
        connection.time_zone = time_zone or connection.time_zone
        await session.flush()
        connection_id = connection.id
    async with job_app.open_async():
        await health_tasks.defer_sync(connection_id, trigger=health_sync.SyncTrigger.INITIAL)
    print(
        f"Linked Garmin for {email}, its key valid until {key_expires}. Its first sync is "
        f"queued; the worker reads everything since {health_sync.BACKFILL_START}."
    )
    return 0


async def enrol_link(email: str, *, reset: bool) -> int:
    """Print a one-time link that adds a passkey for a member: the first one, and the way back
    in after losing a device. `reset` first removes every passkey and signs every device out."""
    email = email.strip().lower()
    user_id = await _member_id(email)
    if user_id is None:
        print(f"No household member has the email {email}.", file=sys.stderr)
        return 1
    token = sessions.new_token()
    async with get_sessionmaker()() as session, session.begin():
        if reset:
            await session.execute(
                delete(PushSubscription).where(PushSubscription.user_id == user_id)
            )
            await session.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
            await session.execute(delete(Passkey).where(Passkey.user_id == user_id))
        # A new link replaces the member's earlier one.
        await session.execute(delete(EnrolmentLink).where(EnrolmentLink.user_id == user_id))
        session.add(
            EnrolmentLink(
                user_id=user_id,
                token_hash=sessions.hash_token(token),
                expires_at=datetime.now(UTC) + ENROLMENT_TTL,
            )
        )
        await sessions.record(
            session,
            "enrolment_link",
            client="cli",
            user_id=user_id,
            detail="passkeys and devices removed" if reset else "",
        )
    if reset:
        print(f"Removed every passkey of {email} and signed their devices out.")
    minutes = int(ENROLMENT_TTL.total_seconds() // 60)
    print(f"Open this on the device to enrol, within {minutes} minutes. It works once:")
    print(f"{get_settings().public_origin}/enrol#{token}")
    return 0


async def _garmin_connections(email: str | None) -> list[tuple[uuid.UUID, uuid.UUID]] | None:
    """The active Garmin connections (ID, member), of one member or all; None: none found."""
    user_id = None
    if email is not None:
        user_id = await _member_id(email.strip().lower())
        if user_id is None:
            print(f"No household member has the email {email}.", file=sys.stderr)
            return None
    async with get_sessionmaker()() as session:
        query = select(HealthConnection.id, HealthConnection.user_id).where(
            HealthConnection.status == HealthStatus.ACTIVE
        )
        if user_id is not None:
            query = query.where(of_member(HealthConnection, user_id))
        rows = [
            (id_, user) for id_, user in await session.execute(query.order_by(HealthConnection.id))
        ]
    if not rows:
        print("No active Garmin connection.", file=sys.stderr)
        return None
    return rows


async def _print_health_counts(user_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as session:
        counts = await fact_counts(session, user_id)
    for name, count in counts.items():
        print(f"  {name}: {count}")


async def garmin_sync(
    email: str | None,
    *,
    since: date | None = None,
    kinds: list[str] | None = None,
    client_factory: Callable[[HealthConnection], GarminClient] | None = None,
) -> int:
    """Sync Garmin here rather than in the worker: from each kind's cursor, or, as a backfill,
    every kind from `since`. Prints counts, never values."""
    connections = await _garmin_connections(email)
    if connections is None:
        return 1
    failed = False
    trigger = health_sync.SyncTrigger.BACKFILL if since else health_sync.SyncTrigger.USER
    for connection_id, user_id in connections:
        outcome = await health_sync.sync_connection(
            connection_id, trigger=trigger, since=since, kinds=kinds, client_factory=client_factory
        )
        skipped = f", skipped {', '.join(outcome.skipped)}" if outcome.skipped else ""
        result = "synced" if outcome.succeeded else f"failed ({outcome.error_code})"
        print(f"Connection {connection_id}: {result}, {outcome.payloads} replies{skipped}.")
        await _print_health_counts(user_id)
        failed = failed or not outcome.succeeded
    return 1 if failed else 0


async def garmin_renormalize(email: str | None) -> int:
    """Rebuild members' health rows from their stored Garmin replies."""
    connections = await _garmin_connections(email)
    if connections is None:
        return 1
    for user_id in sorted({user_id for _, user_id in connections}):
        async with get_sessionmaker()() as session, session.begin():
            result = await renormalize_member(session, user_id)
        failed = f", {result.failed_files} failed" if result.failed_files else ""
        print(
            f"Member {user_id}: replayed {result.payloads} replies, "
            f"parsed {result.files} activity files{failed}."
        )
        for name, count in result.counts.items():
            print(f"  {name}: {count}")
    return 0


# The logins of the API and worker and of the backup, each in the group a migration grants to.
APP_LOGIN, APP_GROUP = "hubnisio_app", "hub_app"
BACKUP_LOGIN, BACKUP_GROUP = "hubnisio_backup", "hub_backup"


async def app_login() -> int:
    """Create the logins of the API and worker, and of the backup, or set their passwords again
    (M5 S3, S4). Run by the migrations' service, as the owner; the passwords come from
    HUBNISIO_APP_DB_PASSWORD and, where backups run, HUBNISIO_BACKUP_DB_PASSWORD."""
    settings = get_settings()
    app_password = settings.app_db_password
    if app_password is None or not app_password.get_secret_value():
        print("HUBNISIO_APP_DB_PASSWORD is not set.", file=sys.stderr)
        return 1
    logins = [(APP_LOGIN, APP_GROUP, app_password.get_secret_value())]
    if settings.backup_db_password and settings.backup_db_password.get_secret_value():
        password = settings.backup_db_password.get_secret_value()
        logins.append((BACKUP_LOGIN, BACKUP_GROUP, password))
    async with get_sessionmaker()() as session, session.begin():
        driver = await _driver_connection(session)
        # As migration 0023 did: a database restored from a dump doesn't carry this.
        database = sql.Identifier(await session.scalar(text("SELECT current_database()")))
        await driver.execute(
            sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(database)
        )
        for login, group, password in logins:
            await _set_login(session, driver, login, group, password)
    print(f"Ready: {', '.join(login for login, _, _ in logins)}.")
    return 0


async def _set_login(
    session: AsyncSession,
    driver: psycopg.AsyncConnection[TupleRow],
    login: str,
    group: str,
    password: str,
) -> None:
    role = sql.Identifier(login)
    if not await session.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": login}):
        await driver.execute(sql.SQL("CREATE ROLE {}").format(role))
    # Hashed here, so the password never reaches the server, or its logs, in the clear.
    verifier = driver.pgconn.encrypt_password(password.encode(), login.encode(), b"scram-sha-256")
    await driver.execute(
        sql.SQL(
            "ALTER ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS PASSWORD {}"
        ).format(role, sql.Literal(verifier.decode()))
    )
    await driver.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), role))


async def check_secrets() -> int:
    """Decrypt every stored provider secret, for after a restore: the database comes from the
    backup, the keys from the password manager, and they have to match."""
    box = get_secret_box()
    async with get_sessionmaker()() as session:
        connections = (
            await session.scalars(
                select(Connection).where(Connection.session_id_encrypted.is_not(None))
            )
        ).all()
    failed = 0
    for connection in connections:
        try:
            box.decrypt(
                connection.session_id_encrypted or "", linking.session_id_context(connection.id)
            )
        except InvalidTag, ValueError:
            failed += 1
    print(f"Provider secrets: {len(connections) - failed} of {len(connections)} decrypt.")
    return 1 if failed else 0


async def _creates_roles(session: AsyncSession) -> bool:
    return bool(
        await session.scalar(
            text("SELECT rolcreaterole OR rolsuper FROM pg_roles WHERE rolname = current_user")
        )
    )


AI_GROUP = "hub_ai"
# Set on every AI login: read-only transactions and short statements by default. The grants
# are what keep it out of everything but `analytics`; these only make the defaults safe.
AI_ROLE_SETTINGS: dict[LiteralString, str] = {
    "default_transaction_read_only": "on",
    "statement_timeout": "30s",
    "search_path": "analytics",
}


def ai_role_name(user_id: uuid.UUID) -> str:
    """A UUIDv7 starts with its timestamp, so the name takes the random end."""
    return f"{AI_GROUP}_{user_id.hex[-12:]}"


async def ai_login(email: str, *, revoke: bool) -> int:
    """Create a member's Postgres login for AI access (ADR-0006), or drop it. The login's
    connection string goes to a file in the AI secrets folder; its password is never printed."""
    email = email.strip().lower()
    settings = get_settings()
    async with get_sessionmaker()() as session, session.begin():
        if not await _creates_roles(session):
            print(
                "ai-login makes database roles, so it runs as the owner: "
                "docker compose run --rm migrate python -m hubnisio.cli ai-login …",
                file=sys.stderr,
            )
            return 1
        user_id = await session.scalar(
            select(User.id).where(
                User.email == email, exists().where(HouseholdMember.user_id == User.id)
            )
        )
        if user_id is None:
            print(f"No household member has the email {email}.", file=sys.stderr)
            return 1
        role = ai_role_name(user_id)
        path = settings.ai_secrets_dir / role
        login = await session.get(AiLogin, role)
        driver = await _driver_connection(session)

        if revoke:
            if login is None:
                print(f"{email} has no AI login.", file=sys.stderr)
                return 1
            # Without its mapping the views show the login nothing, open sessions included.
            await session.delete(login)
            await session.flush()
            await session.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = :r"),
                {"r": role},
            )
            await driver.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
            path.unlink(missing_ok=True)
            print(f"Revoked the AI login {role} of {email}.")
            return 0

        role_exists = await session.scalar(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}
        )
        if login is not None and role_exists:
            print(f"{email} already has the AI login {role}.", file=sys.stderr)
            return 1
        if role_exists:
            print(f"A role {role} exists but isn't an AI login: drop it first.", file=sys.stderr)
            return 1
        password = secrets.token_urlsafe(32)
        # Hashed here, so the password never reaches the server, or its logs, in the clear.
        verifier = driver.pgconn.encrypt_password(
            password.encode(), role.encode(), b"scram-sha-256"
        )
        await driver.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                sql.Identifier(role), sql.Literal(verifier.decode()), sql.Identifier(AI_GROUP)
            )
        )
        for name, value in AI_ROLE_SETTINGS.items():
            await driver.execute(
                sql.SQL("ALTER ROLE {} SET {} = {}").format(
                    sql.Identifier(role), sql.SQL(name), sql.Literal(value)
                )
            )
        if login is None:
            session.add(AiLogin(role_name=role, user_id=user_id))
        await session.flush()
        url = make_url(settings.database_url).set(username=role, password=password)
        _write_secret(path, url.render_as_string(hide_password=False))
    print(f"Created the AI login {role} for {email}. Its connection string is in {path}.")
    return 0


async def _driver_connection(session: AsyncSession) -> psycopg.AsyncConnection[TupleRow]:
    """The session's psycopg connection, in its transaction: for statements that take
    identifiers and literals rather than parameters."""
    raw = await (await session.connection()).get_raw_connection()
    driver = raw.driver_connection
    if not isinstance(driver, psycopg.AsyncConnection):
        raise TypeError(f"Expected a psycopg connection, got {type(driver)}")
    return driver


def _write_secret(path: Path, content: str) -> None:
    """Readable by its owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(content + "\n")


def push_keys() -> int:
    """Make the hub's VAPID key for Web Push (M9 P6), once. A new key would orphan every
    phone's subscription, so an existing one is kept. The key itself is never printed."""
    path = push.vapid_key_path()
    if path.exists():
        print(f"A push key exists already in {path.parent}; kept.")
        return 0
    push.generate_vapid_key(path)
    path.chmod(0o600)
    print(f"Push key written to {path.parent}.")
    return 0


async def push_test(email: str) -> int:
    """Send a test notification to every device of the member."""
    user_id = await _member_id(email)
    if user_id is None:
        print(f"No member with the email {email}.", file=sys.stderr)
        return 1
    async with get_sessionmaker()() as session:
        result = await push.send(
            session,
            user_id,
            push.Message(title="Hubnisio", body="A test from the PC.", tag="test"),
        )
        await session.commit()
    print(f"Sent to {result.sent} device(s); {result.failed} failed, {result.removed} removed.")
    return 0 if result.sent else 1


async def _run(args: argparse.Namespace) -> int:
    try:
        match args.command:
            case "bootstrap":
                return await bootstrap(args.email, args.name, args.household)
            case "enrol-link":
                return await enrol_link(args.email, reset=args.reset)
            case "check-secrets":
                return await check_secrets()
            case "app-login":
                return await app_login()
            case "ai-login":
                return await ai_login(args.email, revoke=args.revoke)
            case "t212-link":
                return await t212_link(args.email, args.key_file)
            case "renormalize":
                return await renormalize(args.account)
            case "garmin-link":
                return await garmin_link(args.email, args.key_file, args.key_expires)
            case "garmin-sync":
                return await garmin_sync(args.email)
            case "garmin-backfill":
                return await garmin_sync(args.email, since=args.since, kinds=args.kind)
            case "garmin-renormalize":
                return await garmin_renormalize(args.email)
            case "recategorize":
                return await recategorize(args.household)
            case "detect-recurring":
                return await detect_recurring_series(args.household)
            case "fx-backfill":
                return await fx_backfill(args.since)
            case "prices-backfill":
                return await prices_backfill(args.since)
            case "push-keys":
                return push_keys()
            case "push-test":
                return await push_test(args.email)
            case "prices-symbol":
                return await prices_symbol(args.ticker, None if args.auto else args.symbol)
            case _:
                raise AssertionError(args.command)
    finally:
        # The engine is cached; release its connections before this event loop closes.
        await get_engine().dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hubnisio.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    bootstrap_parser = commands.add_parser(
        "bootstrap", help="create the first user and their household"
    )
    bootstrap_parser.add_argument("--email", required=True)
    bootstrap_parser.add_argument("--name", required=True, help="display name")
    bootstrap_parser.add_argument("--household", default="Home", help="household name")

    enrol_parser = commands.add_parser(
        "enrol-link", help="print a one-time link that adds a passkey for a member"
    )
    enrol_parser.add_argument("--email", required=True)
    enrol_parser.add_argument(
        "--reset",
        action="store_true",
        help="first remove the member's passkeys and sign their devices out (a lost device)",
    )

    commands.add_parser(
        "app-login", help="create the database logins of the hub and its backup (run as the owner)"
    )
    commands.add_parser("check-secrets", help="decrypt every stored provider secret")

    ai_login_parser = commands.add_parser(
        "ai-login", help="create a member's Postgres login for AI access, or revoke it"
    )
    ai_login_parser.add_argument("--email", required=True)
    ai_login_parser.add_argument(
        "--revoke", action="store_true", help="drop the login and its connection string"
    )

    t212_parser = commands.add_parser(
        "t212-link",
        help="link a member's Trading 212 account from an API key file, and sync it",
    )
    t212_parser.add_argument("--email", required=True)
    t212_parser.add_argument(
        "--key-file",
        required=True,
        help="the key file's name in the Trading 212 keys folder (secrets/trading212)",
    )

    garmin_link_parser = commands.add_parser(
        "garmin-link",
        help="link a member's Garmin account from a personal API key file, and sync it",
    )
    garmin_link_parser.add_argument("--email", required=True)
    garmin_link_parser.add_argument(
        "--key-file", required=True, help="the key file's name in the Garmin keys folder"
    )
    garmin_link_parser.add_argument(
        "--key-expires",
        required=True,
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="the day the key lapses, as Garmin showed it when making the key",
    )

    garmin_sync_parser = commands.add_parser(
        "garmin-sync", help="sync Garmin now, from where the last sync stopped"
    )
    garmin_sync_parser.add_argument("--email", help="one member (default: every linked member)")

    garmin_backfill_parser = commands.add_parser(
        "garmin-backfill",
        help="read Garmin's data again from a day, whatever was synced (activities: their "
        "summaries, then the detail and file of each activity not stored yet)",
    )
    garmin_backfill_parser.add_argument("--email", help="one member (default: every linked member)")
    garmin_backfill_parser.add_argument(
        "--since",
        type=date.fromisoformat,
        default=health_sync.BACKFILL_START,
        metavar="YYYY-MM-DD",
        help=f"the first day to read (default: {health_sync.BACKFILL_START})",
    )
    garmin_backfill_parser.add_argument(
        "--kind",
        action="append",
        choices=[*health_sync.SYNCED_KINDS, "fitness_age", "weight_goal"],
        help="only this kind (repeatable; default: every kind)",
    )

    garmin_renormalize_parser = commands.add_parser(
        "garmin-renormalize",
        help="rebuild health rows from the stored Garmin replies, and parse the stored "
        "activity files again (streams, laps, lengths, derived results)",
    )
    garmin_renormalize_parser.add_argument(
        "--email", help="one member (default: every linked member)"
    )

    renormalize_parser = commands.add_parser(
        "renormalize", help="rebuild bank facts (and fills and holdings) from stored payloads"
    )
    renormalize_parser.add_argument(
        "--account", type=uuid.UUID, help="one account ID (default: every account)"
    )

    recategorize_parser = commands.add_parser(
        "recategorize", help="pair transfers and run counterparties and rules on everything"
    )
    recategorize_parser.add_argument(
        "--household", type=uuid.UUID, help="one household ID (default: every household)"
    )

    recurring_parser = commands.add_parser(
        "detect-recurring", help="find recurring payments again and count them"
    )
    recurring_parser.add_argument(
        "--household", type=uuid.UUID, help="one household ID (default: every household)"
    )

    fx_backfill_parser = commands.add_parser(
        "fx-backfill", help="fetch the exchange rates into EUR that are missing"
    )
    fx_backfill_parser.add_argument(
        "--since",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="check from this day (default: the earliest transaction)",
    )

    prices_backfill_parser = commands.add_parser(
        "prices-backfill", help="fetch the instruments' daily closes that are missing"
    )
    prices_backfill_parser.add_argument(
        "--since",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="check from this day (default: each instrument's first day held)",
    )

    prices_symbol_parser = commands.add_parser(
        "prices-symbol",
        help="set an instrument's symbol at the price source (Yahoo) when it isn't found",
    )
    prices_symbol_parser.add_argument(
        "--ticker", required=True, help="Trading 212's ticker, e.g. VUSAl_EQ"
    )
    symbol_choice = prices_symbol_parser.add_mutually_exclusive_group(required=True)
    symbol_choice.add_argument("--symbol", help="Yahoo's symbol, e.g. VUSA.L")
    symbol_choice.add_argument(
        "--auto", action="store_true", help="forget the symbol, so it's found again"
    )

    commands.add_parser("push-keys", help="make the hub's key for push notifications, once")
    push_test_parser = commands.add_parser(
        "push-test", help="send a test notification to a member's devices"
    )
    push_test_parser.add_argument("--email", required=True)

    args = parser.parse_args(argv)
    # psycopg's async mode can't run on the Proactor event loop that Windows uses by default.
    return asyncio.run(_run(args), loop_factory=asyncio.SelectorEventLoop)


if __name__ == "__main__":
    sys.exit(main())

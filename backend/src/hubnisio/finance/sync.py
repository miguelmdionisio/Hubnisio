"""Bringing a connection's accounts up to date (ADR-0003, ADR-0007, ADR-0008).

For each account the connection reaches: fetch balances and transactions through the
connection's provider, store every raw response, then apply them. The first sync asks for the
longest history the provider offers (a bank's full history is often only available for about an
hour after linking); later syncs re-fetch from two weeks before the latest booked transaction,
so late-booked items are picked up. A broker's trades go back the same way from the latest
fill, or to the start when there's none yet.

Each account's sync is recorded in `finance.sync_runs`. Raw payloads are committed before
they're applied, so a parser bug never loses data (see ingest/apply.py's APPLY_FAILED).
"""

import enum
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.db import get_sessionmaker
from hubnisio.finance.categorize.run import after_sync
from hubnisio.finance.ingest.apply import APPLY_FAILED, NORMALIZERS, apply_payloads
from hubnisio.finance.joint import syncs_elsewhere
from hubnisio.finance.keys import open_client
from hubnisio.finance.models import (
    AccountOwner,
    Connection,
    ConnectionStatus,
    Fill,
    ProviderAccount,
    ProviderName,
    ProviderPayload,
    SyncRun,
    SyncStatus,
    Transaction,
    TransactionStatus,
)
from hubnisio.finance.prices.store import account_instruments, store_broker_prices
from hubnisio.finance.providers.base import Fetched, Provider
from hubnisio.finance.providers.enable_banking.errors import (
    EnableBankingError,
    PaginationError,
    RateLimited,
    SessionEnded,
    WrongPeriod,
)
from hubnisio.finance.providers.trading212 import errors as t212

logger = logging.getLogger(__name__)

OVERLAP = timedelta(days=14)
# How long another owner's connection may go without a success before this one takes over a
# joint account: a full day of scheduled syncs missed.
TAKE_OVER_AFTER = timedelta(hours=36)


class SyncTrigger(enum.StrEnum):
    INITIAL = "initial"  # right after linking: fetch the longest history
    SCHEDULED = "scheduled"
    USER = "user"  # "Sync now"


class AccountResult(enum.Enum):
    SUCCEEDED = enum.auto()
    FAILED = enum.auto()
    RATE_LIMITED = enum.auto()
    SESSION_ENDED = enum.auto()


@dataclass
class SyncOutcome:
    provider: ProviderName | None = None
    succeeded: int = 0
    failed: int = 0
    rate_limited: bool = False
    session_ended: bool = False


async def active_connection_ids() -> list[uuid.UUID]:
    async with get_sessionmaker()() as session:
        return list(
            await session.scalars(
                select(Connection.id).where(Connection.status == ConnectionStatus.ACTIVE)
            )
        )


async def stale_connection_ids(older_than: timedelta) -> list[uuid.UUID]:
    """Active connections with no sync attempt (successful or not) in `older_than`: the ones a
    missed schedule left behind, e.g. while the machine was off. Counting attempts, not
    successes, keeps a failing connection from being retried more often than that."""
    last = (
        select(SyncRun.connection_id, func.max(SyncRun.started_at).label("last"))
        .group_by(SyncRun.connection_id)
        .subquery()
    )
    cutoff = datetime.now(UTC) - older_than
    async with get_sessionmaker()() as session:
        return list(
            await session.scalars(
                select(Connection.id)
                .outerjoin(last, last.c.connection_id == Connection.id)
                .where(Connection.status == ConnectionStatus.ACTIVE)
                .where((last.c.last.is_(None)) | (last.c.last < cutoff))
            )
        )


# What a bank allows without its user there: 4 fetches of an account a day.
UNATTENDED_A_DAY = 4
# How old the last sync must be before opening the app or pulling to refresh runs another: with
# the user's details sent there's no limit, without them the few there are get spread out.
REFRESH_AFTER_ATTENDED = timedelta(minutes=5)
REFRESH_AFTER_UNATTENDED = timedelta(hours=1)


async def refreshable_connection_ids(
    session: AsyncSession, user_id: uuid.UUID, *, attended: bool
) -> list[uuid.UUID]:
    """The user's bank links worth syncing now that they're looking. Unless the bank can be
    told they're there (`attended`), only those with fetches left: the schedule takes 3 of the
    day's 4. Every attempt of the last 24 hours counts, the attended ones too, so this errs
    on the bank's side."""
    now = datetime.now(UTC)
    runs = (
        select(
            SyncRun.connection_id,
            func.count().label("today"),
            func.max(SyncRun.started_at).label("last"),
        )
        .where(SyncRun.started_at > now - timedelta(days=1))
        .group_by(SyncRun.connection_id, SyncRun.account_id)
        .subquery()
    )
    per_connection = (
        select(
            runs.c.connection_id,
            func.max(runs.c.today).label("today"),
            func.max(runs.c.last).label("last"),
        )
        .group_by(runs.c.connection_id)
        .subquery()
    )
    wait = REFRESH_AFTER_ATTENDED if attended else REFRESH_AFTER_UNATTENDED
    query = (
        select(Connection.id)
        .outerjoin(per_connection, per_connection.c.connection_id == Connection.id)
        .where(
            Connection.user_id == user_id,
            Connection.provider == ProviderName.ENABLE_BANKING,
            Connection.status == ConnectionStatus.ACTIVE,
            per_connection.c.last.is_(None) | (per_connection.c.last < now - wait),
        )
    )
    if not attended:
        query = query.where(func.coalesce(per_connection.c.today, 0) < UNATTENDED_A_DAY)
    return list(await session.scalars(query))


async def sync_connection(
    connection_id: uuid.UUID,
    *,
    trigger: SyncTrigger,
    psu_headers: Mapping[str, str] | None = None,
    client_factory: Callable[[Connection], Provider] | None = None,
) -> SyncOutcome:
    sessionmaker = get_sessionmaker()
    started_at = datetime.now(UTC)
    async with sessionmaker() as session, session.begin():
        connection = await session.get(Connection, connection_id)
        if connection is None or connection.status is not ConnectionStatus.ACTIVE:
            return SyncOutcome()
        provider = connection.provider
        if connection.valid_until is not None and connection.valid_until <= datetime.now(UTC):
            connection.status = ConnectionStatus.EXPIRED
            return SyncOutcome(provider, session_ended=True)
        user_id = connection.user_id
        if user_id is None:  # its person was removed, which revoked it too
            return SyncOutcome()
        links = (
            await session.execute(
                select(
                    ProviderAccount.provider_account_uid,
                    ProviderAccount.account_id,
                    ProviderAccount.account_id.in_(
                        syncs_elsewhere(connection_id, user_id, started_at - TAKE_OVER_AFTER)
                    ).label("elsewhere"),
                )
                .join(AccountOwner, AccountOwner.account_id == ProviderAccount.account_id)
                # An account this user hid is retired: the bank isn't asked for it any more.
                .where(
                    ProviderAccount.connection_id == connection_id,
                    AccountOwner.user_id == user_id,
                    AccountOwner.hidden_at.is_(None),
                )
                .order_by(ProviderAccount.account_id)
            )
        ).all()
        opened = (
            client_factory(connection)
            if client_factory is not None
            else await open_client(session, connection)
        )

    outcome = SyncOutcome(provider)
    async with opened as client:
        for uid, account_id, elsewhere in links:
            if elsewhere:
                continue
            result = await _sync_account(
                client,
                connection_id=connection_id,
                provider=provider,
                account_id=account_id,
                account_uid=uid,
                trigger=trigger,
                psu_headers=psu_headers,
            )
            match result:
                case AccountResult.SUCCEEDED:
                    outcome.succeeded += 1
                case AccountResult.FAILED:
                    outcome.failed += 1
                case AccountResult.RATE_LIMITED:
                    outcome.failed += 1
                    outcome.rate_limited = True
                case AccountResult.SESSION_ENDED:
                    outcome.failed += 1
                    outcome.session_ended = True
                    await _expire_connection(connection_id)
                    break

    # Up to date too when every account is a joint one that another connection keeps so.
    if outcome.succeeded or (links and all(link.elsewhere for link in links)):
        async with sessionmaker() as session, session.begin():
            connection = await session.get(Connection, connection_id)
            if connection is not None:
                connection.last_synced_at = datetime.now(UTC)
    if outcome.succeeded:
        await _refresh_user_layers(
            [link.account_id for link in links if not link.elsewhere],
            started_at,
            initial=trigger is SyncTrigger.INITIAL,
        )
    logger.info(
        "Synced connection %s: %d accounts succeeded, %d failed.",
        connection_id,
        outcome.succeeded,
        outcome.failed,
    )
    return outcome


async def _sync_account(
    client: Provider,
    *,
    connection_id: uuid.UUID,
    provider: ProviderName,
    account_id: uuid.UUID,
    account_uid: str,
    trigger: SyncTrigger,
    psu_headers: Mapping[str, str] | None,
) -> AccountResult:
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session, session.begin():
        since = trades_since = None
        if trigger is not SyncTrigger.INITIAL:
            since = await _since(session, account_id)
            if NORMALIZERS[provider].fills:  # only a broker has trades
                trades_since = await _trades_since(session, account_id)
        run = SyncRun(
            connection_id=connection_id,
            account_id=account_id,
            trigger=trigger,
            strategy="longest" if since is None else "default",
            date_from=since,
            status=SyncStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        session.add(run)
    run_id = run.id  # committed, so the run shows as running while we fetch

    fetched: list[tuple[Fetched[Any], datetime]] = []
    error: Exception | None = None
    strategy = run.strategy
    try:
        try:
            async for item in client.fetch(
                account_uid, since, psu_headers, trades_since=trades_since
            ):
                fetched.append((item, datetime.now(UTC)))
        except WrongPeriod:
            if since is None:
                raise
            # The bank no longer has transactions that far back: take what it has.
            strategy = "longest"
            async for item in client.fetch(account_uid, None, psu_headers):
                fetched.append((item, datetime.now(UTC)))
    except (
        EnableBankingError,
        PaginationError,
        t212.Trading212Error,
        httpx.HTTPError,
        ValidationError,
    ) as exc:
        error = exc
    except Exception as exc:
        logger.exception("Unexpected error syncing account %s.", account_id)
        error = exc

    async with sessionmaker() as session, session.begin():
        payloads = [
            ProviderPayload(
                connection_id=connection_id,
                account_id=account_id,
                sync_run_id=run_id,
                kind=item.kind,
                request=item.request,
                response=item.raw,
                fetched_at=fetched_at,
            )
            for item, fetched_at in fetched
        ]
        session.add_all(payloads)
        run = await session.get_one(SyncRun, run_id)
        run.strategy = strategy
        if error is not None:
            run.status = SyncStatus.FAILED
            run.error_code = _error_code(error)
            run.finished_at = datetime.now(UTC)

    if error is not None:
        logger.warning("Sync of account %s failed: %s.", account_id, _error_code(error))
        if isinstance(error, SessionEnded | t212.KeyRejected):
            return AccountResult.SESSION_ENDED
        if isinstance(error, RateLimited | t212.RateLimited):
            return AccountResult.RATE_LIMITED
        return AccountResult.FAILED

    try:
        async with sessionmaker() as session, session.begin():
            stored = await apply_payloads(
                session,
                provider=provider,
                account_id=account_id,
                sync_run_id=run_id,
                payloads=payloads,
            )
            run = await session.get_one(SyncRun, run_id)
            run.status = SyncStatus.SUCCEEDED
            run.transactions_seen = stored.seen
            run.transactions_added = stored.added
            run.finished_at = datetime.now(UTC)
    except Exception:
        logger.exception("Applying payloads for account %s failed.", account_id)
        async with sessionmaker() as session, session.begin():
            run = await session.get_one(SyncRun, run_id)
            run.status = SyncStatus.FAILED
            run.error_code = APPLY_FAILED
            run.finished_at = datetime.now(UTC)
        return AccountResult.FAILED
    if NORMALIZERS[provider].fills:  # only a broker has trades and positions
        await _store_prices(account_id)
    return AccountResult.SUCCEEDED


async def _store_prices(account_id: uuid.UUID) -> None:
    """The prices in a broker's trades and positions (ADR-0008). A failure here is logged, not
    raised: the trades are stored, and the daily price task rebuilds these prices too."""
    try:
        async with get_sessionmaker()() as session, session.begin():
            written = await store_broker_prices(
                session, await account_instruments(session, account_id)
            )
        logger.info("Stored %d prices from trades and positions.", written)
    except Exception:
        logger.exception("Storing the prices from account %s's trades failed.", account_id)


async def _refresh_user_layers(
    account_ids: Sequence[uuid.UUID], started_at: datetime, *, initial: bool
) -> None:
    """Pair transfers and categorize what this sync touched, for each owner of the accounts:
    a joint account has two, each with their own rules. A failure here is logged, not raised:
    the bank data is stored, and the next sync or "Run rules now" retries."""
    async with get_sessionmaker()() as session:
        owners = list(
            await session.scalars(
                select(AccountOwner.user_id)
                .where(AccountOwner.account_id.in_(account_ids))
                .distinct()
                .order_by(AccountOwner.user_id)
            )
        )
    for user_id in owners:
        try:
            async with get_sessionmaker()() as session, session.begin():
                result = await after_sync(session, user_id, started_at, initial=initial)
            logger.info(
                "Categorized %d transactions (%d with a category), %d new counterparties.",
                result.processed,
                result.categorized,
                result.counterparties_created,
            )
        except Exception:
            logger.exception("Categorizing after the sync failed.")


async def _since(session: AsyncSession, account_id: uuid.UUID) -> date | None:
    """Two weeks before the latest booked transaction; None (the longest history) if none."""
    latest = await session.scalar(
        select(func.max(Transaction.occurred_on)).where(
            Transaction.account_id == account_id,
            Transaction.status == TransactionStatus.BOOKED,
        )
    )
    return latest - OVERLAP if latest is not None else None


async def _trades_since(session: AsyncSession, account_id: uuid.UUID) -> date | None:
    """Two weeks before the latest fill's day; None (every trade) if none."""
    latest = await session.scalar(
        select(func.max(Fill.filled_at)).where(Fill.account_id == account_id)
    )
    return latest.astimezone(UTC).date() - OVERLAP if latest is not None else None


async def _expire_connection(connection_id: uuid.UUID) -> None:
    """The bank ended the session (expired, closed or revoked), or Trading 212 rejected the
    key: the user has to link again."""
    async with get_sessionmaker()() as session, session.begin():
        connection = await session.get(Connection, connection_id)
        if connection is not None:
            connection.status = ConnectionStatus.EXPIRED


def _error_code(error: Exception) -> str:
    match error:
        case t212.Trading212Error(code=code):
            return code
        case EnableBankingError(code=str(code)):
            return code
        case EnableBankingError(status=status):
            return f"HTTP_{status}"
        case PaginationError():
            return "PAGINATION"
        case httpx.HTTPError():
            return "NETWORK"
        case ValidationError():
            return "UNEXPECTED_RESPONSE"
        case _:
            return "UNEXPECTED"

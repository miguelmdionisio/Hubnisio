"""When the user layer is refreshed: after each sync, and on demand. Recurring series are
detected last, as they group transactions by the merchants categorizing sets."""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.finance.categorize.engine import CategorizeResult, categorize
from hubnisio.finance.categorize.transfers import detect_transfers
from hubnisio.finance.models import Transaction
from hubnisio.finance.recurring.run import detect_recurring
from hubnisio.finance.scoping import owned_account_ids
from hubnisio.finance.splits_auto import reattach, split_by_rules

# A sync re-fetches two weeks; look further back so a transfer whose other leg synced on an
# earlier day (or from another bank) still pairs.
TRANSFER_LOOKBACK = timedelta(days=60)


async def after_sync(
    session: AsyncSession, user_id: uuid.UUID, since: datetime, *, initial: bool = False
) -> CategorizeResult:
    """Pair recent transfers, categorize what the sync touched (and anything just paired), then
    detect recurring series. The caller commits.

    After a newly linked account's first sync (`initial`), transfers are paired across all
    history: its past may meet older moves on other accounts, such as deposits to a broker."""
    touched = set(
        await session.scalars(
            select(Transaction.id).where(
                Transaction.account_id.in_(owned_account_ids(user_id)),
                Transaction.last_seen_at >= since,
            )
        )
    )
    lookback = None if initial else (datetime.now(UTC) - TRANSFER_LOOKBACK).date()
    linked = await detect_transfers(session, user_id, since=lookback)
    result = await categorize(session, user_id, touched | linked)
    if initial:
        await reattach(session, user_id, touched)
    await split_by_rules(session, user_id, result.splits)
    await detect_recurring(session, user_id, date.today())
    return result


async def run_all(session: AsyncSession, user_id: uuid.UUID) -> CategorizeResult:
    """Everything, from scratch: pair transfers across all history, categorize every
    transaction, then detect recurring series. For "Run rules now" and `cli recategorize`.
    The caller commits."""
    await detect_transfers(session, user_id)
    result = await categorize(session, user_id)
    await split_by_rules(session, user_id, result.splits)
    await detect_recurring(session, user_id, date.today())
    return result

"""Joint accounts (ADR-0011): one bank account that two people on the hub both link.

Each first gets a copy of their own, so nobody sees anything of the other's, and the newcomer's
full history (which a bank gives only right after linking) is safe whatever the answer is. Then
both have to agree:

1. Linking an account somebody already has makes a request (`request_shares`). The newcomer sees
   only that it's waiting. A matching IBAN proves nothing, so the first owner decides.
2. The first owner, told who asks, agrees or declines (`agree`, `decline`).
3. Once they agreed, the newcomer is told who they are, and joins or declines (`join`).

Joining moves the copy into the first owner's account: transactions both had exist once, the
newcomer's others move over, and what the newcomer decided about them stays theirs. Declined
at either step, the two copies stay apart. A joint account has two owners at most.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, Uuid, and_, delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from hubnisio.core.models import User
from hubnisio.finance.categorize.run import run_all
from hubnisio.finance.ingest.identity import Known, pair_up
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    BalanceSnapshot,
    CategoryAssignment,
    Connection,
    ConnectionStatus,
    JointRequest,
    JointStatus,
    JointStep,
    ProviderAccount,
    ProviderPayload,
    RecurringSeries,
    Rule,
    Settlement,
    SettlementDismissal,
    Split,
    SyncRun,
    SyncStatus,
    Transaction,
    TransactionAnnotation,
    TransactionStatus,
    Transfer,
    TransferDismissal,
)

# Held while requests are made: two people linking the same account at once would each miss
# the other's, and nobody would be asked.
_MATCHING_LOCK = 0x4A4F494E  # "JOIN"
# A run still "running" after this long crashed.
STALE_RUN = timedelta(minutes=30)


class RequestGone(Exception):
    """No such request for this person, or not at this step."""


class StillSyncing(Exception):
    """The copy's history is still arriving."""


@dataclass(frozen=True)
class Request:
    id: uuid.UUID
    step: JointStep
    account: Account  # the reader's own
    person: str | None  # who the other is; None while the newcomer waits


async def request_shares(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Ask about each of the user's own accounts that somebody else has too, once. Call after
    storing the accounts of a link; the caller commits."""
    await session.flush()
    await session.execute(select(func.pg_advisory_xact_lock(_MATCHING_LOCK)))
    mine = await session.scalars(
        select(Account)
        .where(
            Account.id.in_(_owned_alone(user_id)),
            Account.is_investment.is_(False),
            Account.id.not_in(select(JointRequest.account_id)),
            # Somebody waits for this user's answer about it already.
            Account.id.not_in(select(JointRequest.target_account_id)),
        )
        .order_by(Account.created_at, Account.id)
    )
    for account in mine:
        same: list[Any] = []
        if account.identification_hash:
            same.append(Account.identification_hash == account.identification_hash)
        if account.iban:
            same.append(Account.iban == account.iban)
        if not same:
            continue
        target = await session.scalar(
            select(Account.id)
            .where(
                or_(*same),
                Account.currency == account.currency,
                Account.is_investment.is_(False),
                Account.id != account.id,
                Account.id.in_(_owned_alone()),
                Account.id.not_in(
                    select(AccountOwner.account_id).where(AccountOwner.user_id == user_id)
                ),
                # Not itself about to move into another account.
                Account.id.not_in(
                    select(JointRequest.account_id).where(
                        JointRequest.status != JointStatus.DECLINED
                    )
                ),
            )
            .order_by(Account.created_at, Account.id)
            .limit(1)
        )
        if target is not None:
            session.add(JointRequest(account_id=account.id, target_account_id=target))


def _owned_alone(user_id: uuid.UUID | None = None) -> Select[uuid.UUID]:
    """The accounts with one owner: this user, if given."""
    query = select(AccountOwner.account_id).group_by(AccountOwner.account_id)
    alone = func.count() == 1
    if user_id is None:
        return query.having(alone)
    return query.having(alone, func.bool_and(AccountOwner.user_id == user_id))


async def open_requests(session: AsyncSession, user_id: uuid.UUID) -> list[Request]:
    """What the user is asked, or waits for."""
    copy, target = aliased(Account), aliased(Account)
    newcomer, first = aliased(AccountOwner), aliased(AccountOwner)
    newcomer_user, first_user = aliased(User), aliased(User)
    rows = await session.execute(
        select(JointRequest, copy, target, newcomer_user, first_user)
        .join(copy, copy.id == JointRequest.account_id)
        .join(target, target.id == JointRequest.target_account_id)
        .join(newcomer, newcomer.account_id == copy.id)
        .join(first, first.account_id == target.id)
        .join(newcomer_user, newcomer_user.id == newcomer.user_id)
        .join(first_user, first_user.id == first.user_id)
        .where(
            or_(newcomer.user_id == user_id, first.user_id == user_id),
            target.id.in_(_owned_alone()),  # nobody else joined it meanwhile
        )
        .order_by(JointRequest.created_at, JointRequest.id)
    )
    requests: list[Request] = []
    for request, copy_, target_, newcomer_, first_ in rows:
        if request.status is JointStatus.ASKED:
            if first_.id == user_id:
                step, account, person = JointStep.CONFIRM, target_, newcomer_.display_name
            else:
                step, account, person = JointStep.WAITING, copy_, None
        elif request.status is JointStatus.AGREED and newcomer_.id == user_id:
            step, account, person = JointStep.JOIN, copy_, first_.display_name
        else:
            continue
        requests.append(Request(request.id, step, account, person))
    return requests


async def agree(session: AsyncSession, user_id: uuid.UUID, request_id: uuid.UUID) -> None:
    """The first owner agrees to share their account. The caller commits."""
    request = await _request(session, request_id)
    if request.status is JointStatus.AGREED or not await _owns_alone(
        session, request.target_account_id, user_id
    ):
        raise RequestGone
    request.status = JointStatus.AGREED
    request.answered_at = datetime.now(UTC)


async def decline(session: AsyncSession, user_id: uuid.UUID, request_id: uuid.UUID) -> None:
    """Either says no: the two copies stay apart. The first owner can still change their mind
    with `agree`. The caller commits."""
    request = await _request(session, request_id)
    if not await _owns_alone(session, request.target_account_id, user_id) and not (
        request.status is JointStatus.AGREED
        and await _owns_alone(session, request.account_id, user_id)
    ):
        raise RequestGone
    request.status = JointStatus.DECLINED
    request.answered_at = datetime.now(UTC)


async def join(
    session: AsyncSession,
    user_id: uuid.UUID,
    request_id: uuid.UUID,
    *,
    is_pot: bool,
    pot_category_id: uuid.UUID | None,
) -> uuid.UUID:
    """The newcomer joins: their copy moves into the first owner's account, whose ID is
    returned. The caller commits."""
    request = await _request(session, request_id)
    copy_id, target_id = request.account_id, request.target_account_id
    if request.status is not JointStatus.AGREED or not await _owns_alone(session, copy_id, user_id):
        raise RequestGone
    # Locked in one order, so nobody leaves, deletes or joins either meanwhile.
    await session.execute(
        select(Account.id)
        .where(Account.id.in_([copy_id, target_id]))
        .order_by(Account.id)
        .with_for_update()
    )
    owners = await session.scalar(
        select(func.count()).select_from(AccountOwner).where(AccountOwner.account_id == target_id)
    )
    if owners != 1:
        raise RequestGone
    running = await session.scalar(
        select(SyncRun.id)
        .where(
            SyncRun.account_id == copy_id,
            SyncRun.status == SyncStatus.RUNNING,
            SyncRun.started_at > datetime.now(UTC) - STALE_RUN,
        )
        .limit(1)
    )
    if running is not None:
        raise StillSyncing

    await _move(session, user_id, copy_id, target_id)
    session.add(
        AccountOwner(
            account_id=target_id,
            user_id=user_id,
            is_pot=is_pot,
            pot_category_id=pot_category_id if is_pot else None,
        )
    )
    await session.execute(delete(Account).where(Account.id == copy_id))  # and the request
    await session.flush()
    session.expire_all()
    # Their rules, on the part of the history they didn't have.
    await run_all(session, user_id)
    return target_id


async def _move(
    session: AsyncSession, user_id: uuid.UUID, copy_id: uuid.UUID, target_id: uuid.UUID
) -> None:
    """Everything of the copy's goes to the target, except transactions the target has."""
    pairs = pair_up(await _booked(session, copy_id), await _booked(session, target_id))
    if pairs:
        ids = ARRAY(Uuid)
        pair = (
            func.unnest(literal(list(pairs), ids), literal(list(pairs.values()), ids))
            .table_valued("old", "new", name="pair")
            .render_derived()
        )
        for model, column in (
            (TransactionAnnotation, "transaction_id"),
            (CategoryAssignment, "transaction_id"),
            (Transfer, "outgoing_id"),
            (Transfer, "incoming_id"),
            (TransferDismissal, "outgoing_id"),
            (TransferDismissal, "incoming_id"),
            (Split, "transaction_id"),
            (Settlement, "transaction_id"),
            (SettlementDismissal, "transaction_id"),
        ):
            await session.execute(
                update(model)
                .where(model.user_id == user_id, getattr(model, column) == pair.c.old)
                .values({column: pair.c.new})
                .execution_options(synchronize_session=False)
            )
    # Those the target has go with the copy, and so do pending ones: the next sync brings them.
    await session.execute(
        update(Transaction)
        .where(
            Transaction.account_id == copy_id,
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.id.not_in(list(pairs)),
        )
        .values(account_id=target_id)
        .execution_options(synchronize_session=False)
    )
    # The raw replies too, so a renormalize still finds what they brought.
    for model in (SyncRun, ProviderPayload, BalanceSnapshot, ProviderAccount, RecurringSeries):
        await session.execute(
            update(model)
            .where(model.account_id == copy_id)
            .values(account_id=target_id)
            .execution_options(synchronize_session=False)
        )
    for rule in await session.scalars(select(Rule).where(Rule.user_id == user_id)):
        conditions = [_about(condition, copy_id, target_id) for condition in rule.conditions]
        if conditions != rule.conditions:
            rule.conditions = conditions


def _about(condition: Mapping[str, Any], old: uuid.UUID, new: uuid.UUID) -> dict[str, Any]:
    if condition.get("field") == "account" and str(condition.get("value")) == str(old):
        return {**condition, "value": str(new)}
    return dict(condition)


async def _booked(session: AsyncSession, account_id: uuid.UUID) -> list[Known]:
    rows = await session.execute(
        select(
            Transaction.id,
            Transaction.entry_reference,
            Transaction.fingerprint,
            Transaction.occurred_on,
            Transaction.amount,
            Transaction.currency,
        )
        .where(Transaction.account_id == account_id, Transaction.status == TransactionStatus.BOOKED)
        .order_by(Transaction.occurred_on, Transaction.occurrence_index, Transaction.id)
    )
    return [Known(*row) for row in rows]


async def _request(session: AsyncSession, request_id: uuid.UUID) -> JointRequest:
    request = await session.scalar(
        select(JointRequest).where(JointRequest.id == request_id).with_for_update()
    )
    if request is None:
        raise RequestGone
    return request


async def _owns_alone(session: AsyncSession, account_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return (
        await session.scalar(_owned_alone(user_id).where(AccountOwner.account_id == account_id))
    ) is not None


@dataclass(frozen=True)
class PutIn:
    user_id: uuid.UUID | None  # None: money in that no owner's transfer explains
    amount: Decimal


async def put_in(
    session: AsyncSession, account_id: uuid.UUID, start: date, end: date
) -> list[PutIn]:
    """What each owner moved into the account from their other accounts, from `start` up to `end`
    (exclusive), less what they moved back; then any other money in. In the account's currency.

    It uses each owner's own transfer pairs, so it says how much, never from where. A payment
    both owners took for theirs counts once, for whoever paired it first."""
    ours, other = aliased(Transaction), aliased(Transaction)
    paired = (
        select(ours.id, ours.amount, Transfer.user_id)
        .select_from(Transfer)
        .join(ours, or_(ours.id == Transfer.outgoing_id, ours.id == Transfer.incoming_id))
        .join(
            other,
            and_(
                or_(other.id == Transfer.outgoing_id, other.id == Transfer.incoming_id),
                other.id != ours.id,
            ),
        )
        .join(
            AccountOwner,
            and_(AccountOwner.account_id == account_id, AccountOwner.user_id == Transfer.user_id),
        )
        .where(
            ours.account_id == account_id,
            other.account_id != account_id,
            ours.status == TransactionStatus.BOOKED,
            ours.occurred_on >= start,
            ours.occurred_on < end,
        )
        .order_by(ours.id, Transfer.id)
        .ext(distinct_on(ours.id))
        .subquery()
    )
    by_owner = await session.execute(
        select(paired.c.user_id, func.sum(paired.c.amount)).group_by(paired.c.user_id)
    )
    found = {user_id: amount for user_id, amount in by_owner}
    owners = await session.scalars(
        select(AccountOwner.user_id).where(AccountOwner.account_id == account_id)
    )
    rest = await session.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.account_id == account_id,
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.occurred_on >= start,
            Transaction.occurred_on < end,
            Transaction.amount > 0,
            Transaction.id.not_in(select(paired.c.id)),
        )
    )
    return [
        *(PutIn(user_id, found.get(user_id, Decimal())) for user_id in owners),
        PutIn(None, rest or Decimal()),
    ]


def syncs_elsewhere(connection_id: uuid.UUID, user_id: uuid.UUID, since: datetime) -> Any:
    """The accounts another owner's connection keeps up to date: it's active, it synced the
    account since `since`, and later than this connection did. A joint account is fetched
    through one connection at a time; when that one stops, another takes over."""

    def last_success(of: Any) -> Any:
        return (
            select(func.max(SyncRun.started_at))
            .where(
                SyncRun.connection_id == of,
                SyncRun.account_id == ProviderAccount.account_id,
                SyncRun.status == SyncStatus.SUCCEEDED,
            )
            .correlate_except(SyncRun)
            .scalar_subquery()
        )

    theirs = last_success(Connection.id)
    own = last_success(connection_id)
    return (
        select(ProviderAccount.account_id)
        .join(Connection, Connection.id == ProviderAccount.connection_id)
        .join(
            AccountOwner,
            and_(
                AccountOwner.account_id == ProviderAccount.account_id,
                AccountOwner.user_id == Connection.user_id,
            ),
        )
        .where(
            Connection.user_id != user_id,
            Connection.status == ConnectionStatus.ACTIVE,
            or_(Connection.valid_until.is_(None), Connection.valid_until > func.now()),
            AccountOwner.hidden_at.is_(None),
            theirs > since,
            or_(own.is_(None), theirs > own),
        )
    )

"""Finding transfers between a user's own accounts (ADR-0007).

An outgoing and an incoming transaction can pair up when they're on two different accounts of
theirs, in the same currency, for the same amount, at most `WINDOW` apart, neither is already in
a pair or split with other people, and the banks' own types allow it (`can_pair`).

Payments that could pair with each other form a group. With as many going out as coming in, and
a partner for each, all of them are transfers, so they're linked, the closest days together.
With more on one side, at least one isn't: nothing is linked and the user decides. Pairs the user
unlinked are never linked again.
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import permutations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.finance.models import (
    Account,
    Settlement,
    Source,
    Split,
    Transaction,
    TransactionAnnotation,
    TransactionKind,
    TransactionStatus,
    Transfer,
    TransferDismissal,
)
from hubnisio.finance.scoping import owned_account_ids

WINDOW = timedelta(days=3)
# A group with more on each side than this is left to the user: every order of it is tried.
MAX_GROUP = 6

# Types that never move money between somebody's own accounts (Revolut's and Trading 212's; BPI
# sends none).
NOT_MOVES = frozenset(
    {
        "ATM",
        "CARD_REFUND",
        "FEE",
        "REV_PAYMENT",
        "T212_DIVIDEND",
        "T212_FEE",
        "T212_INTEREST_ON_FREE_CASH",
        "T212_LENDING_INTEREST",
    }
)
# What a card can pay into: an account topped up, or a broker.
PAID_BY_CARD = frozenset({"TOPUP", "T212_DEPOSIT"})


@dataclass(frozen=True)
class Move:
    id: uuid.UUID
    account_id: uuid.UUID
    institution: str
    currency: str
    amount: Decimal
    on: date
    code: str | None  # the bank's type


def can_pair(out: Move, into: Move) -> bool:
    """Whether the banks' types allow `out` to have arrived as `into`."""
    if out.code in NOT_MOVES or into.code in NOT_MOVES:
        return False
    if out.code == "CARD_PAYMENT":
        return into.code in PAID_BY_CARD
    # Between two Revolut accounts both sides are a TRANSFER; from another bank it's a TOPUP.
    if into.code == "TRANSFER":
        return out.code == "TRANSFER" and out.institution == into.institution
    if into.code == "TOPUP":
        return out.institution != into.institution
    return True


def pairs(
    moves: Sequence[Move],
    dismissed: set[tuple[uuid.UUID, uuid.UUID]],
    since: date | None = None,
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """The (outgoing, incoming) pairs that are certain. A group reaching back before `since` is
    left out: some of it may not be in `moves`, which would make a doubtful match look certain."""
    incoming: dict[tuple[str, Decimal], list[Move]] = defaultdict(list)
    for move in moves:
        if move.amount > 0:
            incoming[(move.currency, move.amount)].append(move)
    by_id = {move.id: move for move in moves}
    partners: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for out in moves:
        if out.amount >= 0:
            continue
        for into in incoming.get((out.currency, -out.amount), []):
            if (
                into.account_id != out.account_id
                and abs(into.on - out.on) <= WINDOW
                and (out.id, into.id) not in dismissed
                and can_pair(out, into)
            ):
                partners[out.id].add(into.id)
                partners[into.id].add(out.id)
    found: list[tuple[uuid.UUID, uuid.UUID]] = []
    seen: set[uuid.UUID] = set()
    for start in list(partners):
        if start in seen:
            continue
        group, waiting = {start}, [start]
        while waiting:
            for other in partners[waiting.pop()] - group:
                group.add(other)
                waiting.append(other)
        seen |= group
        members = [by_id[id_] for id_ in group]
        if since is None or all(move.on >= since for move in members):
            found += _match(members, partners)
    return found


def _match(
    group: Sequence[Move], partners: Mapping[uuid.UUID, set[uuid.UUID]]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    ordered = sorted(group, key=lambda move: (move.on, move.id))
    outs = [move for move in ordered if move.amount < 0]
    ins = [move for move in ordered if move.amount > 0]
    if len(outs) != len(ins) or len(outs) > MAX_GROUP:
        return []
    ways = [
        list(zip(outs, order, strict=True))
        for order in permutations(ins)
        if all(into.id in partners[out.id] for out, into in zip(outs, order, strict=True))
    ]
    if not ways:
        return []
    best = min(ways, key=lambda way: sum(abs((into.on - out.on).days) for out, into in way))
    return [(out.id, into.id) for out, into in best]


async def detect_transfers(
    session: AsyncSession, user_id: uuid.UUID, since: date | None = None
) -> set[uuid.UUID]:
    """Link the certain pairs among booked transactions from `since` on (all if None).
    Returns the IDs of the transactions newly linked. The caller commits."""
    paired = set()
    for pair in await session.execute(
        select(Transfer.outgoing_id, Transfer.incoming_id).where(Transfer.user_id == user_id)
    ):
        paired.update(pair)
    dismissed = {
        (outgoing_id, incoming_id)
        for outgoing_id, incoming_id in await session.execute(
            select(TransferDismissal.outgoing_id, TransferDismissal.incoming_id).where(
                TransferDismissal.user_id == user_id
            )
        )
    }
    # A kind set by hand to income or expense means "this is not a transfer".
    not_transfers = set(
        await session.scalars(
            select(TransactionAnnotation.transaction_id).where(
                TransactionAnnotation.user_id == user_id,
                TransactionAnnotation.kind_source == Source.MANUAL,
                TransactionAnnotation.kind_override != TransactionKind.TRANSFER,
            )
        )
    )
    # Nor is a payment split with somebody, or paying a debt back.
    for model in (Split, Settlement):
        not_transfers.update(
            await session.scalars(
                select(Transaction.id)
                .join(model, model.transaction_id == Transaction.id)
                .where(model.user_id == user_id)
            )
        )

    query = (
        select(
            Transaction.id,
            Transaction.account_id,
            Account.institution_name,
            Transaction.currency,
            Transaction.amount,
            Transaction.occurred_on,
            Transaction.bank_transaction_code["code"].astext,
        )
        .join(Account, Account.id == Transaction.account_id)
        .where(
            Transaction.account_id.in_(owned_account_ids(user_id)),
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.amount != 0,
        )
    )
    if since is not None:
        query = query.where(Transaction.occurred_on >= since - WINDOW)
    moves = [
        move
        for row in (await session.execute(query)).tuples()
        if (move := Move(*row)).id not in paired and move.id not in not_transfers
    ]
    linked: set[uuid.UUID] = set()
    for out_id, in_id in pairs(moves, dismissed, since):
        session.add(
            Transfer(user_id=user_id, outgoing_id=out_id, incoming_id=in_id, source=Source.AUTO)
        )
        linked.update((out_id, in_id))
    await session.flush()
    return linked

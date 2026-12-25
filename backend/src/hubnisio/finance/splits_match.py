"""Which money in looks like somebody paying the user back (ADR-0012). Only suggestions: nothing
settles without the user.

A payment matches a person when it's exactly what they owe, one part of it, or a few parts
together. A sender the user already linked to somebody else rules a person out, and one linked to
them comes before a match on the amount alone. Anything left ambiguous suggests nothing.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.finance.categorize.text import match_key
from hubnisio.finance.kinds import IS_TRANSFER
from hubnisio.finance.models import (
    CategoryAssignment,
    Person,
    PersonName,
    Settlement,
    SettlementDismissal,
    Source,
    Split,
    Transaction,
    TransactionAnnotation,
    TransactionStatus,
    Transfer,
)
from hubnisio.finance.scoping import (
    own_annotation,
    own_assignment,
    own_transfer,
    sole_account_ids,
)
from hubnisio.finance.splits import Entry, balances, history

SUGGEST_WITHIN = timedelta(days=60)
FIND_WITHIN = timedelta(days=365)
TOGETHER = 3  # parts paid at once
PARTS = 12  # the newest ones tried together: more would match nearly any amount


def sender_key(transaction: Transaction) -> str:
    """Who sent it, as remembered for a person. BPI gives no name, so there it's the description,
    without its numbers, which change every time."""
    key = match_key(transaction.counterparty_name) or match_key(transaction.description)
    words = [word for word in key.split() if not any(char.isdigit() for char in word)]
    return " ".join(words)[:200]


@dataclass(frozen=True)
class Part:
    on: date
    amount: Decimal


def open_parts(entries: Sequence[Entry]) -> list[Part]:
    """What's still owed, part by part, oldest first: what was paid back covers the oldest."""
    dated = sorted((e for e in entries if e.amount is not None), key=lambda e: e.on)
    paid = -sum((e.amount for e in dated if e.amount and e.amount < 0), Decimal())
    parts: list[Part] = []
    for entry in dated:
        if entry.amount is None or entry.amount <= 0:
            continue
        covered = min(paid, entry.amount)
        paid -= covered
        if entry.amount > covered:
            parts.append(Part(entry.on, entry.amount - covered))
    return parts


@dataclass(frozen=True)
class Debtor:
    person_id: uuid.UUID
    parts: Sequence[Part]
    names: frozenset[str]


@dataclass(frozen=True)
class Payment:
    id: uuid.UUID
    on: date
    amount: Decimal
    sender: str


@dataclass(frozen=True)
class Suggestion:
    transaction_id: uuid.UUID
    person_id: uuid.UUID


def _fits(payment: Payment, debtor: Debtor) -> bool:
    parts = [part.amount for part in debtor.parts if part.on <= payment.on]
    if payment.amount == sum(parts, Decimal()):
        return bool(parts)
    recent = parts[-PARTS:]
    return any(
        sum(some) == payment.amount
        for size in range(1, TOGETHER + 1)
        for some in combinations(recent, size)
    )


def suggest(
    debtors: Sequence[Debtor],
    payments: Sequence[Payment],
    dismissed: set[tuple[uuid.UUID, uuid.UUID]],
) -> list[Suggestion]:
    known = {name for debtor in debtors for name in debtor.names}
    found: dict[uuid.UUID, list[tuple[Payment, bool]]] = {}
    for payment in payments:
        fits: list[tuple[Debtor, bool]] = []
        for debtor in debtors:
            named = payment.sender in debtor.names
            if payment.sender in known and not named:
                continue
            if (payment.id, debtor.person_id) not in dismissed and _fits(payment, debtor):
                fits.append((debtor, named))
        if len(fits) == 1:
            [(debtor, named)] = fits
            found.setdefault(debtor.person_id, []).append((payment, named))
    suggestions: list[Suggestion] = []
    for debtor in debtors:
        matched = found.get(debtor.person_id, [])
        owed = sum((part.amount for part in debtor.parts), Decimal())
        # Several payments for one debt: only those from a name of theirs, if that settles it.
        if sum((payment.amount for payment, _ in matched), Decimal()) > owed:
            matched = [(payment, named) for payment, named in matched if named]
        if sum((payment.amount for payment, _ in matched), Decimal()) <= owed:
            suggestions += [Suggestion(payment.id, debtor.person_id) for payment, _ in matched]
    return suggestions


def _free(user_id: uuid.UUID, since: date) -> Any:
    """Booked payments that could settle something: on an account the user owns alone, not a
    transfer, not split, and settling nothing yet."""
    return (
        select(Transaction)
        .outerjoin(Transfer, own_transfer(user_id))
        .outerjoin(TransactionAnnotation, own_annotation(user_id))
        .outerjoin(CategoryAssignment, own_assignment(user_id))
        .where(
            Transaction.account_id.in_(sole_account_ids(user_id)),
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.occurred_on >= since,
            not_(IS_TRANSFER),
            *(
                ~exists().where(
                    and_(model.transaction_id == Transaction.id, model.user_id == user_id)
                )
                for model in (Split, Settlement)
            ),
        )
    )


async def _names(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, set[str]]:
    rows = await session.execute(
        select(PersonName.person_id, PersonName.name)
        .join(Person, Person.id == PersonName.person_id)
        .where(Person.user_id == user_id)
    )
    found: dict[uuid.UUID, set[str]] = {}
    for person_id, name in rows:
        found.setdefault(person_id, set()).add(name)
    return found


async def suggestions(session: AsyncSession, user_id: uuid.UUID, today: date) -> list[Suggestion]:
    """Money in that's clearly somebody paying back, newest first."""
    owing = [balance for balance in await balances(session, user_id) if balance.amount > 0]
    if not owing:
        return []
    names = await _names(session, user_id)
    debtors = [
        Debtor(
            balance.person.id,
            open_parts(await history(session, user_id, balance.person.id)),
            frozenset(names.pop(balance.person.id, set())),
        )
        for balance in owing
    ]
    # Somebody who owes nothing is still not somebody else.
    debtors += [Debtor(person_id, [], frozenset(theirs)) for person_id, theirs in names.items()]
    decided: ColumnElement[bool] = CategoryAssignment.source.is_not_distinct_from(Source.MANUAL)
    payments = await session.scalars(
        _free(user_id, today - SUGGEST_WITHIN)
        .where(
            Transaction.amount > 0,
            Transaction.currency == "EUR",
            not_(decided),
            TransactionAnnotation.kind_source.is_distinct_from(Source.MANUAL),
        )
        .order_by(Transaction.occurred_on.desc(), Transaction.id.desc())
    )
    dismissed = await session.execute(
        select(SettlementDismissal.transaction_id, SettlementDismissal.person_id).where(
            SettlementDismissal.user_id == user_id
        )
    )
    return suggest(
        debtors,
        [Payment(t.id, t.occurred_on, t.amount, sender_key(t)) for t in payments],
        {(transaction_id, person_id) for transaction_id, person_id in dismissed},
    )


async def payments_for(
    session: AsyncSession, user_id: uuid.UUID, person_id: uuid.UUID, today: date, limit: int
) -> list[uuid.UUID]:
    """Payments that could settle with this person, the likeliest first: money in if they owe the
    user or it's even, else money out."""
    [balance] = await balances(session, user_id, person_id)
    names = (await _names(session, user_id)).get(person_id, set())
    owed = abs(balance.amount)
    parts = {part.amount for part in open_parts(await history(session, user_id, person_id))}
    direction = Transaction.amount > 0 if balance.amount >= 0 else Transaction.amount < 0
    rows = list(await session.scalars(_free(user_id, today - FIND_WITHIN).where(direction)))
    rows.sort(key=lambda t: (t.occurred_on, t.id), reverse=True)
    rows.sort(
        key=lambda t: (sender_key(t) in names, abs(t.amount) == owed or abs(t.amount) in parts),
        reverse=True,
    )
    return [row.id for row in rows[:limit]]

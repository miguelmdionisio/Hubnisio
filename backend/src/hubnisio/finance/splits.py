"""Splitting payments with other people (ADR-0012): only the user's own part of a payment is
spending, and the rest is owed to them.

A person's balance is what they owe on the user's payments, in euros at each payment's day, less
what they settled. Above zero they owe the user. Everything is the user's own: people are names,
and nobody else on the hub sees them.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import Subquery, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.finance.fx.convert import eur_amount
from hubnisio.finance.models import (
    Person,
    Settlement,
    SettlementMethod,
    Split,
    SplitMethod,
    SplitShare,
)

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Wanted:
    """One other person in a split, as asked for: an amount or a number of parts."""

    person_id: uuid.UUID
    amount: Decimal | None = None
    parts: int = 1


class CannotDivide(ValueError):
    pass


def divide(
    total: Decimal, method: SplitMethod, own_parts: int, others: Sequence[Wanted]
) -> list[Decimal]:
    """What each of the others owes of `total` (positive), in cents. The user has the rest, and
    so the cents that don't divide, unless they have no part in it."""
    if method is SplitMethod.AMOUNTS:
        amounts = [other.amount or Decimal() for other in others]
        if sum(amounts) > total:
            raise CannotDivide("The parts add up to more than the payment.")
    else:
        equal = method is SplitMethod.EQUAL
        own = 1 if equal else own_parts
        parts = [1 if equal else other.parts for other in others]
        whole = own + sum(parts)
        amounts = [(total * n / whole).quantize(CENT, rounding=ROUND_DOWN) for n in parts]
        if own == 0:
            left = total - sum(amounts)
            for index in range(len(amounts)):
                extra = min(left, CENT)
                amounts[index] += extra
                left -= extra
    if any(amount <= 0 for amount in amounts):
        raise CannotDivide("Everyone in a split has a part of it.")
    return amounts


def lent_amounts(user_id: uuid.UUID) -> Subquery:
    """What others owe the user on each split transaction, in its currency (positive)."""
    return (
        select(Split.transaction_id, func.sum(SplitShare.amount).label("amount"))
        .join(SplitShare, SplitShare.split_id == Split.id)
        .where(Split.user_id == user_id, Split.transaction_id.is_not(None))
        .group_by(Split.transaction_id)
        .subquery("lent")
    )


@dataclass
class Share:
    person_id: uuid.UUID
    name: str
    amount: Decimal
    parts: int


@dataclass
class SplitOf:
    """A transaction's split."""

    id: uuid.UUID
    method: SplitMethod
    own_parts: int
    shares: list[Share] = field(default_factory=list[Share])


async def splits_of(
    session: AsyncSession, user_id: uuid.UUID, transaction_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, SplitOf]:
    """The user's splits of these transactions."""
    rows = await session.execute(
        select(Split, SplitShare, Person.name)
        .join(SplitShare, SplitShare.split_id == Split.id)
        .join(Person, Person.id == SplitShare.person_id)
        .where(Split.user_id == user_id, Split.transaction_id.in_(transaction_ids))
        .order_by(Person.name, Person.id)
    )
    found: dict[uuid.UUID, SplitOf] = {}
    for split, share, name in rows:
        if split.transaction_id is None:
            continue
        entry = found.setdefault(
            split.transaction_id, SplitOf(split.id, split.method, split.own_parts)
        )
        entry.shares.append(Share(share.person_id, name, share.amount, share.parts))
    return found


@dataclass
class Balance:
    person: Person
    amount: Decimal = Decimal()  # euros; above zero they owe the user
    entries: int = 0  # splits and settlements
    unconverted: int = 0  # splits left out: no exchange rate for their day


@dataclass(frozen=True)
class Entry:
    """One line of a person's history. `amount` is how it moved what they owe, in euros; None
    without an exchange rate."""

    on: date
    title: str | None
    amount: Decimal | None
    split_id: uuid.UUID | None = None
    transaction_id: uuid.UUID | None = None  # None on a split: its payment is gone
    total: Decimal | None = None  # the whole payment, in its currency
    currency: str | None = None
    settlement_id: uuid.UUID | None = None
    method: SettlementMethod | None = None
    category_id: uuid.UUID | None = None


async def balances(
    session: AsyncSession, user_id: uuid.UUID, person_id: uuid.UUID | None = None
) -> list[Balance]:
    """Everybody the user splits with (or one of them), by name."""
    people = select(Person).where(Person.user_id == user_id).order_by(Person.name, Person.id)
    if person_id is not None:
        people = people.where(Person.id == person_id)
    found = {person.id: Balance(person) for person in await session.scalars(people)}
    euros = func.round(eur_amount(SplitShare.amount, Split.currency, Split.on), 2)
    shares = await session.execute(
        select(
            SplitShare.person_id,
            func.sum(euros),
            func.count(),
            func.count().filter(euros.is_(None)),
        )
        .join(Split, Split.id == SplitShare.split_id)
        .where(Split.user_id == user_id, SplitShare.person_id.in_(found))
        .group_by(SplitShare.person_id)
    )
    for id_, amount, count, unconverted in shares:
        found[id_].amount += amount or Decimal()
        found[id_].entries += count
        found[id_].unconverted = unconverted
    settled = await session.execute(
        select(Settlement.person_id, func.sum(Settlement.amount), func.count())
        .where(Settlement.user_id == user_id, Settlement.person_id.in_(found))
        .group_by(Settlement.person_id)
    )
    for id_, amount, count in settled:
        found[id_].amount -= amount
        found[id_].entries += count
    return list(found.values())


async def history(session: AsyncSession, user_id: uuid.UUID, person_id: uuid.UUID) -> list[Entry]:
    """What a person and the user split and settled, newest first."""
    euros = func.round(eur_amount(SplitShare.amount, Split.currency, Split.on), 2)
    rows = await session.execute(
        select(Split, euros)
        .join(SplitShare, SplitShare.split_id == Split.id)
        .where(Split.user_id == user_id, SplitShare.person_id == person_id)
    )
    entries = [
        (
            split.created_at,
            Entry(
                on=split.on,
                title=split.title,
                amount=amount,
                split_id=split.id,
                transaction_id=split.transaction_id,
                total=split.total,
                currency=split.currency,
            ),
        )
        for split, amount in rows
    ]
    settlements = await session.scalars(
        select(Settlement).where(Settlement.user_id == user_id, Settlement.person_id == person_id)
    )
    entries += [
        (
            row.created_at,
            Entry(
                on=row.on,
                title=None,
                amount=-row.amount,
                settlement_id=row.id,
                method=row.method,
                category_id=row.category_id,
            ),
        )
        for row in settlements
    ]
    entries.sort(key=lambda item: (item[1].on, item[0]), reverse=True)
    return [entry for _, entry in entries]

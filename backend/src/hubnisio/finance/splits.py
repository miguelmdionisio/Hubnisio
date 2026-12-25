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

from sqlalchemy import Subquery, and_, case, func, select, union_all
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


def refund_shares(
    total: Decimal, shares: Sequence[Decimal], refunds: Sequence[Decimal]
) -> list[list[Decimal]]:
    """How much of each refund goes to each of the others, whose shares of the payment were
    `shares`: in proportion, in cents, the odd cents the user's unless they had no part in it.
    Once all of it came back, nobody owes or is owed a cent."""
    result: list[list[Decimal]] = []
    back = [Decimal() for _ in shares]
    returned = Decimal()
    whole_theirs = sum(shares) == total
    for refund in refunds:
        returned += refund
        if returned >= total:
            amounts = [max(share - had, Decimal()) for share, had in zip(shares, back, strict=True)]
        else:
            amounts = [
                (refund * share / total).quantize(CENT, rounding=ROUND_DOWN) for share in shares
            ]
            left = refund - sum(amounts) if whole_theirs else Decimal()
            for index in range(len(amounts)):
                extra = min(left, CENT)
                amounts[index] += extra
                left -= extra
        back = [had + amount for had, amount in zip(back, amounts, strict=True)]
        result.append(amounts)
    return result


# Signed as what it does to a debt: a refund's shares lower it, and so does what they paid.
_SHARE = case(
    (and_(Split.refund_of.is_(None), Split.paid_by.is_(None)), SplitShare.amount),
    else_=-SplitShare.amount,
)


def others_amounts(user_id: uuid.UUID) -> Subquery:
    """What to add to each transaction, in its currency, to get the user's own part of it: what
    others owe on it (negative on a refund), less what it settles."""
    parts = union_all(
        select(Split.transaction_id, _SHARE.label("amount"))
        .join(SplitShare, SplitShare.split_id == Split.id)
        .where(Split.user_id == user_id, Split.transaction_id.is_not(None)),
        select(Settlement.transaction_id, -Settlement.transaction_amount).where(
            Settlement.user_id == user_id, Settlement.transaction_id.is_not(None)
        ),
    ).subquery()
    return (
        select(parts.c.transaction_id, func.sum(parts.c.amount).label("amount"))
        .group_by(parts.c.transaction_id)
        .subquery("others")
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
    refund_of: uuid.UUID | None = None  # the split whose money this is back
    rule_id: uuid.UUID | None = None  # the rule that made it
    shares: list[Share] = field(default_factory=list[Share])

    @property
    def others(self) -> Decimal:
        """What to add to the transaction's amount for the user's own part."""
        total = sum((share.amount for share in self.shares), Decimal())
        return total if self.refund_of is None else -total


@dataclass(frozen=True)
class Settles:
    """What a transaction pays back to or from one person."""

    id: uuid.UUID
    person_id: uuid.UUID
    name: str
    amount: Decimal  # of the transaction, with its sign and currency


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
            split.transaction_id,
            SplitOf(split.id, split.method, split.own_parts, split.refund_of, split.rule_id),
        )
        entry.shares.append(Share(share.person_id, name, share.amount, share.parts))
    return found


async def settled_by(
    session: AsyncSession, user_id: uuid.UUID, transaction_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[Settles]]:
    """What these transactions settle."""
    rows = await session.execute(
        select(
            Settlement.transaction_id,
            Settlement.id,
            Settlement.person_id,
            Person.name,
            Settlement.transaction_amount,
        )
        .join(Person, Person.id == Settlement.person_id)
        .where(Settlement.user_id == user_id, Settlement.transaction_id.in_(transaction_ids))
        .order_by(Person.name, Person.id)
    )
    found: dict[uuid.UUID, list[Settles]] = {}
    for transaction_id, id_, person_id, name, amount in rows:
        if transaction_id is not None and amount is not None:
            found.setdefault(transaction_id, []).append(Settles(id_, person_id, name, amount))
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
    transaction_id: uuid.UUID | None = None  # None where there was one: the payment is gone
    total: Decimal | None = None  # the whole payment, in its currency
    currency: str | None = None
    settlement_id: uuid.UUID | None = None
    method: SettlementMethod | None = None
    refund: bool = False  # money back for a split payment
    paid_by_them: bool = False  # and `total` is the user's part
    category_id: uuid.UUID | None = None


async def balances(
    session: AsyncSession, user_id: uuid.UUID, person_id: uuid.UUID | None = None
) -> list[Balance]:
    """Everybody the user splits with (or one of them), by name."""
    people = select(Person).where(Person.user_id == user_id).order_by(Person.name, Person.id)
    if person_id is not None:
        people = people.where(Person.id == person_id)
    found = {person.id: Balance(person) for person in await session.scalars(people)}
    euros = func.round(eur_amount(_SHARE, Split.currency, Split.on), 2)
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
    euros = func.round(eur_amount(_SHARE, Split.currency, Split.on), 2)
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
                refund=split.refund_of is not None,
                paid_by_them=split.paid_by is not None,
                category_id=split.category_id,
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
                transaction_id=row.transaction_id,
                category_id=row.category_id,
            ),
        )
        for row in settlements
    ]
    entries.sort(key=lambda item: (item[1].on, item[0]), reverse=True)
    return [entry for _, entry in entries]


@dataclass(frozen=True)
class OtherSpending:
    """Spending with no bank transaction: a debt written off, or the user's part of what somebody
    else paid. In euros, above zero."""

    id: uuid.UUID
    on: date
    title: str | None  # None for a write-off
    person_id: uuid.UUID
    person: str
    category_id: uuid.UUID | None
    amount: Decimal


async def other_spending(
    session: AsyncSession, user_id: uuid.UUID, first: date, end: date
) -> list[OtherSpending]:
    """From `first` up to `end` (exclusive), newest first."""
    paid = await session.execute(
        select(Split, Person.name)
        .join(Person, Person.id == Split.paid_by)
        .where(Split.user_id == user_id, Split.on >= first, Split.on < end)
    )
    found = [
        OtherSpending(
            split.id, split.on, split.title, person_id, name, split.category_id, split.total
        )
        for split, name in paid
        if (person_id := split.paid_by) is not None
    ]
    written_off = await session.execute(
        select(Settlement, Person.name)
        .join(Person, Person.id == Settlement.person_id)
        .where(
            Settlement.user_id == user_id,
            Settlement.method == SettlementMethod.WRITE_OFF,
            Settlement.on >= first,
            Settlement.on < end,
        )
    )
    found += [
        OtherSpending(row.id, row.on, None, row.person_id, name, row.category_id, row.amount)
        for row, name in written_off
    ]
    return sorted(found, key=lambda entry: (entry.on, entry.id), reverse=True)

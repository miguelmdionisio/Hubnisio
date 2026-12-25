"""Splits that rules make (ADR-0012). A rule splits a payment once, when it first sees it: what's
there already, by hand or by a rule, is never redone, and a split the user removed stays removed.
"""

import uuid
from collections.abc import Collection, Mapping

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.finance.categorize.rules import SplitPayment
from hubnisio.finance.kinds import kind_is
from hubnisio.finance.models import (
    Category,
    CategoryAssignment,
    Counterparty,
    Person,
    Settlement,
    Split,
    SplitShare,
    Transaction,
    TransactionAnnotation,
    TransactionKind,
    TransactionStatus,
    Transfer,
)
from hubnisio.finance.scoping import (
    own_annotation,
    own_assignment,
    own_transfer,
    sole_account_ids,
)
from hubnisio.finance.splits import CannotDivide, Wanted, divide


async def split_by_rules(
    session: AsyncSession,
    user_id: uuid.UUID,
    wanted: Mapping[uuid.UUID, tuple[SplitPayment, uuid.UUID]],
) -> int:
    """Split the payments that rules matched (by transaction: what to do, and the rule), where the
    user could by hand. Returns how many. The caller commits."""
    if not wanted:
        return 0
    active = set(
        await session.scalars(
            select(Person.id).where(Person.user_id == user_id, Person.archived_at.is_(None))
        )
    )
    # A payment whose account was deleted and linked again is a new row: its split is still there.
    same_payment = exists().where(
        Split.user_id == user_id,
        Split.transaction_id.is_(None),
        Split.paid_by.is_(None),
        Split.refund_of.is_(None),
        Split.on == Transaction.occurred_on,
        Split.total == -Transaction.amount,
        Split.currency == Transaction.currency,
    )
    rows = await session.execute(
        select(Transaction, Counterparty.name)
        .outerjoin(Transfer, own_transfer(user_id))
        .outerjoin(TransactionAnnotation, own_annotation(user_id))
        .outerjoin(Counterparty, Counterparty.id == TransactionAnnotation.counterparty_id)
        .outerjoin(CategoryAssignment, own_assignment(user_id))
        .outerjoin(Category, Category.id == CategoryAssignment.category_id)
        .where(
            Transaction.id.in_(wanted),
            Transaction.account_id.in_(sole_account_ids(user_id)),
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.amount < 0,
            kind_is(TransactionKind.EXPENSE, user_id),
            TransactionAnnotation.unsplit.is_not(True),
            ~exists().where(Split.transaction_id == Transaction.id, Split.user_id == user_id),
            ~exists().where(
                Settlement.transaction_id == Transaction.id, Settlement.user_id == user_id
            ),
            ~same_payment,
        )
    )
    made = 0
    for transaction, merchant in rows.tuples().all():
        action, rule_id = wanted[transaction.id]
        if not {share.person_id for share in action.shares} <= active:
            continue
        others = [Wanted(share.person_id, None, share.parts) for share in action.shares]
        try:
            amounts = divide(-transaction.amount, action.method, action.own_parts, others)
        except CannotDivide:  # too little to go round
            continue
        split = Split(
            id=uuid.uuid7(),
            user_id=user_id,
            transaction_id=transaction.id,
            title=split_title(merchant, transaction),
            on=transaction.occurred_on,
            total=-transaction.amount,
            currency=transaction.currency,
            method=action.method,
            own_parts=action.own_parts,
            rule_id=rule_id,
        )
        try:
            async with session.begin_nested():
                session.add(split)
                await session.flush()
                session.add_all(
                    SplitShare(
                        split_id=split.id,
                        person_id=share.person_id,
                        amount=amount,
                        parts=share.parts,
                    )
                    for share, amount in zip(action.shares, amounts, strict=True)
                )
        except IntegrityError:  # the user split it, or removed the person, this very moment
            continue
        made += 1
    return made


async def reattach(
    session: AsyncSession, user_id: uuid.UUID, transaction_ids: Collection[uuid.UUID]
) -> None:
    """A deleted account linked again brings its payments back as new rows (`transaction_ids`).
    Give them the splits and settlements the old ones had, where only one payment fits. The caller
    commits."""
    splits = await session.scalars(
        select(Split).where(
            Split.user_id == user_id, Split.transaction_id.is_(None), Split.paid_by.is_(None)
        )
    )
    settlements = await session.scalars(
        select(Settlement).where(
            Settlement.user_id == user_id,
            Settlement.transaction_id.is_(None),
            # The whole payment, in euros: of a part, the payment's amount isn't kept.
            Settlement.transaction_amount == Settlement.amount,
        )
    )
    lost: list[Split | Settlement] = [*splits, *settlements]
    if not lost or not transaction_ids:
        return
    rows = await session.execute(
        select(Transaction, Counterparty.name)
        .outerjoin(TransactionAnnotation, own_annotation(user_id))
        .outerjoin(Counterparty, Counterparty.id == TransactionAnnotation.counterparty_id)
        .where(
            Transaction.id.in_(transaction_ids),
            Transaction.account_id.in_(sole_account_ids(user_id)),
            Transaction.status == TransactionStatus.BOOKED,
            Transaction.occurred_on.in_({one.on for one in lost}),
            *(
                ~exists().where(model.transaction_id == Transaction.id, model.user_id == user_id)
                for model in (Split, Settlement)
            ),
        )
    )
    free = list(rows.tuples())
    for one in lost:
        if isinstance(one, Split):
            amount = -one.total if one.refund_of is None else one.total
            currency, title = one.currency, one.title
        else:
            amount, currency, title = one.amount, "EUR", None
        fits = [
            row
            for row in free
            if (row[0].occurred_on, row[0].amount, row[0].currency) == (one.on, amount, currency)
            and title in (None, split_title(row[1], row[0]))
        ]
        if len(fits) == 1:
            one.transaction_id = fits[0][0].id
            free.remove(fits[0])
    await session.flush()


def split_title(merchant: str | None, transaction: Transaction) -> str:
    """What the payment was, kept with the split in case the payment goes."""
    name = merchant or transaction.counterparty_name or transaction.description or "Payment"
    return name[:200]

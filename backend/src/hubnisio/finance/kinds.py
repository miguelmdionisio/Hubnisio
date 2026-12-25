"""A transaction's kind as SQL (ADR-0007): a transfer if it's in a transfer pair or overridden, or
if all of it settles debts with people the user splits with (ADR-0012);
otherwise its override, otherwise its category's kind, otherwise its sign.

The expressions read `Transfer` and `TransactionAnnotation`, and `kind_is` also `Category`, so
the query must outer-join them (see `transactions_api._query`).
"""

import uuid
from typing import Any

from sqlalchemy import and_, func, not_, or_, select

from hubnisio.finance.models import (
    Category,
    CategoryKind,
    Settlement,
    Transaction,
    TransactionAnnotation,
    TransactionKind,
    Transfer,
)

# NULL-safe: a transaction without an annotation or a transfer pair isn't a transfer.
IS_TRANSFER = or_(
    Transfer.id.is_not(None),
    TransactionAnnotation.kind_override.is_not_distinct_from(TransactionKind.TRANSFER),
)


def settles_in_full(user_id: uuid.UUID) -> Any:
    """All of the payment paid a debt back: neither spending nor income. NULL-safe."""
    settled = (
        select(func.sum(Settlement.transaction_amount))
        .where(Settlement.transaction_id == Transaction.id, Settlement.user_id == user_id)
        .correlate(Transaction)
        .scalar_subquery()
    )
    return Transaction.amount.is_not_distinct_from(settled)


def is_transfer(user_id: uuid.UUID) -> Any:
    """What counts as neither spending nor income."""
    return or_(IS_TRANSFER, settles_in_full(user_id))


def kind_is(kind: TransactionKind, user_id: uuid.UUID) -> Any:
    """Money in with an expense category is an expense (a repayment or refund lowers that
    category's spending); money out with an income category is income."""
    override = TransactionAnnotation.kind_override
    match kind:
        case TransactionKind.TRANSFER:
            return is_transfer(user_id)
        case TransactionKind.INCOME:
            category_kind, sign = CategoryKind.INCOME, Transaction.amount > 0
        case _:
            category_kind, sign = CategoryKind.EXPENSE, Transaction.amount <= 0
    derived = and_(
        override.is_(None),
        or_(Category.kind == category_kind, and_(Category.id.is_(None), sign)),
    )
    return and_(not_(is_transfer(user_id)), or_(override.is_not_distinct_from(kind), derived))

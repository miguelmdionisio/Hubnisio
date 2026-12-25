"""What a principal may see, and which accounts count in their totals (ADR-0011). Every finance
query that returns account data goes through one of the sets here.

- Bank data (accounts, transactions, balances, investments) belongs to an account's owners: a
  user sees the accounts they own, and nobody else's. A joint account has two owners.
- What a user decided (categories, merchants, rules, budgets, annotations, transfer pairs,
  recurring payments) carries their `user_id`. A query that joins one of those to a transaction
  must also match `user_id`: on a joint account the other owner has rows of their own. The
  `own_…` conditions here do.
- An account an owner hid (ADR-0007, "Retiring an account") stays visible to them, so its past
  transactions keep counting in spending, budgets and the transactions list, but it isn't
  listed: account lists and filters, net worth and upcoming payments leave it out.
- A shared pot's own spending and balance don't count in its owner's totals; what they move
  into it does (`insights.spending`).
"""

import uuid

from sqlalchemy import ColumnElement, Select, and_, exists, not_, or_, select
from sqlalchemy.orm import aliased

from hubnisio.core.auth import Principal
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    CategoryAssignment,
    Transaction,
    TransactionAnnotation,
    Transfer,
)


def owned_account_ids(user_id: uuid.UUID) -> Select[uuid.UUID]:
    """One user's accounts, hidden ones included: for code acting for a user it was handed (the
    sync, categorizing, the CLI)."""
    return select(AccountOwner.account_id).where(AccountOwner.user_id == user_id)


def visible_account_ids(principal: Principal) -> Select[uuid.UUID]:
    """The accounts whose data the principal may see, hidden ones included."""
    return owned_account_ids(principal.user_id)


def listed_account_ids(principal: Principal) -> Select[uuid.UUID]:
    """The visible accounts that aren't hidden: what's listed and counted as current."""
    return visible_account_ids(principal).where(AccountOwner.hidden_at.is_(None))


def counted_account_ids(principal: Principal) -> Select[uuid.UUID]:
    """The accounts whose transactions count in the principal's totals: not their pots. Hidden
    ones are included."""
    return visible_account_ids(principal).where(not_(AccountOwner.is_pot))


def net_worth_account_ids(principal: Principal) -> Select[uuid.UUID]:
    """The accounts whose balances count in the principal's net worth."""
    return listed_account_ids(principal).where(
        not_(AccountOwner.is_pot), AccountOwner.include_in_net_worth
    )


# How a user's decisions join to `Transaction`.


def own_annotation(user_id: uuid.UUID) -> ColumnElement[bool]:
    return and_(
        TransactionAnnotation.transaction_id == Transaction.id,
        TransactionAnnotation.user_id == user_id,
    )


def own_assignment(user_id: uuid.UUID) -> ColumnElement[bool]:
    return and_(
        CategoryAssignment.transaction_id == Transaction.id, CategoryAssignment.user_id == user_id
    )


def own_transfer(user_id: uuid.UUID) -> ColumnElement[bool]:
    """The transfer pair either side of which is this transaction."""
    return and_(
        Transfer.user_id == user_id,
        or_(Transfer.outgoing_id == Transaction.id, Transfer.incoming_id == Transaction.id),
    )


def sole_account_ids(user_id: uuid.UUID) -> Select[uuid.UUID]:
    """The bank accounts that are the user's alone, not shared pots: those whose payments can be
    split and can settle debts."""
    others = aliased(AccountOwner)
    return (
        select(AccountOwner.account_id)
        .join(Account, Account.id == AccountOwner.account_id)
        .where(
            AccountOwner.user_id == user_id,
            AccountOwner.is_pot.is_(False),
            Account.is_investment.is_(False),
            ~exists().where(
                others.account_id == AccountOwner.account_id, others.user_id != user_id
            ),
        )
    )

"""Money back (M11 S3, ADR-0012): bank payments that settle debts, refunds of split payments, the
senders remembered for a person, and the suggestions refused. The analytics views leave out what a
payment settles, as the app does.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-25
"""

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _earlier(name: str) -> ModuleType:
    """An earlier migration. Released ones are never edited: a frozen copy of its views."""
    path = Path(__file__).with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"migration_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No migration {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_M32 = _earlier("0032_splits")

# What to add to a transaction for the member's own part (lent), and what it settles.
_OTHERS = """
        LEFT JOIN LATERAL (
            SELECT sum(st.transaction_amount) AS amount
            FROM finance.settlements st
            WHERE st.transaction_id = t.id AND st.user_id = v.user_id
        ) settled ON true
        LEFT JOIN LATERAL (
            SELECT sum(CASE WHEN s.refund_of IS NULL THEN ss.amount ELSE -ss.amount END)
                       - coalesce(settled.amount, 0) AS amount
            FROM finance.splits s
            JOIN finance.split_shares ss ON ss.split_id = s.id
            WHERE s.transaction_id = t.id AND s.user_id = v.user_id
        ) shared ON true
        CROSS JOIN LATERAL (
            SELECT coalesce(shared.amount, -settled.amount) AS amount
        ) lent
"""


def _before() -> dict[str, tuple[str, str]]:
    """The two views as 0032 left them."""
    views = _M32._views_before()
    return {
        "transactions": _M32._transactions(*views["transactions"]),
        "monthly_category_spend": _M32._monthly(*views["monthly_category_spend"]),
    }


def _transactions(comment: str, query: str) -> tuple[str, str]:
    return (
        comment + " What a payment settles with those people isn't in own_amount either, and one "
        "that settles in full is a transfer.",
        _M32._with(
            query,
            (_M32._LENT, _OTHERS),
            (
                "WHEN tr.id IS NOT NULL OR ann.kind_override = 'transfer' THEN 'transfer'",
                "WHEN tr.id IS NOT NULL OR ann.kind_override = 'transfer'\n"
                "                       OR settled.amount = t.amount THEN 'transfer'",
            ),
        ),
    )


def _monthly(comment: str, query: str) -> tuple[str, str]:
    return (
        comment + " What a payment settles with those people is neither spending nor income.",
        _M32._with(
            query,
            (_M32._LENT, _OTHERS),
            (
                "((tr.id IS NULL AND ann.kind_override IS DISTINCT FROM 'transfer')",
                "((tr.id IS NULL AND ann.kind_override IS DISTINCT FROM 'transfer'\n"
                "                    AND settled.amount IS DISTINCT FROM t.amount)",
            ),
        ),
    )


def upgrade() -> None:
    op.execute("ALTER TYPE finance.settlement_method ADD VALUE 'bank'")
    op.add_column("splits", sa.Column("refund_of", sa.Uuid(), nullable=True), schema="finance")
    op.create_foreign_key(
        "fk_splits_refund_of_splits",
        "splits",
        "splits",
        ["refund_of"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="CASCADE",
    )
    op.create_index("ix_finance_splits_refund_of", "splits", ["refund_of"], schema="finance")
    op.add_column(
        "settlements", sa.Column("transaction_id", sa.Uuid(), nullable=True), schema="finance"
    )
    op.add_column(
        "settlements",
        sa.Column("transaction_amount", sa.Numeric(precision=19, scale=4), nullable=True),
        schema="finance",
    )
    op.create_foreign_key(
        "fk_settlements_transaction_id_transactions",
        "settlements",
        "transactions",
        ["transaction_id"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_settlements_transaction_id_person_id",
        "settlements",
        ["transaction_id", "person_id"],
        schema="finance",
    )
    op.create_table(
        "person_names",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["finance.people.id"],
            name="fk_person_names_person_id_people",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("person_id", "name", name="pk_person_names"),
        schema="finance",
    )
    op.create_table(
        "settlement_dismissals",
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["finance.transactions.id"],
            name="fk_settlement_dismissals_transaction_id_transactions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["finance.people.id"],
            name="fk_settlement_dismissals_person_id_people",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["core.users.id"],
            name="fk_settlement_dismissals_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("transaction_id", "person_id", name="pk_settlement_dismissals"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_settlement_dismissals_person_id",
        "settlement_dismissals",
        ["person_id"],
        schema="finance",
    )
    before = _before()
    _M32._view("transactions", *_transactions(*before["transactions"]))
    _M32._view("monthly_category_spend", *_monthly(*before["monthly_category_spend"]))


def downgrade() -> None:
    """Links to bank payments and refunds are lost: that money counts as income again."""
    # Both read other_spending or settlements, whose column changes type.
    op.execute("DROP VIEW analytics.monthly_category_spend")
    op.execute("DROP VIEW analytics.other_spending")
    before = _before()
    _M32._view("transactions", *before["transactions"])
    op.drop_table("settlement_dismissals", schema="finance")
    op.drop_table("person_names", schema="finance")
    op.execute("DELETE FROM finance.settlements WHERE method = 'bank'")
    op.execute("DELETE FROM finance.splits WHERE refund_of IS NOT NULL")
    op.drop_column("settlements", "transaction_amount", schema="finance")
    op.drop_column("settlements", "transaction_id", schema="finance")
    op.drop_column("splits", "refund_of", schema="finance")
    # An enum value can't be dropped: the type is made again without it.
    op.execute("ALTER TYPE finance.settlement_method RENAME TO settlement_method_old")
    op.execute("CREATE TYPE finance.settlement_method AS ENUM ('cash', 'write_off')")
    op.execute(
        "ALTER TABLE finance.settlements ALTER COLUMN method TYPE finance.settlement_method"
        " USING method::text::finance.settlement_method"
    )
    op.execute("DROP TYPE finance.settlement_method_old")
    _M32._view("other_spending", *_M32.OTHER_SPENDING, create="CREATE VIEW")
    _M32._view("monthly_category_spend", *before["monthly_category_spend"])

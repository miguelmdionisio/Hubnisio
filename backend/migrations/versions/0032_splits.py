"""Payments split with other people (M11 S2, ADR-0012): people, splits with their shares, and cash
settlements and write-offs. The analytics views count only the member's own part, as the app does.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-25
"""

import importlib.util
import uuid
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

METHOD = postgresql.ENUM(
    "equal", "amounts", "parts", name="split_method", schema="finance", create_type=False
)
SETTLEMENT = postgresql.ENUM(
    "cash", "write_off", name="settlement_method", schema="finance", create_type=False
)


def _views_before() -> dict[str, tuple[str, str]]:
    """The views as 0025 left them. Released migrations are never edited: a frozen copy."""
    path = Path(__file__).with_name("0025_independent_users.py")
    spec = importlib.util.spec_from_file_location("migration_0025", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No migration {path}.")
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name: (comment, query) for name, comment, query in module.VIEWS}


def _with(query: str, *changes: tuple[str, str]) -> str:
    for old, new in changes:
        if query.count(old) != 1:
            raise RuntimeError(f"Expected once in the view: {old}")
        query = query.replace(old, new)
    return query


# What others owe on a transaction, in its currency.
_LENT = """
        LEFT JOIN LATERAL (
            SELECT sum(ss.amount) AS amount
            FROM finance.splits s
            JOIN finance.split_shares ss ON ss.split_id = s.id
            WHERE s.transaction_id = t.id AND s.user_id = v.user_id
        ) lent ON true
"""

OTHER_SPENDING = (
    "Spending with no bank transaction: debts the member wrote off, on that day. In euros, "
    "signed (negative = spending). Part of monthly_category_spend.",
    """
    SELECT s.on AS occurred_on, s.category_id, -s.amount AS eur_amount
    FROM finance.settlements s
    JOIN analytics.me ON me.user_id = s.user_id
    WHERE s.method = 'write_off'
    """,
)


def _transactions(comment: str, query: str) -> tuple[str, str]:
    return (
        comment + " own_amount and own_eur_amount are the member's own part of a payment they "
        "split with other people, else the whole amount: only that part counts as spending.",
        _with(
            query,
            (
                "ov.account_id AS transfer_account_id",
                "ov.account_id AS transfer_account_id,\n"
                "               t.amount + coalesce(lent.amount, 0) AS own_amount,\n"
                "               (t.amount + coalesce(lent.amount, 0))\n"
                "                   / CASE WHEN t.currency = 'EUR' THEN 1 ELSE fx.rate END\n"
                "                   AS own_eur_amount",
            ),
            (
                "LEFT JOIN finance.counterparties cp ON cp.id = ann.counterparty_id",
                "LEFT JOIN finance.counterparties cp ON cp.id = ann.counterparty_id" + _LENT,
            ),
        ),
    )


def _monthly(comment: str, query: str) -> tuple[str, str]:
    return (
        comment + " Of a payment split with other people only the member's own part counts, and "
        "other_spending is included.",
        _with(
            query,
            ("SELECT t.amount, t.currency,", "SELECT t.amount, lent.amount AS lent, t.currency,"),
            (
                "            WHERE t.status = 'booked'",
                _LENT + "            WHERE t.status = 'booked'",
            ),
            (
                "WHEN t.currency = 'EUR' THEN coalesce(t.assigned, t.amount)\n"
                "                       ELSE coalesce(t.assigned, t.amount) / fx.rate",
                "WHEN t.currency = 'EUR'\n"
                "                       THEN coalesce(t.assigned, t.amount) + coalesce(t.lent, 0)\n"
                "                   ELSE (coalesce(t.assigned, t.amount) + coalesce(t.lent, 0))\n"
                "                           / fx.rate",
            ),
            (
                "        )\n        SELECT month, category_id, kind,",
                "            UNION ALL\n"
                "            SELECT date_trunc('month', o.occurred_on::timestamp)::date,\n"
                "               o.category_id, 'expense', o.eur_amount\n"
                "            FROM analytics.other_spending o\n"
                "        )\n        SELECT month, category_id, kind,",
            ),
        ),
    )


def _view(name: str, comment: str, query: str, create: str = "CREATE OR REPLACE VIEW") -> None:
    op.execute(f"{create} analytics.{name} WITH (security_barrier) AS {query}")
    op.execute(f"COMMENT ON VIEW analytics.{name} IS '{comment.replace("'", "''")}'")
    op.execute(f"GRANT SELECT ON analytics.{name} TO hub_ai")


def _user_id() -> sa.Column[uuid.UUID]:
    return sa.Column("user_id", sa.Uuid(), nullable=False)


def _users_key(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["core.users.id"], name=f"fk_{table}_user_id_users", ondelete="CASCADE"
    )


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    for enum in (METHOD, SETTLEMENT):
        enum.create(op.get_bind())
    op.create_table(
        "people",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id(),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        _users_key("people"),
        sa.PrimaryKeyConstraint("id", name="pk_people"),
        sa.UniqueConstraint("user_id", "name", name="uq_people_user_id_name"),
        schema="finance",
    )
    op.create_table(
        "splits",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id(),
        sa.Column("transaction_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("on", sa.Date(), nullable=False),
        sa.Column("total", sa.Numeric(precision=19, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("method", METHOD, nullable=False),
        sa.Column("own_parts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        _created_at(),
        sa.CheckConstraint("total > 0", name="ck_splits_total"),
        _users_key("splits"),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["finance.transactions.id"],
            name="fk_splits_transaction_id_transactions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_splits"),
        sa.UniqueConstraint("user_id", "transaction_id", name="uq_splits_user_id_transaction_id"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_splits_transaction_id", "splits", ["transaction_id"], schema="finance"
    )
    op.create_table(
        "split_shares",
        sa.Column("split_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=19, scale=4), nullable=False),
        sa.Column("parts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_split_shares_amount"),
        sa.ForeignKeyConstraint(
            ["split_id"],
            ["finance.splits.id"],
            name="fk_split_shares_split_id_splits",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["finance.people.id"],
            name="fk_split_shares_person_id_people",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("split_id", "person_id", name="pk_split_shares"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_split_shares_person_id", "split_shares", ["person_id"], schema="finance"
    )
    op.create_table(
        "settlements",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id(),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("method", SETTLEMENT, nullable=False),
        sa.Column("amount", sa.Numeric(precision=19, scale=4), nullable=False),
        sa.Column("on", sa.Date(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        _created_at(),
        sa.CheckConstraint("amount <> 0", name="ck_settlements_amount"),
        _users_key("settlements"),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["finance.people.id"],
            name="fk_settlements_person_id_people",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["finance.categories.id"],
            name="fk_settlements_category_id_categories",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_settlements"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_settlements_person_id", "settlements", ["person_id"], schema="finance"
    )
    op.create_index("ix_settlements_user_id_on", "settlements", ["user_id", "on"], schema="finance")

    before = _views_before()
    _view("other_spending", *OTHER_SPENDING, create="CREATE VIEW")
    _view("transactions", *_transactions(*before["transactions"]))
    _view("monthly_category_spend", *_monthly(*before["monthly_category_spend"]))


def downgrade() -> None:
    """People, splits and settlements are lost: payments count in full again."""
    before = _views_before()
    _view("monthly_category_spend", *before["monthly_category_spend"])
    op.execute("DROP VIEW analytics.other_spending")
    op.execute("DROP VIEW analytics.transactions")  # a replacement can't drop columns
    _view("transactions", *before["transactions"], create="CREATE VIEW")
    for table in ("settlements", "split_shares", "splits", "people"):
        op.drop_table(table, schema="finance")
    for enum in (SETTLEMENT, METHOD):
        enum.drop(op.get_bind())

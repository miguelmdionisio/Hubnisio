"""What somebody else paid for the user, and saved groups to split with (M11 S4, ADR-0012). The
analytics' other_spending holds the user's part of the first, without titles or people.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WRITTEN_OFF = """
    SELECT s.on AS occurred_on, s.category_id, -s.amount AS eur_amount
    FROM finance.settlements s
    JOIN analytics.me ON me.user_id = s.user_id
    WHERE s.method = 'write_off'
"""
PAID_BY_OTHERS = """
    UNION ALL
    SELECT p.on, p.category_id, -p.total
    FROM finance.splits p
    JOIN analytics.me ON me.user_id = p.user_id
    WHERE p.paid_by IS NOT NULL
"""


def _view(comment: str, query: str) -> None:
    op.execute(
        "CREATE OR REPLACE VIEW analytics.other_spending WITH (security_barrier) AS " + query
    )
    op.execute(f"COMMENT ON VIEW analytics.other_spending IS '{comment}'")
    op.execute("GRANT SELECT ON analytics.other_spending TO hub_ai")


def upgrade() -> None:
    op.add_column("splits", sa.Column("paid_by", sa.Uuid(), nullable=True), schema="finance")
    op.add_column("splits", sa.Column("category_id", sa.Uuid(), nullable=True), schema="finance")
    op.create_foreign_key(
        "fk_splits_paid_by_people",
        "splits",
        "people",
        ["paid_by"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_splits_category_id_categories",
        "splits",
        "categories",
        ["category_id"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="SET NULL",
    )
    op.create_index("ix_finance_splits_paid_by", "splits", ["paid_by"], schema="finance")
    op.create_check_constraint(
        op.f("ck_splits_paid_by"),
        "splits",
        "paid_by IS NULL OR (transaction_id IS NULL AND refund_of IS NULL AND currency = 'EUR')",
        schema="finance",
    )
    op.create_table(
        "split_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("own_parts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name="fk_split_groups_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_split_groups"),
        sa.UniqueConstraint("user_id", "name", name="uq_split_groups_user_id_name"),
        schema="finance",
    )
    op.create_table(
        "split_group_members",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("parts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["finance.split_groups.id"],
            name="fk_split_group_members_group_id_split_groups",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["finance.people.id"],
            name="fk_split_group_members_person_id_people",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "person_id", name="pk_split_group_members"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_split_group_members_person_id",
        "split_group_members",
        ["person_id"],
        schema="finance",
    )
    _view(
        "Spending with no bank transaction: debts the member wrote off, and their part of what "
        "other people paid for them, on that day. In euros, signed (negative = spending). Part of "
        "monthly_category_spend.",
        WRITTEN_OFF + PAID_BY_OTHERS,
    )


def downgrade() -> None:
    """What other people paid is lost: it stops counting as spending and as owed."""
    _view(
        "Spending with no bank transaction: debts the member wrote off, on that day. In euros, "
        "signed (negative = spending). Part of monthly_category_spend.",
        WRITTEN_OFF,
    )
    op.drop_table("split_group_members", schema="finance")
    op.drop_table("split_groups", schema="finance")
    op.execute("DELETE FROM finance.splits WHERE paid_by IS NOT NULL")
    op.drop_constraint(op.f("ck_splits_paid_by"), "splits", schema="finance")
    op.drop_column("splits", "category_id", schema="finance")
    op.drop_column("splits", "paid_by", schema="finance")

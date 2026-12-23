"""Joint accounts (M10 U3, ADR-0011): `finance.joint_requests`, whether two people who linked the
same account agreed to share it, and the alert that asks.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("bill_due", "budget_over", "sync_failing", "key_lapsing", "backup_stale")
STATUS = postgresql.ENUM(
    "asked", "agreed", "declined", name="joint_status", schema="finance", create_type=False
)


def upgrade() -> None:
    op.execute("ALTER TYPE core.alert_kind ADD VALUE IF NOT EXISTS 'joint_account'")
    STATUS.create(op.get_bind())
    op.create_table(
        "joint_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("target_account_id", sa.Uuid(), nullable=False),
        sa.Column("status", STATUS, server_default="asked", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["finance.accounts.id"],
            name="fk_joint_requests_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_account_id"],
            ["finance.accounts.id"],
            name="fk_joint_requests_target_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_joint_requests"),
        sa.UniqueConstraint("account_id", name="uq_joint_requests_account_id"),
        schema="finance",
    )
    op.create_index(
        "ix_finance_joint_requests_target_account_id",
        "joint_requests",
        ["target_account_id"],
        schema="finance",
    )


def downgrade() -> None:
    op.drop_table("joint_requests", schema="finance")
    STATUS.drop(op.get_bind())
    # An enum value can't be dropped: rebuild the type without it.
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(f"DELETE FROM core.{table} WHERE kind = 'joint_account'")  # noqa: S608
    op.execute("ALTER TYPE core.alert_kind RENAME TO alert_kind_old")
    values = ", ".join(f"'{kind}'" for kind in KINDS)
    op.execute(f"CREATE TYPE core.alert_kind AS ENUM ({values})")
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(
            f"ALTER TABLE core.{table} ALTER COLUMN kind TYPE core.alert_kind "
            "USING kind::text::core.alert_kind"
        )
    op.execute("DROP TYPE core.alert_kind_old")

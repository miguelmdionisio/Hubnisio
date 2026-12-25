"""Splits a rule makes, and the alert about money in that may settle a debt (M11 S5, ADR-0012).

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("bill_due", "budget_over", "sync_failing", "key_lapsing", "backup_stale", "joint_account")


def upgrade() -> None:
    op.execute("ALTER TYPE core.alert_kind ADD VALUE IF NOT EXISTS 'money_back'")
    op.add_column("splits", sa.Column("rule_id", sa.Uuid(), nullable=True), schema="finance")
    op.create_foreign_key(
        "fk_splits_rule_id_rules",
        "splits",
        "rules",
        ["rule_id"],
        ["id"],
        source_schema="finance",
        referent_schema="finance",
        ondelete="SET NULL",
    )
    op.add_column(
        "transaction_annotations",
        sa.Column("unsplit", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="finance",
    )


def downgrade() -> None:
    """Splits a rule made stay, as if made by hand. A rule that splits loses that action, and a
    rule that did nothing else goes: the version before can't read it."""
    op.drop_column("transaction_annotations", "unsplit", schema="finance")
    op.drop_column("splits", "rule_id", schema="finance")
    op.execute(
        """
        UPDATE finance.rules SET actions = (
            SELECT coalesce(jsonb_agg(action), '[]'::jsonb)
            FROM jsonb_array_elements(actions) action WHERE action ->> 'type' <> 'split'
        )
        WHERE actions @> '[{"type": "split"}]'
        """
    )
    op.execute("DELETE FROM finance.rules WHERE actions = '[]'::jsonb")
    # An enum value can't be dropped: rebuild the type without it.
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(f"DELETE FROM core.{table} WHERE kind = 'money_back'")  # noqa: S608
    op.execute("ALTER TYPE core.alert_kind RENAME TO alert_kind_old")
    values = ", ".join(f"'{kind}'" for kind in KINDS)
    op.execute(f"CREATE TYPE core.alert_kind AS ENUM ({values})")
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(
            f"ALTER TABLE core.{table} ALTER COLUMN kind TYPE core.alert_kind "
            "USING kind::text::core.alert_kind"
        )
    op.execute("DROP TYPE core.alert_kind_old")

"""Backups (M5 S4): `core.backups`, the record of each snapshot the backup stored; `hub_backup`,
the group its login joins (reads everything, adds only to that record); and the alert for a
backup that is overdue.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "hub_backup"
KINDS = ("bill_due", "budget_over", "sync_failing", "key_lapsing")


def upgrade() -> None:
    op.execute("ALTER TYPE core.alert_kind ADD VALUE IF NOT EXISTS 'backup_stale'")
    op.create_table(
        "backups",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column(
            "finished_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_backups"),
        schema="core",
    )
    # The API only reads it, so a taken-over API can't claim backups that didn't happen.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON core.backups FROM hub_app")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN;
            END IF;
        END
        $$
        """
    )
    op.execute(f"GRANT pg_read_all_data TO {ROLE}")
    op.execute(f"GRANT INSERT ON core.backups TO {ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE pg_read_all_data FROM {ROLE}")
    op.execute(f"DROP OWNED BY {ROLE}")
    op.execute(f"DROP ROLE {ROLE}")
    op.drop_table("backups", schema="core")
    # An enum value can't be dropped: rebuild the type without it.
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(f"DELETE FROM core.{table} WHERE kind = 'backup_stale'")  # noqa: S608
    op.execute("ALTER TYPE core.alert_kind RENAME TO alert_kind_old")
    values = ", ".join(f"'{kind}'" for kind in KINDS)
    op.execute(f"CREATE TYPE core.alert_kind AS ENUM ({values})")
    for table in ("alert_preferences", "alerts_sent"):
        op.execute(
            f"ALTER TABLE core.{table} ALTER COLUMN kind TYPE core.alert_kind "
            "USING kind::text::core.alert_kind"
        )
    op.execute("DROP TYPE core.alert_kind_old")

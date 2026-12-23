"""Where a Garmin connection's history starts (M10 U6): two years before it was linked. The
connections there were keep February 2025, the hub's first owner's start.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("connections", sa.Column("backfill_from", sa.Date()), schema="health")
    op.execute("UPDATE health.connections SET backfill_from = DATE '2025-02-01'")
    op.alter_column("connections", "backfill_from", nullable=False, schema="health")


def downgrade() -> None:
    op.drop_column("connections", "backfill_from", schema="health")

"""No more key files (M10 U8, ADR-0011): the keys are in the database since 0028, so the names of
the files that held them go.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for schema in ("finance", "health"):
        op.drop_column("connections", "key_file", schema=schema)


def downgrade() -> None:
    for schema in ("health", "finance"):
        op.add_column("connections", sa.Column("key_file", sa.String(100)), schema=schema)

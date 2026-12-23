"""People (M10 U4, ADR-0011): a removed person's connection to an account they shared stays as
nobody's, because the account's raw replies came through it.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "connections", "user_id", existing_type=sa.Uuid(), nullable=True, schema="finance"
    )


def downgrade() -> None:
    """Refuses, by the constraint, once a person who shared an account was removed."""
    op.alter_column(
        "connections", "user_id", existing_type=sa.Uuid(), nullable=False, schema="finance"
    )

"""Each owner's order for their accounts: the first is their main one, which the overview opens
on. Accounts without a place come last, in the order they had.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("account_owners", sa.Column("position", sa.Integer()), schema="finance")


def downgrade() -> None:
    op.drop_column("account_owners", "position", schema="finance")

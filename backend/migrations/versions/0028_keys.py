"""Keys entered in the app (M10 U5, ADR-0011): each person's Enable Banking application, and the
Trading 212 and Garmin keys, encrypted in the database. `key_file` stays until `cli keys-import`
has moved the files in.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bank_apps",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("app_id", sa.String(length=64), nullable=False),
        sa.Column("key_encrypted", sa.Text(), nullable=False),
        sa.Column(
            "saved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name="fk_bank_apps_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_bank_apps"),
        schema="finance",
    )
    for schema in ("finance", "health"):
        op.add_column(
            "connections", sa.Column("key_encrypted", sa.Text(), nullable=True), schema=schema
        )
    op.alter_column(
        "connections", "key_file", existing_type=sa.String(100), nullable=True, schema="health"
    )


def downgrade() -> None:
    """Keys entered in the app are lost, and Garmin connections made there."""
    op.execute("DELETE FROM health.connections WHERE key_file IS NULL")
    op.alter_column(
        "connections", "key_file", existing_type=sa.String(100), nullable=False, schema="health"
    )
    for schema in ("health", "finance"):
        op.drop_column("connections", "key_encrypted", schema=schema)
    op.drop_table("bank_apps", schema="finance")

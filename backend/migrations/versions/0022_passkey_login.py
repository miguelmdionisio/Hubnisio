"""Passkey login (M5 S1): passkeys, signed-in devices, one-time enrolment links, WebAuthn
challenges waiting for their answer, and the audit log of security events (ADR-0004). Push
subscriptions remember the device that made them.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-22
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "core"


def _user(table: str, *, ondelete: str = "CASCADE", nullable: bool = False) -> list[Any]:
    return [
        sa.Column("user_id", sa.Uuid(), nullable=nullable),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=f"fk_{table}_user_id_users", ondelete=ondelete
        ),
    ]


def _time(name: str, *, default: bool = False, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if default else None,
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        "passkeys",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_user("passkeys"),
        sa.Column("credential_id", sa.LargeBinary(), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("sign_count", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        _time("created_at", default=True),
        _time("last_used_at", nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_passkeys"),
        sa.UniqueConstraint("credential_id", name="uq_passkeys_credential_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_user("sessions"),
        sa.Column("passkey_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("device", sa.String(length=100), nullable=False),
        _time("created_at", default=True),
        _time("last_seen_at"),
        _time("expires_at"),
        _time("verified_at"),
        sa.ForeignKeyConstraint(
            ["passkey_id"],
            ["core.passkeys.id"],
            name="fk_sessions_passkey_id_passkeys",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sessions"),
        sa.UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
        schema=SCHEMA,
    )
    op.create_table(
        "enrolment_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_user("enrolment_links"),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        _time("expires_at"),
        sa.PrimaryKeyConstraint("id", name="pk_enrolment_links"),
        sa.UniqueConstraint("token_hash", name="uq_enrolment_links_token_hash"),
        schema=SCHEMA,
    )
    op.create_table(
        "auth_challenges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("challenge", sa.LargeBinary(), nullable=False),
        *_user("auth_challenges", nullable=True),
        sa.Column("client", sa.String(length=64), nullable=False),
        _time("expires_at"),
        sa.PrimaryKeyConstraint("id", name="pk_auth_challenges"),
        schema=SCHEMA,
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        _time("at", default=True),
        *_user("audit_log", ondelete="SET NULL", nullable=True),
        sa.Column("event", sa.String(length=40), nullable=False),
        sa.Column("client", sa.String(length=64), nullable=False),
        sa.Column("detail", sa.String(length=100), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_log"),
        schema=SCHEMA,
    )
    # Which signed-in device turned each push subscription on.
    op.add_column(
        "push_subscriptions", sa.Column("session_id", sa.Uuid(), nullable=True), schema=SCHEMA
    )
    op.create_foreign_key(
        "fk_push_subscriptions_session_id_sessions",
        "push_subscriptions",
        "sessions",
        ["session_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_core_push_subscriptions_session_id",
        "push_subscriptions",
        ["session_id"],
        schema=SCHEMA,
    )
    for table, column in (("passkeys", "user_id"), ("sessions", "user_id")):
        op.create_index(f"ix_core_{table}_{column}", table, [column], schema=SCHEMA)
    op.create_index("ix_core_sessions_passkey_id", "sessions", ["passkey_id"], schema=SCHEMA)
    op.create_index(
        "ix_core_enrolment_links_user_id", "enrolment_links", ["user_id"], schema=SCHEMA
    )
    op.create_index("ix_audit_log_event_at", "audit_log", ["event", "at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_column("push_subscriptions", "session_id", schema=SCHEMA)
    for table in ("audit_log", "auth_challenges", "enrolment_links", "sessions", "passkeys"):
        op.drop_table(table, schema=SCHEMA)

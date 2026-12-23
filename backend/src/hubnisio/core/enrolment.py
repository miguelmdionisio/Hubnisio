"""One-time links that let a person add a passkey: their first, or a way back in after losing a
device. Made on the People page, or by `cli enrol-link`."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import sessions
from hubnisio.core.models import (
    AuditEvent,
    EnrolmentLink,
    LoginSession,
    Passkey,
    PushSubscription,
    User,
)
from hubnisio.core.settings import get_settings

# Somebody new gets their link in a message, and may open it hours later. Theirs opens an empty
# hub; a link into one that already holds data is short-lived.
INVITE_TTL = timedelta(hours=24)
RESET_TTL = timedelta(minutes=15)

# The events that sign a person in: with a passkey, or by adding their first.
SIGNED_IN = AuditEvent.event.in_(("login", "passkey_added"))


async def make_link(
    session: AsyncSession, user_id: uuid.UUID, *, reset: bool, client: str
) -> tuple[str, datetime]:
    """The link, and when it stops working. It replaces the person's earlier one. `reset` first
    removes every passkey of theirs and signs every device out. The caller commits."""
    # Not from their passkeys: a reset removes those, and their data is still there.
    joined = await session.scalar(
        select(or_(User.is_admin, exists().where(AuditEvent.user_id == User.id, SIGNED_IN))).where(
            User.id == user_id
        )
    )
    if reset:
        for model in (PushSubscription, LoginSession, Passkey):
            await session.execute(delete(model).where(model.user_id == user_id))
    await session.execute(delete(EnrolmentLink).where(EnrolmentLink.user_id == user_id))
    token = sessions.new_token()
    expires_at = datetime.now(UTC) + (RESET_TTL if joined else INVITE_TTL)
    session.add(
        EnrolmentLink(user_id=user_id, token_hash=sessions.hash_token(token), expires_at=expires_at)
    )
    await sessions.record(
        session,
        "enrolment_link",
        client=client,
        user_id=user_id,
        detail="passkeys and devices removed" if reset else "",
    )
    # After "#", which a browser never sends to a server: it stays out of logs.
    return f"{get_settings().public_origin}/enrol#{token}", expires_at

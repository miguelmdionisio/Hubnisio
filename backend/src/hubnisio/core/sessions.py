"""Sessions, challenges, rate limits and the audit log behind passkey login (M5 S1).

A session is a random token in a cookie; Postgres keeps only its SHA-256. It ends when unused
for `session_idle_days`, and in any case after `session_max_days`.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from hubnisio.core.models import AuditEvent, AuthChallenge, LoginSession, PushSubscription
from hubnisio.core.settings import get_settings

# `__Host-` makes the browser insist on Secure, Path=/ and no Domain, so no other machine on the
# tailnet can plant or read it.
COOKIE = "__Host-hubnisio_session"

# How recently the passkey must have been used for passkey changes, bank links and deleting
# accounts.
REAUTH_WINDOW = timedelta(minutes=5)
REAUTH_HEADER = "X-Hubnisio-Reauth"
# A session's last use is written at most this often.
TOUCH_EVERY = timedelta(minutes=1)
CHALLENGE_TTL = timedelta(minutes=5)

# Failed sign-ins and enrolments in a window before more are refused: from one client, and in all.
FAILURE_WINDOW = timedelta(minutes=15)
FAILURES_PER_CLIENT = 10
FAILURES_IN_ALL = 100
# Challenges waiting at once: from one client, and in all.
CHALLENGES_PER_CLIENT = 30
CHALLENGES_IN_ALL = 200

FAILED = "login_failed"


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def client_of(request: Request) -> str:
    return (request.client.host if request.client else "unknown")[:64]


def device_of(request: Request) -> str:
    """A short name for the signed-in device, from its User-Agent: "Safari on iPhone"."""
    agent = request.headers.get("user-agent", "")
    systems = ("iPhone", "iPad", "Android", "Windows", "Mac OS", "Linux")
    system = next((name for name in systems if name in agent), None)
    browsers = (("Edg", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari"))
    browser = next((name for mark, name in browsers if mark in agent), None)
    if system == "Mac OS":
        system = "Mac"
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or "Unknown device"


async def record(
    session: AsyncSession,
    event: str,
    *,
    client: str,
    user_id: uuid.UUID | None = None,
    detail: str = "",
) -> None:
    session.add(AuditEvent(event=event, client=client, user_id=user_id, detail=detail[:100]))


async def refuse_if_limited(session: AsyncSession, client: str) -> None:
    since = datetime.now(UTC) - FAILURE_WINDOW
    failures = select(func.count()).select_from(AuditEvent)
    failures = failures.where(AuditEvent.event == FAILED, AuditEvent.at > since)
    if (await session.scalar(failures.where(AuditEvent.client == client)) or 0) >= (
        FAILURES_PER_CLIENT
    ) or (await session.scalar(failures) or 0) >= FAILURES_IN_ALL:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Wait a while and try again."
        )


async def new_challenge(
    session: AsyncSession,
    *,
    purpose: str,
    challenge: bytes,
    client: str,
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    now = datetime.now(UTC)
    await session.execute(delete(AuthChallenge).where(AuthChallenge.expires_at <= now))
    waiting = select(func.count()).select_from(AuthChallenge)
    if (await session.scalar(waiting.where(AuthChallenge.client == client)) or 0) >= (
        CHALLENGES_PER_CLIENT
    ) or (await session.scalar(waiting) or 0) >= CHALLENGES_IN_ALL:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Wait a while and try again."
        )
    row = AuthChallenge(
        purpose=purpose,
        challenge=challenge,
        client=client,
        user_id=user_id,
        expires_at=now + CHALLENGE_TTL,
    )
    session.add(row)
    await session.flush()
    return row.id


async def take_challenge(
    session: AsyncSession,
    challenge_id: uuid.UUID,
    *,
    purpose: str,
    user_id: uuid.UUID | None = None,
) -> bytes | None:
    """The challenge, deleted so it can't be answered twice. None: unknown, used, expired, or
    for another purpose or member."""
    return await session.scalar(
        delete(AuthChallenge)
        .where(
            AuthChallenge.id == challenge_id,
            AuthChallenge.purpose == purpose,
            AuthChallenge.user_id.is_not_distinct_from(user_id),
            AuthChallenge.expires_at > datetime.now(UTC),
        )
        .returning(AuthChallenge.challenge)
    )


async def start_session(
    session: AsyncSession,
    request: Request,
    response: Response,
    *,
    user_id: uuid.UUID,
    passkey_id: uuid.UUID,
) -> LoginSession:
    """A new session and its cookie. The browser's earlier one, if any, ends: a token set
    before sign-in is never carried into the session."""
    now = datetime.now(UTC)
    token = new_token()
    lifetime = timedelta(days=get_settings().session_max_days)
    row = LoginSession(
        user_id=user_id,
        passkey_id=passkey_id,
        token_hash=hash_token(token),
        device=device_of(request),
        last_seen_at=now,
        expires_at=now + lifetime,
        verified_at=now,
    )
    session.add(row)
    await session.flush()
    earlier = request.cookies.get(COOKIE)
    if earlier:
        # Signing in again on the same device keeps its alerts.
        old = select(LoginSession.id).where(
            LoginSession.token_hash == hash_token(earlier), LoginSession.user_id == user_id
        )
        await session.execute(
            update(PushSubscription)
            .where(PushSubscription.session_id.in_(old))
            .values(session_id=row.id)
        )
        await session.execute(
            delete(LoginSession).where(LoginSession.token_hash == hash_token(earlier))
        )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return row


async def current_session(session: AsyncSession, request: Request) -> LoginSession | None:
    """The live session the request's cookie names, its last use noted (and committed)."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = await session.scalar(
        select(LoginSession).where(LoginSession.token_hash == hash_token(token))
    )
    if row is None:
        return None
    now = datetime.now(UTC)
    idle = timedelta(days=get_settings().session_idle_days)
    if row.expires_at <= now or row.last_seen_at + idle <= now:
        await session.delete(row)
        await session.commit()
        return None
    if now - row.last_seen_at >= TOUCH_EVERY:
        row.last_seen_at = now
        await session.commit()
    return row


async def forget_devices(session: AsyncSession, *where: ColumnElement[bool]) -> None:
    """End the sessions matching `where`, and the push alerts turned on from them: a device
    signed out stops hearing about the hub."""
    ids = select(LoginSession.id).where(*where)
    await session.execute(delete(PushSubscription).where(PushSubscription.session_id.in_(ids)))
    await session.execute(delete(LoginSession).where(*where))


async def end_session(session: AsyncSession, request: Request) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        await forget_devices(session, LoginSession.token_hash == hash_token(token))


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")

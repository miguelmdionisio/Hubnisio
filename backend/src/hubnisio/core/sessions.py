"""Sessions, challenges, rate limits and the audit log behind passkey login (M5 S1).

A session is a random token in a cookie; Postgres keeps only its SHA-256. It ends when unused
for `session_idle_days`, and in any case after `session_max_days`.
"""

import hashlib
import ipaddress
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

# Limits are per visitor, or per member once signed in, and never for the whole hub: on a public
# address, a stranger could use those up and lock everybody out.
# Failures in a window before more attempts are refused.
FAILURE_WINDOW = timedelta(minutes=15)
FAILURES_PER_CLIENT = 10
# Challenges waiting at once.
CHALLENGES_PER_CLIENT = 30
# Sign-ins waiting from everybody. Past this the oldest go, so a flood can't fill the table.
SIGN_INS_KEPT = 5000

FAILED = "login_failed"  # by a visitor: counted by address
MEMBER_FAILED = "confirm_failed"  # by somebody signed in: counted by member


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def client_of(request: Request) -> str:
    """The visitor's address, as limits count it. An internet IPv6 one is its /64 network: a
    home or a phone has all of those addresses, and could use a new one for each attempt."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host[:64]
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        # Not for private ones: a whole tailnet shares a /64.
        if address.is_global:
            return str(ipaddress.ip_network((address.packed, 64), strict=False))
    return str(address)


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


def _too_many() -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Wait a while and try again."
    )


async def refuse_if_limited(
    session: AsyncSession, client: str, *, member: uuid.UUID | None = None
) -> None:
    """`member`: who is signed in, if anybody. Only their own failures count then, not those of
    a stranger behind the same address."""
    whose = (
        (AuditEvent.event == FAILED, AuditEvent.client == client)
        if member is None
        else (AuditEvent.event == MEMBER_FAILED, AuditEvent.user_id == member)
    )
    failures = await session.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(*whose, AuditEvent.at > datetime.now(UTC) - FAILURE_WINDOW)
    )
    if (failures or 0) >= FAILURES_PER_CLIENT:
        raise _too_many()


async def new_challenge(
    session: AsyncSession,
    *,
    purpose: str,
    challenge: bytes,
    client: str,
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """`user_id`: whose ceremony it is, when known. Their waiting ones are counted by member."""
    now = datetime.now(UTC)
    expired = select(AuthChallenge.id).where(AuthChallenge.expires_at <= now)
    kept = (
        select(AuthChallenge.id)
        .where(AuthChallenge.purpose == "login")
        .order_by(AuthChallenge.expires_at.desc())
        .offset(SIGN_INS_KEPT - 1)
    )
    for ids in (expired, kept):
        # Skipping what another request is deleting: many at once would block each other.
        await session.execute(
            delete(AuthChallenge).where(AuthChallenge.id.in_(ids.with_for_update(skip_locked=True)))
        )
    whose = (
        (AuthChallenge.user_id.is_(None), AuthChallenge.client == client)
        if user_id is None
        else (AuthChallenge.user_id == user_id,)
    )
    waiting = await session.scalar(select(func.count()).select_from(AuthChallenge).where(*whose))
    if (waiting or 0) >= CHALLENGES_PER_CLIENT:
        raise _too_many()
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

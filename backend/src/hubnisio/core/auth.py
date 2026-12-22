"""Who a request acts for (ADR-0004, ADR-0005).

A request acts for the member whose session its cookie names (passkey login, M5). In
`development` only, a request without a session acts as the development user named by
HUBNISIO_DEV_USER_EMAIL, so the stack on the PC works without signing in. Every other part of
the app depends on the `Principal` returned here.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import sessions
from hubnisio.core.db import get_session
from hubnisio.core.models import HouseholdMember, HouseholdRole, LoginSession, User
from hubnisio.core.settings import Settings, get_settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    household_id: uuid.UUID
    role: HouseholdRole


async def household_principals(session: AsyncSession) -> list[Principal]:
    """Every member of every household, as the principal they act as: for background work that
    runs for each member (push alerts), with the same visibility as their own requests."""
    rows = await session.execute(
        select(HouseholdMember.user_id, HouseholdMember.household_id, HouseholdMember.role)
    )
    return [Principal(user_id=r.user_id, household_id=r.household_id, role=r.role) for r in rows]


def check_auth_config(settings: Settings) -> None:
    """Called at startup. Outside development there is no development user, and the hub's own
    origin must be https (plain http only on this machine)."""
    origin = urlsplit(settings.public_origin)
    if (
        origin.scheme not in ("http", "https")
        or not origin.hostname
        or settings.public_origin != f"{origin.scheme}://{origin.netloc}"
    ):
        raise RuntimeError(
            "HUBNISIO_PUBLIC_ORIGIN must be the hub's address, such as https://hub.example.ts.net,"
            " with no path or trailing slash."
        )
    if settings.environment == "development":
        return
    if settings.dev_user_email:
        raise RuntimeError(
            "HUBNISIO_DEV_USER_EMAIL skips login, so it only works with "
            f"HUBNISIO_ENVIRONMENT=development (got {settings.environment!r}). Unset it."
        )
    if origin.scheme != "https" and origin.hostname not in LOCAL_HOSTS:
        raise RuntimeError("HUBNISIO_PUBLIC_ORIGIN must use https outside this machine.")


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first.")


async def principal_of(session: AsyncSession, user_id: uuid.UUID) -> Principal | None:
    row = (
        await session.execute(
            select(
                HouseholdMember.user_id, HouseholdMember.household_id, HouseholdMember.role
            ).where(HouseholdMember.user_id == user_id)
        )
    ).one_or_none()
    if row is None:
        return None
    return Principal(user_id=row.user_id, household_id=row.household_id, role=row.role)


async def _development_principal(session: AsyncSession, email: str) -> Principal:
    row = (
        await session.execute(
            select(HouseholdMember.user_id, HouseholdMember.household_id, HouseholdMember.role)
            .join(User, User.id == HouseholdMember.user_id)
            .where(User.email == email.lower())
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The development user doesn't exist yet: run `python -m hubnisio.cli bootstrap`.",
        )
    return Principal(user_id=row.user_id, household_id=row.household_id, role=row.role)


async def get_login_session(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> LoginSession | None:
    """FastAPI dependency: the request's live session, if it has one."""
    return await sessions.current_session(session, request)


async def get_principal(
    session: Annotated[AsyncSession, Depends(get_session)],
    login: Annotated[LoginSession | None, Depends(get_login_session)],
) -> Principal:
    """FastAPI dependency: the user and household the request acts for, or 401."""
    if login is not None:
        principal = await principal_of(session, login.user_id)
        if principal is None:
            raise _unauthorized()
        return principal
    settings = get_settings()
    if settings.environment == "development" and settings.dev_user_email:
        return await _development_principal(session, settings.dev_user_email)
    raise _unauthorized()


async def require_recent_passkey(
    login: Annotated[LoginSession | None, Depends(get_login_session)],
    _principal: Annotated[Principal, Depends(get_principal)],
) -> None:
    """For sensitive actions: the passkey must have been used on this device just now. The
    development user has no passkey to ask for."""
    if login is None:
        return
    if datetime.now(UTC) - login.verified_at > sessions.REAUTH_WINDOW:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Confirm it's you with your passkey.",
            headers={sessions.REAUTH_HEADER: "required"},
        )

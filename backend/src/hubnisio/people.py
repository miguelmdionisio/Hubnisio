"""The people on this hub (ADR-0011), for its administrator: add one, make them a link to sign
in with, remove one. It shows who they are and when they last signed in, never their data."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import sessions
from hubnisio.core.auth import Principal, get_principal, require_recent_passkey
from hubnisio.core.auth_api import announce
from hubnisio.core.db import get_session
from hubnisio.core.enrolment import SIGNED_IN, make_link
from hubnisio.core.models import AuditEvent, EnrolmentLink, User
from hubnisio.finance.defaults import seed_user
from hubnisio.finance.leaving import close_bank_access, forget_person

DbSession = Annotated[AsyncSession, Depends(get_session)]
CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
Recent = [Depends(require_recent_passkey)]


async def require_admin(principal: CurrentPrincipal) -> None:
    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the hub's administrator can do this.")


router = APIRouter(prefix="/people", tags=["people"], dependencies=[Depends(require_admin)])


class PersonOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    is_admin: bool
    is_you: bool
    last_sign_in: datetime | None  # null: they never signed in
    link_expires_at: datetime | None  # an unused link's


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=320, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")


class LinkIn(BaseModel):
    # Their old passkeys and devices stop working: for a lost or stolen device.
    reset: bool = False


class LinkOut(BaseModel):
    """Shown once: the hub keeps only a hash of it."""

    url: str
    expires_at: datetime


async def add_person(session: AsyncSession, email: str, name: str, *, is_admin: bool) -> User:
    """A new user with the default categories and rules. The caller commits."""
    user = User(email=email.strip().lower(), display_name=name.strip(), is_admin=is_admin)
    session.add(user)
    await session.flush()
    await seed_user(session, user.id)
    return user


@router.get("", operation_id="listPeople")
async def list_people(session: DbSession, principal: CurrentPrincipal) -> list[PersonOut]:
    signed_in = (
        select(AuditEvent.user_id, func.max(AuditEvent.at).label("at"))
        .where(SIGNED_IN)
        .group_by(AuditEvent.user_id)
        .subquery()
    )
    rows = await session.execute(
        select(User, signed_in.c.at, EnrolmentLink.expires_at)
        .outerjoin(signed_in, signed_in.c.user_id == User.id)
        .outerjoin(
            EnrolmentLink,
            (EnrolmentLink.user_id == User.id) & (EnrolmentLink.expires_at > func.now()),
        )
        .order_by(User.created_at, User.id)
    )
    return [
        PersonOut(
            id=user.id,
            name=user.display_name,
            email=user.email,
            is_admin=user.is_admin,
            is_you=user.id == principal.user_id,
            last_sign_in=at,
            link_expires_at=expires_at,
        )
        for user, at, expires_at in rows
    ]


@router.post("", operation_id="addPerson", status_code=status.HTTP_201_CREATED, dependencies=Recent)
async def add(
    body: PersonIn, request: Request, session: DbSession, principal: CurrentPrincipal
) -> LinkOut:
    """Add somebody, and make the link they sign in with the first time."""
    if not body.name.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A name is needed.")
    try:
        user = await add_person(session, body.email, body.name, is_admin=False)
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Somebody here has that email already."
        ) from exc
    client = sessions.client_of(request)
    await sessions.record(
        session, "person_added", client=client, user_id=principal.user_id, detail=str(user.id)
    )
    url, expires_at = await make_link(session, user.id, reset=False, client=client)
    await session.commit()
    return LinkOut(url=url, expires_at=expires_at)


@router.post("/{user_id}/link", operation_id="makePersonLink", dependencies=Recent)
async def new_link(
    user_id: uuid.UUID,
    body: LinkIn,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    background: BackgroundTasks,
) -> LinkOut:
    """A new link, replacing an unused one. Whoever opens it gets in as them, so their devices
    are told."""
    user = await _other(session, principal, user_id)
    url, expires_at = await make_link(
        session, user.id, reset=body.reset, client=sessions.client_of(request)
    )
    await session.commit()
    background.add_task(
        announce, user.id, "New sign-in link", "The administrator made a link into your hub."
    )
    return LinkOut(url=url, expires_at=expires_at)


@router.delete(
    "/{user_id}",
    operation_id="removePerson",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def remove(
    user_id: uuid.UUID, request: Request, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """Remove somebody and delete all their data. Accounts they share stay with the other
    owner. Backups keep it until they expire."""
    user = await _other(session, principal, user_id)
    await close_bank_access(session, user.id)
    await forget_person(session, user.id)
    await session.delete(await session.get_one(User, user_id))
    await sessions.record(
        session,
        "person_removed",
        client=sessions.client_of(request),
        user_id=principal.user_id,
        detail=str(user_id),
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _other(session: AsyncSession, principal: Principal, user_id: uuid.UUID) -> User:
    """Anybody but the administrator asking: they'd lock themselves out."""
    if user_id == principal.user_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That's you. Your passkeys are under Security."
        )
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such person.")
    return user

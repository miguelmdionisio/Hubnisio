"""Passkey login (M5 S1): sign in, sign out, enrol, and the member's passkeys and devices.

Only sign-in and enrolment are public (`public_router`). Every ceremony asks the authenticator
to verify the person (Face ID, fingerprint or PIN), and each challenge is answered once.
"""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from hubnisio.core import push, sessions
from hubnisio.core.auth import (
    Principal,
    get_login_session,
    get_principal,
    require_recent_passkey,
)
from hubnisio.core.db import get_session, get_sessionmaker
from hubnisio.core.models import EnrolmentLink, LoginSession, Passkey, User
from hubnisio.core.settings import get_settings

logger = logging.getLogger(__name__)

RP_NAME = "Hubnisio"

public_router = APIRouter(prefix="/auth", tags=["auth"])
router = APIRouter(prefix="/auth", tags=["auth"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
CurrentLogin = Annotated[LoginSession | None, Depends(get_login_session)]
Recent = [Depends(require_recent_passkey)]


class Ceremony(BaseModel):
    """What the browser needs for `navigator.credentials`, and the challenge's ID."""

    challenge_id: uuid.UUID
    # PublicKeyCredential{Creation,Request}OptionsJSON.
    options: dict[str, Any]


class Answer(BaseModel):
    challenge_id: uuid.UUID
    # The browser's PublicKeyCredential as JSON.
    credential: dict[str, Any]


class EnrolStart(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class EnrolFinish(Answer):
    token: str = Field(min_length=1, max_length=200)


class Me(BaseModel):
    name: str
    email: str
    # False for the development user, who has no session to sign out of.
    signed_in: bool
    is_admin: bool


class PasskeyOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None


class DeviceOut(BaseModel):
    id: uuid.UUID
    device: str
    created_at: datetime
    last_seen_at: datetime
    current: bool


def _rp_id() -> str:
    return urlsplit(get_settings().public_origin).hostname or "localhost"


def _options(options: Any, challenge_id: uuid.UUID) -> Ceremony:
    return Ceremony(challenge_id=challenge_id, options=json.loads(options_to_json(options)))


async def announce(user_id: uuid.UUID, title: str, body: str) -> None:
    """Tell the member's devices about a new sign-in or passkey, whatever the hour."""
    try:
        async with get_sessionmaker()() as session:
            await push.send(
                session, user_id, push.Message(title=title, body=body, url="/settings/security")
            )
            await session.commit()
    except Exception:
        logger.warning("Couldn't send a security alert.", exc_info=True)


async def _failed(
    session: AsyncSession,
    client: str,
    detail: str,
    user_id: uuid.UUID | None = None,
    *,
    member: uuid.UUID | None = None,
) -> HTTPException:
    """Record a failed attempt (committed: the request fails after this). `member`: who was
    signed in when it failed, as in `sessions.refuse_if_limited`."""
    event = sessions.FAILED if member is None else sessions.MEMBER_FAILED
    await sessions.record(session, event, client=client, user_id=member or user_id, detail=detail)
    await session.commit()
    return HTTPException(status.HTTP_400_BAD_REQUEST, "That didn't work. Try again.")


# Sign in and out


@public_router.post("/login/options", operation_id="getLoginOptions")
async def login_options(request: Request, session: DbSession) -> Ceremony:
    client = sessions.client_of(request)
    await sessions.refuse_if_limited(session, client)
    options = generate_authentication_options(
        rp_id=_rp_id(), user_verification=UserVerificationRequirement.REQUIRED
    )
    challenge_id = await sessions.new_challenge(
        session, purpose="login", challenge=options.challenge, client=client
    )
    await session.commit()
    return _options(options, challenge_id)


async def _verify_assertion(
    session: AsyncSession,
    client: str,
    answer: Answer,
    challenge: bytes | None,
    *,
    member: uuid.UUID | None = None,
) -> Passkey:
    """The passkey that signed the answer to `challenge`, its counter noted."""
    if challenge is None:
        raise await _failed(session, client, "unknown challenge", member=member)
    try:
        credential_id = base64url_to_bytes(str(answer.credential["rawId"]))
    except (KeyError, ValueError) as exc:
        raise await _failed(session, client, "malformed answer", member=member) from exc
    passkey = await session.scalar(select(Passkey).where(Passkey.credential_id == credential_id))
    if passkey is None:
        raise await _failed(session, client, "unknown passkey", member=member)
    try:
        verified = verify_authentication_response(
            credential=answer.credential,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(),
            expected_origin=get_settings().public_origin,
            credential_public_key=passkey.public_key,
            credential_current_sign_count=passkey.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError) as exc:
        raise await _failed(
            session, client, "rejected passkey", passkey.user_id, member=member
        ) from exc
    passkey.sign_count = verified.new_sign_count
    passkey.last_used_at = datetime.now(UTC)
    return passkey


@public_router.post(
    "/login/verify", operation_id="verifyLogin", status_code=status.HTTP_204_NO_CONTENT
)
async def login_verify(
    body: Answer,
    request: Request,
    response: Response,
    session: DbSession,
    background: BackgroundTasks,
) -> None:
    client = sessions.client_of(request)
    await sessions.refuse_if_limited(session, client)
    challenge = await sessions.take_challenge(session, body.challenge_id, purpose="login")
    passkey = await _verify_assertion(session, client, body, challenge)
    login = await sessions.start_session(
        session, request, response, user_id=passkey.user_id, passkey_id=passkey.id
    )
    await sessions.record(
        session, "login", client=client, user_id=passkey.user_id, detail=login.device
    )
    await session.commit()
    background.add_task(announce, passkey.user_id, "New sign-in", f"Signed in: {login.device}.")


@router.post("/logout", operation_id="logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, response: Response, session: DbSession, principal: CurrentPrincipal
) -> None:
    await sessions.end_session(session, request)
    await sessions.record(
        session, "logout", client=sessions.client_of(request), user_id=principal.user_id
    )
    await session.commit()
    sessions.clear_cookie(response)


@router.get("/me", operation_id="getMe")
async def me(session: DbSession, principal: CurrentPrincipal, login: CurrentLogin) -> Me:
    user = await session.get_one(User, principal.user_id)
    return Me(
        name=user.display_name,
        email=user.email,
        signed_in=login is not None,
        is_admin=user.is_admin,
    )


# Confirming it's you again


@router.post("/reauth/options", operation_id="getReauthOptions")
async def reauth_options(
    request: Request, session: DbSession, principal: CurrentPrincipal
) -> Ceremony:
    client = sessions.client_of(request)
    await sessions.refuse_if_limited(session, client, member=principal.user_id)
    options = generate_authentication_options(
        rp_id=_rp_id(),
        allow_credentials=await _descriptors(session, principal.user_id),
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = await sessions.new_challenge(
        session,
        purpose="reauth",
        challenge=options.challenge,
        client=client,
        user_id=principal.user_id,
    )
    await session.commit()
    return _options(options, challenge_id)


@router.post("/reauth/verify", operation_id="verifyReauth", status_code=status.HTTP_204_NO_CONTENT)
async def reauth_verify(
    body: Answer,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    login: CurrentLogin,
) -> None:
    client = sessions.client_of(request)
    await sessions.refuse_if_limited(session, client, member=principal.user_id)
    if login is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no signed-in device to confirm.")
    challenge = await sessions.take_challenge(
        session, body.challenge_id, purpose="reauth", user_id=principal.user_id
    )
    member = principal.user_id
    passkey = await _verify_assertion(session, client, body, challenge, member=member)
    if passkey.user_id != member:
        raise await _failed(session, client, "another member's passkey", member=member)
    login.verified_at = datetime.now(UTC)
    login.passkey_id = passkey.id
    session.add(login)
    await session.commit()


# Adding a passkey


async def _descriptors(
    session: AsyncSession, user_id: uuid.UUID
) -> list[PublicKeyCredentialDescriptor]:
    ids = await session.scalars(select(Passkey.credential_id).where(Passkey.user_id == user_id))
    return [PublicKeyCredentialDescriptor(id=credential_id) for credential_id in ids]


async def _registration(
    session: AsyncSession, client: str, user: User, *, purpose: str
) -> Ceremony:
    options = generate_registration_options(
        rp_id=_rp_id(),
        rp_name=RP_NAME,
        user_id=user.id.bytes,
        user_name=user.email,
        user_display_name=user.display_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=await _descriptors(session, user.id),
    )
    challenge_id = await sessions.new_challenge(
        session, purpose=purpose, challenge=options.challenge, client=client, user_id=user.id
    )
    return _options(options, challenge_id)


async def _register(
    session: AsyncSession,
    request: Request,
    user_id: uuid.UUID,
    answer: Answer,
    *,
    purpose: str,
) -> Passkey:
    client = sessions.client_of(request)
    # Adding a passkey takes a session; enrolling is a visitor's.
    member = user_id if purpose == "add" else None
    challenge = await sessions.take_challenge(
        session, answer.challenge_id, purpose=purpose, user_id=user_id
    )
    if challenge is None:
        raise await _failed(session, client, "unknown challenge", user_id, member=member)
    try:
        verified = verify_registration_response(
            credential=answer.credential,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(),
            expected_origin=get_settings().public_origin,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError) as exc:
        raise await _failed(
            session, client, "rejected registration", user_id, member=member
        ) from exc
    taken = select(Passkey.id).where(Passkey.credential_id == verified.credential_id)
    if await session.scalar(taken) is not None:
        raise await _failed(session, client, "passkey already registered", user_id, member=member)
    passkey = Passkey(
        user_id=user_id,
        credential_id=verified.credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        name=sessions.device_of(request),
    )
    session.add(passkey)
    await session.flush()
    await sessions.record(
        session, "passkey_added", client=client, user_id=user_id, detail=passkey.name
    )
    return passkey


async def _live_link(session: AsyncSession, client: str, token: str) -> EnrolmentLink:
    await sessions.refuse_if_limited(session, client)
    link = await session.scalar(
        select(EnrolmentLink)
        .where(
            EnrolmentLink.token_hash == sessions.hash_token(token),
            EnrolmentLink.expires_at > datetime.now(UTC),
        )
        # Two answers to one link: the second waits, then finds it gone.
        .with_for_update()
    )
    if link is None:
        await _failed(session, client, "bad enrolment link")
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This link was used or has expired. Ask for a new one."
        )
    return link


@public_router.post("/enrol/options", operation_id="getEnrolOptions")
async def enrol_options(body: EnrolStart, request: Request, session: DbSession) -> Ceremony:
    client = sessions.client_of(request)
    link = await _live_link(session, client, body.token)
    user = await session.get_one(User, link.user_id)
    ceremony = await _registration(session, client, user, purpose="enrol")
    await session.commit()
    return ceremony


@public_router.post(
    "/enrol/verify", operation_id="verifyEnrol", status_code=status.HTTP_204_NO_CONTENT
)
async def enrol_verify(
    body: EnrolFinish,
    request: Request,
    response: Response,
    session: DbSession,
    background: BackgroundTasks,
) -> None:
    """Add the passkey, use up the link and sign this device in."""
    client = sessions.client_of(request)
    link = await _live_link(session, client, body.token)
    user_id = link.user_id
    passkey = await _register(session, request, user_id, body, purpose="enrol")
    await session.delete(link)
    await sessions.start_session(session, request, response, user_id=user_id, passkey_id=passkey.id)
    await session.commit()
    background.add_task(announce, user_id, "New passkey", f"Added on {passkey.name}.")


@router.post("/passkeys/options", operation_id="getPasskeyOptions", dependencies=Recent)
async def passkey_options(
    request: Request, session: DbSession, principal: CurrentPrincipal
) -> Ceremony:
    user = await session.get_one(User, principal.user_id)
    ceremony = await _registration(session, sessions.client_of(request), user, purpose="add")
    await session.commit()
    return ceremony


@router.post(
    "/passkeys",
    operation_id="addPasskey",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def add_passkey(
    body: Answer,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    background: BackgroundTasks,
) -> None:
    passkey = await _register(session, request, principal.user_id, body, purpose="add")
    await session.commit()
    background.add_task(announce, principal.user_id, "New passkey", f"Added on {passkey.name}.")


# The member's passkeys and signed-in devices


@router.get("/passkeys", operation_id="listPasskeys")
async def list_passkeys(session: DbSession, principal: CurrentPrincipal) -> list[PasskeyOut]:
    rows = await session.scalars(
        select(Passkey).where(Passkey.user_id == principal.user_id).order_by(Passkey.id)
    )
    return [
        PasskeyOut(
            id=row.id, name=row.name, created_at=row.created_at, last_used_at=row.last_used_at
        )
        for row in rows
    ]


@router.delete(
    "/passkeys/{passkey_id}",
    operation_id="removePasskey",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def remove_passkey(
    passkey_id: uuid.UUID, request: Request, session: DbSession, principal: CurrentPrincipal
) -> None:
    """Remove a passkey and sign out the devices it signed in. The last one stays."""
    mine = Passkey.user_id == principal.user_id
    # Locked, so two removals at once can't take the last two.
    ids = list(await session.scalars(select(Passkey.id).where(mine).with_for_update()))
    if passkey_id not in ids:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such passkey.")
    if len(ids) == 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This is your only passkey. Add another before removing it."
        )
    await sessions.forget_devices(session, LoginSession.passkey_id == passkey_id)
    await session.execute(delete(Passkey).where(Passkey.id == passkey_id, mine))
    await sessions.record(
        session, "passkey_removed", client=sessions.client_of(request), user_id=principal.user_id
    )
    await session.commit()


@router.get("/sessions", operation_id="listDevices")
async def list_devices(
    session: DbSession, principal: CurrentPrincipal, login: CurrentLogin
) -> list[DeviceOut]:
    idle = timedelta(days=get_settings().session_idle_days)
    rows = await session.scalars(
        select(LoginSession)
        .where(
            LoginSession.user_id == principal.user_id,
            LoginSession.expires_at > func.now(),
            LoginSession.last_seen_at > datetime.now(UTC) - idle,
        )
        .order_by(LoginSession.last_seen_at.desc())
    )
    return [
        DeviceOut(
            id=row.id,
            device=row.device,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            current=login is not None and row.id == login.id,
        )
        for row in rows
    ]


@router.delete(
    "/sessions/{session_id}",
    operation_id="removeDevice",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def remove_device(
    session_id: uuid.UUID, request: Request, session: DbSession, principal: CurrentPrincipal
) -> None:
    theirs = (LoginSession.id == session_id, LoginSession.user_id == principal.user_id)
    removed = await session.scalar(select(LoginSession.device).where(*theirs))
    if removed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    await sessions.forget_devices(session, *theirs)
    await sessions.record(
        session,
        "device_removed",
        client=sessions.client_of(request),
        user_id=principal.user_id,
        detail=removed,
    )
    await session.commit()

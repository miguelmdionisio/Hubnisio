"""Linking a member's Garmin account (ADR-0009, ADR-0011): their personal API key, tried first
and then kept encrypted, bound to the connection's row."""

import re
from collections.abc import Callable
from datetime import date
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import sessions
from hubnisio.core.auth import Principal, get_principal, require_recent_passkey
from hubnisio.core.crypto import SecretBox, get_box
from hubnisio.core.db import get_session
from hubnisio.health import tasks
from hubnisio.health.models import Connection, ConnectionStatus, ProviderName
from hubnisio.health.providers.garmin.client import ApiKey, GarminClient
from hubnisio.health.providers.garmin.errors import GarminError, KeyRejected
from hubnisio.health.providers.garmin.normalize import normalize
from hubnisio.health.scoping import own_connection
from hubnisio.health.sync import HISTORY, SyncTrigger, key_context, today_in

router = APIRouter(prefix="/health", tags=["health"])

# What a header can carry.
API_KEY = re.compile(r"[\x21-\x7e]{1,2000}")

GarminFactory = Callable[[ApiKey], GarminClient]


def garmin_factory() -> GarminFactory:
    return GarminClient


class GarminIn(BaseModel):
    key: str
    # Garmin shows it when the key is made; its API doesn't say.
    key_expires_on: date


@router.put(
    "/connection",
    operation_id="linkGarmin",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_recent_passkey)],
)
async def link_garmin(
    body: GarminIn,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(get_principal)],
    box: Annotated[SecretBox, Depends(get_box)],
    client_for: Annotated[GarminFactory, Depends(garmin_factory)],
) -> None:
    """Link Garmin, or give the connection a new key, and sync it."""
    key = body.key.strip()
    if not API_KEY.fullmatch(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Paste the key alone, on one line.")
    if body.key_expires_on <= date.today():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The expiry date must be after today.")
    try:
        async with client_for(ApiKey(key)) as client:
            profile = await client.get_profile()
    except KeyRejected as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Garmin rejected the key. Check it, or make a new one."
        ) from exc
    except (GarminError, httpx.HTTPError) as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't read the profile at Garmin. Try again."
        ) from exc
    time_zone = normalize("profile", profile.raw, None).time_zone
    connection = await own_connection(session, principal)
    if connection is None:
        connection = Connection(
            user_id=principal.user_id,
            provider=ProviderName.GARMIN,
            backfill_from=today_in(time_zone) - HISTORY,
        )
        session.add(connection)
    connection.status = ConnectionStatus.ACTIVE
    await session.flush()
    connection.key_encrypted = box.encrypt(key, key_context(connection.id))
    connection.key_file = None
    connection.key_expires_on = body.key_expires_on
    connection.time_zone = time_zone or connection.time_zone
    await sessions.record(
        session,
        "key_saved",
        client=sessions.client_of(request),
        user_id=principal.user_id,
        detail="garmin",
    )
    await session.commit()
    await tasks.defer_sync(connection.id, trigger=SyncTrigger.INITIAL)

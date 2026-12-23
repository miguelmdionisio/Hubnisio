"""Saving a person's own Enable Banking and Trading 212 keys (ADR-0011). Each is tried at the
provider first and asks for the passkey. None is ever returned."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ValidationError

from hubnisio.core import sessions
from hubnisio.core.auth import require_recent_passkey
from hubnisio.core.crypto import SecretBox, get_box
from hubnisio.core.settings import get_settings
from hubnisio.finance import keys, linking, tasks
from hubnisio.finance.deps import CurrentPrincipal, DbSession
from hubnisio.finance.models import BankApp
from hubnisio.finance.providers.enable_banking.client import EnableBankingClient
from hubnisio.finance.providers.enable_banking.errors import EnableBankingError
from hubnisio.finance.providers.enable_banking.schemas import Application
from hubnisio.finance.providers.trading212.client import ApiKey, Trading212Client
from hubnisio.finance.providers.trading212.errors import (
    KeyRejected,
    MissingPermission,
    Trading212Error,
)
from hubnisio.finance.sync import SyncTrigger

router = APIRouter(prefix="/finance", tags=["finance"])

MAX_PEM = 20_000
# What a header can carry.
API_KEY = re.compile(r"[\x21-\x7e]{1,500}")

BankAppFactory = Callable[[str, str], EnableBankingClient]
BrokerFactory = Callable[[ApiKey], Trading212Client]


def bank_app_factory() -> BankAppFactory:
    return keys.bank_app_client


def broker_factory() -> BrokerFactory:
    return Trading212Client


Box = Annotated[SecretBox, Depends(get_box)]
Recent = [Depends(require_recent_passkey)]


class BankAppOut(BaseModel):
    app_id: str | None  # null: no key saved
    saved_at: datetime | None
    # Where the bank sends the browser back: the application has to allow it.
    redirect_url: str


class BankAppIn(BaseModel):
    app_id: str
    private_key: str  # the .pem file's text


class Trading212In(BaseModel):
    key: str
    secret: str


def _refused(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail)


def _unusable(application: Application) -> str | None:
    """Why banks couldn't be linked with this application, and what to do about it."""
    if application.environment.upper() != "PRODUCTION":
        return (
            "This application is a Sandbox one, which only has made-up banks. Register another "
            "with the Production environment."
        )
    redirect_url = get_settings().enable_banking_redirect_url
    if redirect_url not in application.redirect_urls:
        return (
            f"This application doesn't allow the hub's address. Add {redirect_url} to its "
            "redirect URLs at Enable Banking."
        )
    if not application.active:
        return (
            "This application isn't active yet. At Enable Banking, choose Activate by linking "
            "accounts and link yours."
        )
    return None


@router.get("/bank-app", operation_id="getBankApp")
async def get_bank_app(session: DbSession, principal: CurrentPrincipal) -> BankAppOut:
    app = await session.get(BankApp, principal.user_id)
    return BankAppOut(
        app_id=app.app_id if app else None,
        saved_at=app.saved_at if app else None,
        redirect_url=get_settings().enable_banking_redirect_url,
    )


@router.put(
    "/bank-app",
    operation_id="saveBankApp",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def save_bank_app(
    body: BankAppIn,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    box: Box,
    client_for: Annotated[BankAppFactory, Depends(bank_app_factory)],
) -> None:
    app_id = body.app_id.strip()
    if not keys.APP_ID.fullmatch(app_id):
        raise _refused("That isn't an application ID. It's the key file's name, without .pem.")
    if len(body.private_key) > MAX_PEM:
        raise _refused("That isn't a private key file (.pem).")
    try:
        async with client_for(app_id, body.private_key) as client:
            application = await client.get_application()
    except keys.BadKey as exc:
        raise _refused(str(exc)) from None
    except EnableBankingError as exc:
        if exc.status in (400, 401, 403):
            raise _refused(
                "Enable Banking refused this key. Check that the application is active and the "
                "ID is this key's."
            ) from exc
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't reach Enable Banking. Try again."
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't read Enable Banking's answer. Try again."
        ) from exc
    if problem := _unusable(application):
        raise _refused(problem)
    await keys.save_bank_app(session, box, principal.user_id, app_id, body.private_key)
    await sessions.record(
        session,
        "key_saved",
        client=sessions.client_of(request),
        user_id=principal.user_id,
        detail="enable_banking",
    )
    await session.commit()


@router.post(
    "/trading212",
    operation_id="linkTrading212",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=Recent,
)
async def link_trading212(
    body: Trading212In,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    box: Box,
    client_for: Annotated[BrokerFactory, Depends(broker_factory)],
) -> None:
    """Link the account the key reads, or give its connection a new key, and sync it."""
    key = ApiKey(body.key.strip(), body.secret.strip())
    if not API_KEY.fullmatch(key.key) or not API_KEY.fullmatch(key.secret):
        raise _refused("Paste the API key and the secret, each on its own.")
    try:
        async with client_for(key) as client:
            summary = await client.get_summary()
    except KeyRejected as exc:
        raise _refused(
            "Trading 212 rejected the key. Check both parts, and the IP addresses it's limited to."
        ) from exc
    except MissingPermission as exc:
        raise _refused("The key lacks the Account data permission.") from exc
    except (Trading212Error, httpx.HTTPError, ValidationError) as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't read the account at Trading 212. Try again."
        ) from exc
    connection, _ = await linking.link_trading212(session, box, principal, key=key, summary=summary)
    await sessions.record(
        session,
        "key_saved",
        client=sessions.client_of(request),
        user_id=principal.user_id,
        detail="trading212",
    )
    await session.commit()
    await tasks.defer_sync(connection.id, trigger=SyncTrigger.INITIAL)

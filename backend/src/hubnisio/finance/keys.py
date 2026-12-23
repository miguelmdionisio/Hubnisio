"""People's own keys to their banks and broker (ADR-0011): encrypted with `core.crypto`, each
bound to its row, and only ever read here, to make a client. Nothing returns or logs one."""

import json
import re
import uuid
from datetime import UTC, datetime

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.crypto import SecretBox, get_secret_box
from hubnisio.finance.models import BankApp, Connection, ConnectionStatus, ProviderName
from hubnisio.finance.providers.base import Provider
from hubnisio.finance.providers.enable_banking.client import EnableBankingClient
from hubnisio.finance.providers.trading212.client import ApiKey, Trading212Client

APP_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
MIN_KEY_BITS = 2048


class NoBankApp(Exception):
    """This person hasn't saved an Enable Banking key."""


class BadKey(Exception):
    """Not a key of the right kind. The message says why, never what was given."""


def bank_app_context(user_id: uuid.UUID, app_id: str) -> str:
    return f"finance.bank_apps:{user_id}:{app_id}"


def connection_key_context(connection_id: uuid.UUID) -> str:
    """Another context than the session ID's, so one can't stand in for the other."""
    return f"finance.connections.key:{connection_id}"


def bank_app_client(app_id: str, private_key: str) -> EnableBankingClient:
    return EnableBankingClient(app_id, _rsa_key(private_key))


def _rsa_key(pem: str) -> RSAPrivateKey:
    try:
        key = load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise BadKey("That isn't a private key file (.pem).") from exc
    if not isinstance(key, RSAPrivateKey) or key.key_size < MIN_KEY_BITS:
        raise BadKey("That isn't an Enable Banking key: it must be RSA, 2048 bits or more.")
    return key


async def bank_client(session: AsyncSession, user_id: uuid.UUID) -> EnableBankingClient:
    """A client signing as the person's own Enable Banking application."""
    app = await session.get(BankApp, user_id)
    if app is None:
        raise NoBankApp
    pem = get_secret_box().decrypt(app.key_encrypted, bank_app_context(user_id, app.app_id))
    return bank_app_client(app.app_id, pem)


async def save_bank_app(
    session: AsyncSession, box: SecretBox, user_id: uuid.UUID, app_id: str, private_key: str
) -> None:
    """Save or replace the person's application. A bank's consent belongs to the application
    that asked for it, so another application's have to be given again. The caller commits."""
    app = await session.get(BankApp, user_id, with_for_update=True)
    if app is not None and app.app_id != app_id:
        await session.execute(
            update(Connection)
            .where(
                Connection.user_id == user_id,
                Connection.provider == ProviderName.ENABLE_BANKING,
                Connection.status == ConnectionStatus.ACTIVE,
            )
            .values(status=ConnectionStatus.EXPIRED, session_id_encrypted=None)
        )
    if app is None:
        app = BankApp(user_id=user_id)
        session.add(app)
    app.app_id = app_id
    app.key_encrypted = box.encrypt(private_key, bank_app_context(user_id, app_id))
    app.saved_at = datetime.now(UTC)
    await session.flush()


def seal_api_key(box: SecretBox, connection_id: uuid.UUID, key: ApiKey) -> str:
    return box.encrypt(
        json.dumps({"key": key.key, "secret": key.secret}), connection_key_context(connection_id)
    )


async def open_client(session: AsyncSession, connection: Connection) -> Provider:
    """The client that syncs this connection, with its person's key."""
    match connection.provider:
        case ProviderName.ENABLE_BANKING:
            if connection.user_id is None:
                raise NoBankApp
            return await bank_client(session, connection.user_id)
        case ProviderName.TRADING212:
            if connection.key_encrypted is None:
                raise RuntimeError(f"Connection {connection.id} has no key.")
            opened = get_secret_box().decrypt(
                connection.key_encrypted, connection_key_context(connection.id)
            )
            return Trading212Client(ApiKey(**json.loads(opened)))


async def sealed(session: AsyncSession) -> list[tuple[str, str]]:
    """Every key stored here, with its context: for `cli check-secrets`."""
    apps = await session.scalars(select(BankApp))
    found = [(app.key_encrypted, bank_app_context(app.user_id, app.app_id)) for app in apps]
    connections = await session.execute(
        select(Connection.id, Connection.key_encrypted).where(Connection.key_encrypted.is_not(None))
    )
    return found + [(key or "", connection_key_context(id_)) for id_, key in connections]

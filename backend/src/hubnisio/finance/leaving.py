"""Removing a person's bank data (ADR-0011): everything that is theirs alone. Accounts they
shared stay, whole, with the other owner."""

import logging
import uuid

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.crypto import get_secret_box
from hubnisio.core.settings import get_settings
from hubnisio.finance.linking import session_id_context
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    Connection,
    ConnectionStatus,
    ProviderAccount,
    ProviderName,
    ProviderPayload,
    SyncRun,
)
from hubnisio.finance.providers.enable_banking.client import EnableBankingClient

logger = logging.getLogger(__name__)


async def close_bank_access(session: AsyncSession, user_id: uuid.UUID) -> None:
    """End the person's consents at their banks. One that can't be reached is only logged: the
    hub forgets its session either way, and the consent runs out by itself."""
    connections = await session.scalars(
        select(Connection).where(
            Connection.user_id == user_id,
            Connection.provider == ProviderName.ENABLE_BANKING,
            Connection.status == ConnectionStatus.ACTIVE,
            Connection.session_id_encrypted.is_not(None),
        )
    )
    for connection in connections:
        try:
            session_id = get_secret_box().decrypt(
                connection.session_id_encrypted or "", session_id_context(connection.id)
            )
            async with EnableBankingClient.from_settings(get_settings()) as client:
                await client.delete_session(session_id)
        except Exception as exc:
            logger.warning(
                "Couldn't end connection %s at the bank: %s.", connection.id, type(exc).__name__
            )


async def forget_person(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Delete the person's own accounts, with everything in them, and their connections. What
    they decided carries their `user_id`, and goes with their `core.users` row, which the caller
    deletes next."""
    mine = select(AccountOwner.account_id).where(AccountOwner.user_id == user_id)
    # Locked, so the other owner of a joint account can't leave meanwhile and strand it.
    await session.execute(
        select(Account.id).where(Account.id.in_(mine)).order_by(Account.id).with_for_update()
    )
    alone = (
        select(AccountOwner.account_id)
        .group_by(AccountOwner.account_id)
        .having(func.count() == 1, func.bool_and(AccountOwner.user_id == user_id))
    )
    await session.execute(delete(Account).where(Account.id.in_(alone)))

    connections = select(Connection.id).where(Connection.user_id == user_id)
    await session.execute(
        delete(ProviderAccount).where(ProviderAccount.connection_id.in_(connections))
    )
    # What a bank said when linking lists all their accounts.
    await session.execute(
        delete(ProviderPayload).where(
            ProviderPayload.connection_id.in_(connections), ProviderPayload.account_id.is_(None)
        )
    )
    # A joint account's raw replies stay, so it can still be rebuilt from them; the connection
    # they came through stays only as nobody's, with nothing of theirs on it.
    used = or_(
        exists().where(SyncRun.connection_id == Connection.id),
        exists().where(ProviderPayload.connection_id == Connection.id),
    )
    await session.execute(
        delete(Connection)
        .where(Connection.user_id == user_id, ~used)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Connection)
        .where(Connection.user_id == user_id)
        .values(
            user_id=None,
            status=ConnectionStatus.REVOKED,
            session_id_encrypted=None,
            auth_state_hash=None,
            valid_until=None,
            key_file=None,
        )
        .execution_options(synchronize_session=False)
    )
    session.expire_all()

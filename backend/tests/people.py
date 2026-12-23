"""Test users for the finance API tests (the `home` fixture is in conftest.py): two people, each
with the seeded categories. Two accounts are joint, owned by both, and one is the first's alone,
so every test also has another user's rows on the same transactions to leave out."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.auth import Principal, get_principal
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import User
from hubnisio.finance.categorize.run import run_all
from hubnisio.finance.defaults import seed_user
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    Category,
    Connection,
    ConnectionStatus,
    ProviderName,
    ProviderPayload,
    SyncRun,
    Transaction,
    TransactionStatus,
)
from hubnisio.main import app


@dataclass(frozen=True)
class Home:
    owner: Principal
    member: Principal
    shared: uuid.UUID  # account IDs; this one is joint
    savings: uuid.UUID  # joint too
    private: uuid.UUID  # the owner's only
    payload_id: uuid.UUID
    categories: dict[str, uuid.UUID]  # the owner's
    member_categories: dict[str, uuid.UUID]


async def make_home() -> Home:
    async with get_sessionmaker()() as session, session.begin():
        owner = User(
            email=f"o-{uuid.uuid4().hex[:8]}@example.com", display_name="Ana", is_admin=True
        )
        member = User(email=f"m-{uuid.uuid4().hex[:8]}@example.com", display_name="Rui")
        session.add_all([owner, member])
        await session.flush()
        for user in (owner, member):
            await seed_user(session, user.id)
        connection = Connection(
            user_id=owner.id,
            provider=ProviderName.ENABLE_BANKING,
            institution_name="BPI",
            institution_country="PT",
            status=ConnectionStatus.ACTIVE,
        )
        accounts = [
            Account(
                institution_name="BPI",
                currency="EUR",
                display_name=name,
            )
            for name in ("Conta", "Poupança", "Pessoal")
        ]
        session.add_all([connection, *accounts])
        await session.flush()
        session.add_all(
            AccountOwner(account_id=account.id, user_id=user.id)
            for account, user in (
                *((account, owner) for account in accounts),
                (accounts[0], member),
                (accounts[1], member),
            )
        )
        payload = ProviderPayload(
            connection_id=connection.id,
            kind="transactions",
            request={},
            response={},
        )
        session.add(payload)
        await session.flush()
        categories = await categories_of(session, owner.id)
        member_categories = await categories_of(session, member.id)
        result = Home(
            owner=Principal(owner.id, is_admin=True),
            member=Principal(member.id, is_admin=False),
            shared=accounts[0].id,
            savings=accounts[1].id,
            private=accounts[2].id,
            payload_id=payload.id,
            categories=categories,
            member_categories=member_categories,
        )
    return result


async def categories_of(session: AsyncSession, user_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = await session.execute(
        select(Category.name, Category.id).where(Category.user_id == user_id)
    )
    return {name: id_ for name, id_ in rows}


async def add(
    home: Home,
    amount: str,
    day: int,
    *,
    on: date | None = None,
    account: uuid.UUID | None = None,
    description: str | None = None,
    counterparty: str | None = None,
    currency: str = "EUR",
    status: TransactionStatus = TransactionStatus.BOOKED,
    bank_code: str | None = None,
) -> uuid.UUID:
    """A transaction on `day` of October 2026, or on `on`."""
    occurred_on = on or date(2026, 10, day)
    async with get_sessionmaker()() as session, session.begin():
        transaction = Transaction(
            account_id=account or home.shared,
            status=status,
            entry_reference=uuid.uuid4().hex if status == TransactionStatus.BOOKED else None,
            fingerprint=uuid.uuid4().hex,
            occurrence_index=0,
            amount=Decimal(amount),
            currency=currency,
            occurred_on=occurred_on,
            booking_date=occurred_on,
            description=description,
            counterparty_name=counterparty,
            bank_transaction_code={"code": bank_code} if bank_code else None,
            payload_id=home.payload_id,
        )
        session.add(transaction)
    return transaction.id


async def refresh(home: Home) -> None:
    async with get_sessionmaker()() as session, session.begin():
        for user in (home.owner, home.member):
            await run_all(session, user.user_id)


@asynccontextmanager
async def api(principal: Principal) -> AsyncIterator[httpx.AsyncClient]:
    app.dependency_overrides[get_principal] = lambda: principal
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_principal, None)


async def forget_nobodys_connections() -> None:
    """Delete what a removed person's connections left, with the accounts fetched through them:
    migration 0027 can't be undone while there are any, and the migration tests undo it."""
    async with get_sessionmaker()() as session, session.begin():
        nobodys = select(Connection.id).where(Connection.user_id.is_(None))
        payloads = select(ProviderPayload.account_id).where(
            ProviderPayload.connection_id.in_(nobodys), ProviderPayload.account_id.is_not(None)
        )
        await session.execute(delete(Account).where(Account.id.in_(payloads)))
        for model in (ProviderPayload, SyncRun):
            await session.execute(delete(model).where(model.connection_id.in_(nobodys)))
        await session.execute(delete(Connection).where(Connection.user_id.is_(None)))

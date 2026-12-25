"""People the user splits payments with, the splits, and what settles them (ADR-0012).

Everything here is the caller's own: `user_id` is on every query.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import NoReturn

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.auth import Principal
from hubnisio.finance import schemas
from hubnisio.finance.deps import CurrentPrincipal, DbSession
from hubnisio.finance.models import (
    AccountOwner,
    Category,
    CategoryKind,
    Person,
    Settlement,
    SettlementMethod,
    Split,
    SplitShare,
    Transaction,
    TransactionKind,
    TransactionStatus,
)
from hubnisio.finance.splits import Balance, CannotDivide, Wanted, balances, divide, history
from hubnisio.finance.transactions_api import load_transactions, visible_transaction

router = APIRouter(prefix="/finance", tags=["finance"])


@router.get("/splits", operation_id="getSplits")
async def get_splits(session: DbSession, principal: CurrentPrincipal) -> schemas.SplitsOverview:
    """Who owes the user, and whom the user owes."""
    found = await balances(session, principal.user_id)
    return schemas.SplitsOverview(
        net=sum((entry.amount for entry in found), Decimal()),
        owed_to_you=sum((entry.amount for entry in found if entry.amount > 0), Decimal()),
        you_owe=sum((-entry.amount for entry in found if entry.amount < 0), Decimal()),
        people=[_person_out(entry) for entry in found],
    )


@router.post("/splits/people", operation_id="addSplitPerson", status_code=status.HTTP_201_CREATED)
async def add_split_person(
    body: schemas.SplitPersonIn, session: DbSession, principal: CurrentPrincipal
) -> schemas.SplitPersonOut:
    person = Person(user_id=principal.user_id, name=await _free_name(session, principal, body.name))
    session.add(person)
    await session.commit()
    return _person_out(Balance(person))


@router.get("/splits/people/{person_id}", operation_id="getSplitPerson")
async def get_split_person(
    person_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> schemas.SplitPersonDetail:
    balance = await _balance(session, principal, person_id)
    return schemas.SplitPersonDetail(
        person=_person_out(balance),
        entries=[
            schemas.SplitEntryOut.model_validate(entry, from_attributes=True)
            for entry in await history(session, principal.user_id, person_id)
        ],
    )


@router.patch("/splits/people/{person_id}", operation_id="updateSplitPerson")
async def update_split_person(
    person_id: uuid.UUID,
    body: schemas.SplitPersonUpdate,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.SplitPersonOut:
    """Rename or archive. An archived person keeps their balance, but can't join new splits."""
    person = await _own_person(session, principal, person_id)
    if body.name is not None:
        person.name = await _free_name(session, principal, body.name, except_id=person.id)
    if body.archived is not None and body.archived != (person.archived_at is not None):
        person.archived_at = datetime.now(UTC) if body.archived else None
    await session.commit()
    return _person_out(await _balance(session, principal, person_id))


@router.delete(
    "/splits/people/{person_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteSplitPerson",
)
async def delete_split_person(
    person_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """Only without any history: past spending depends on it. Archive the others."""
    balance = await _balance(session, principal, person_id)
    if balance.entries:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You've split payments with them. Archive them instead."
        )
    await session.delete(balance.person)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/transactions/{transaction_id}/split", operation_id="splitTransaction")
async def split_transaction(
    transaction_id: uuid.UUID,
    body: schemas.SplitIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.TransactionOut:
    """Split a payment with other people, or change how it's split."""
    transaction = await visible_transaction(session, principal, transaction_id)
    await _check_can_split(session, principal, transaction)
    split = await session.scalar(
        select(Split).where(
            Split.user_id == principal.user_id, Split.transaction_id == transaction.id
        )
    )
    already = (
        set(
            await session.scalars(
                select(SplitShare.person_id).where(SplitShare.split_id == split.id)
            )
        )
        if split
        else set[uuid.UUID]()
    )
    ids = [share.person_id for share in body.shares]
    if len(set(ids)) != len(ids):
        _refuse("Each person is in a split once.")
    for person_id in ids:
        person = await _own_person(session, principal, person_id)
        if person.archived_at is not None and person_id not in already:
            _refuse(f"{person.name} is archived.")
    total = -transaction.amount
    try:
        amounts = divide(
            total,
            body.method,
            body.own_parts,
            [Wanted(share.person_id, share.amount, share.parts) for share in body.shares],
        )
    except CannotDivide as error:
        _refuse(str(error))

    (shown,) = await load_transactions(session, principal, [transaction.id])
    title = shown.counterparty.name if shown.counterparty else None
    if split is None:
        split = Split(user_id=principal.user_id, transaction_id=transaction.id)
    split.title = (title or shown.counterparty_name or shown.description or "Payment")[:200]
    split.on = transaction.occurred_on
    split.total, split.currency = total, transaction.currency
    split.method, split.own_parts = body.method, body.own_parts
    session.add(split)
    await session.flush()
    await session.execute(delete(SplitShare).where(SplitShare.split_id == split.id))
    session.add_all(
        SplitShare(split_id=split.id, person_id=share.person_id, amount=amount, parts=share.parts)
        for share, amount in zip(body.shares, amounts, strict=True)
    )
    await session.commit()
    (out,) = await load_transactions(session, principal, [transaction.id])
    return out


@router.delete(
    "/splits/{split_id}", status_code=status.HTTP_204_NO_CONTENT, operation_id="deleteSplit"
)
async def delete_split(
    split_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """The payment is all the user's again, and nobody owes anything on it. What they already
    settled stays, as credit."""
    split = await session.get(Split, split_id)
    if split is None or split.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such split.")
    await session.delete(split)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/splits/people/{person_id}/settlements",
    operation_id="addSettlement",
    status_code=status.HTTP_201_CREATED,
)
async def add_settlement(
    person_id: uuid.UUID,
    body: schemas.SettlementIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.SplitPersonOut:
    """Cash paid back, by them or by the user, or a debt written off."""
    balance = await _balance(session, principal, person_id)
    if body.amount == 0:
        _refuse("The amount can't be zero.")
    category_id = None
    if body.method is SettlementMethod.WRITE_OFF:
        if not 0 < body.amount <= balance.amount:
            _refuse("Only what they owe can be written off.")
        category_id = await _expense_category(session, principal, body.category_id)
    elif body.category_id is not None:
        _refuse("Only a write-off has a category.")
    session.add(
        Settlement(
            user_id=principal.user_id,
            person_id=person_id,
            method=body.method,
            amount=body.amount,
            on=body.on,
            category_id=category_id,
        )
    )
    await session.commit()
    return _person_out(await _balance(session, principal, person_id))


@router.delete(
    "/splits/settlements/{settlement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteSettlement",
)
async def delete_settlement(
    settlement_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    settlement = await session.get(Settlement, settlement_id)
    if settlement is None or settlement.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such settlement.")
    await session.delete(settlement)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Helpers


def _refuse(detail: str) -> NoReturn:
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def _person_out(balance: Balance) -> schemas.SplitPersonOut:
    return schemas.SplitPersonOut(
        id=balance.person.id,
        name=balance.person.name,
        archived=balance.person.archived_at is not None,
        balance=balance.amount,
        entries=balance.entries,
        unconverted=balance.unconverted,
    )


async def _own_person(session: AsyncSession, principal: Principal, person_id: uuid.UUID) -> Person:
    person = await session.get(Person, person_id)
    if person is None or person.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such person.")
    return person


async def _balance(session: AsyncSession, principal: Principal, person_id: uuid.UUID) -> Balance:
    found = await balances(session, principal.user_id, person_id)
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such person.")
    return found[0]


async def _free_name(
    session: AsyncSession, principal: Principal, name: str, except_id: uuid.UUID | None = None
) -> str:
    name = name.strip()
    if not name:
        _refuse("A person needs a name.")
    taken = await session.scalar(
        select(Person.id).where(
            Person.user_id == principal.user_id,
            func.lower(Person.name) == name.lower(),
            Person.id.is_distinct_from(except_id),
        )
    )
    if taken:
        raise HTTPException(status.HTTP_409_CONFLICT, f"There's already a {name}.")
    return name


async def _expense_category(
    session: AsyncSession, principal: Principal, category_id: uuid.UUID | None
) -> uuid.UUID:
    category = await session.get(Category, category_id) if category_id else None
    if (
        category is None
        or category.user_id != principal.user_id
        or category.archived_at is not None
        or category.kind is not CategoryKind.EXPENSE
    ):
        _refuse("A write-off needs one of your expense categories.")
    return category.id


async def _check_can_split(
    session: AsyncSession, principal: Principal, transaction: Transaction
) -> None:
    """Only a payment that is the user's own spending: a joint account's is already shared, and
    a transfer isn't spending."""
    if transaction.amount >= 0:
        _refuse("Only money out can be split.")
    if transaction.status is not TransactionStatus.BOOKED:
        _refuse("This payment is still pending.")
    owners = (
        await session.scalars(
            select(AccountOwner).where(AccountOwner.account_id == transaction.account_id)
        )
    ).all()
    if len(owners) != 1 or owners[0].is_pot:
        _refuse("Payments from a shared account can't be split.")
    (shown,) = await load_transactions(session, principal, [transaction.id])
    if shown.kind is not TransactionKind.EXPENSE:
        _refuse("Only spending can be split.")

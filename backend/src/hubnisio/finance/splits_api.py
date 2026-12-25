"""People the user splits payments with, the splits, and what settles them (ADR-0012).

Everything here is the caller's own: `user_id` is on every query.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from typing import Annotated, NoReturn

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import delete, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core.auth import Principal
from hubnisio.finance import schemas
from hubnisio.finance.categorize.rules import Condition, SplitPart, SplitPayment
from hubnisio.finance.categorize.run import run_all
from hubnisio.finance.deps import CurrentPrincipal, DbSession
from hubnisio.finance.fx.convert import eur_amount
from hubnisio.finance.models import (
    AccountOwner,
    Category,
    CategoryAssignment,
    CategoryKind,
    Person,
    PersonName,
    Rule,
    Settlement,
    SettlementDismissal,
    SettlementMethod,
    Source,
    Split,
    SplitGroup,
    SplitGroupMember,
    SplitMethod,
    SplitShare,
    Transaction,
    TransactionAnnotation,
    TransactionKind,
    TransactionStatus,
)
from hubnisio.finance.organize_api import apply_rule
from hubnisio.finance.scoping import sole_account_ids
from hubnisio.finance.splits import (
    Balance,
    CannotDivide,
    Wanted,
    balances,
    divide,
    history,
    other_spending,
    refund_shares,
    settled_by,
    splits_of,
)
from hubnisio.finance.splits_auto import split_title
from hubnisio.finance.splits_match import payments_for, sender_key, suggestions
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
        groups=await _groups(session, principal),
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
    if await settled_by(session, principal.user_id, [transaction.id]):
        _refuse("This payment settles a debt. Undo that first.")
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
    merchant = shown.counterparty.name if shown.counterparty else None
    if body.always and (merchant is None or body.method is SplitMethod.AMOUNTS):
        _refuse("Only a merchant's payments, split in parts, can always be split.")
    if split is None:
        split = Split(user_id=principal.user_id, transaction_id=transaction.id)
    split.title = split_title(merchant, transaction)
    split.rule_id = None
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
    await session.flush()
    await _share_refunds(session, split)
    if body.always and merchant is not None:
        await _always_split(session, principal, merchant, body)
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
    refunded = await session.get(Split, split.refund_of) if split.refund_of else None
    if split.transaction_id is not None and refunded is None:
        # No rule splits it again.
        await session.execute(
            insert(TransactionAnnotation)
            .values(transaction_id=split.transaction_id, user_id=principal.user_id, unsplit=True)
            .on_conflict_do_update(
                index_elements=["transaction_id", "user_id"], set_={"unsplit": True}
            )
        )
    await session.delete(split)
    await session.flush()
    if refunded is not None:
        await _share_refunds(session, refunded)  # the odd cents of the refunds that stay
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
    if body.method is SettlementMethod.BANK:
        _refuse("Link the bank payment itself.")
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
    await session.flush()
    await _forget_sender(session, settlement)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/transactions/{transaction_id}/settlements",
    operation_id="settleWithTransaction",
    status_code=status.HTTP_201_CREATED,
)
async def settle_with_transaction(
    transaction_id: uuid.UUID,
    body: schemas.BankSettlementIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.TransactionOut:
    """All or part of a bank payment pays a debt back: money in, theirs to the user; money out,
    the user's to them. That part is neither income nor spending. Again for the same person, it
    changes how much."""
    transaction = await visible_transaction(session, principal, transaction_id)
    await _own_person(session, principal, body.person_id)
    await _check_can_settle(session, principal, transaction)
    settled = (await settled_by(session, principal.user_id, [transaction.id])).get(
        transaction.id, []
    )
    others = sum(
        (abs(entry.amount) for entry in settled if entry.person_id != body.person_id), Decimal()
    )
    if body.amount + others > abs(transaction.amount):
        _refuse("That's more than the payment.")
    signed = body.amount if transaction.amount > 0 else -body.amount
    euros = await session.scalar(
        select(
            func.round(
                eur_amount(literal(signed), Transaction.currency, Transaction.occurred_on), 2
            )
        ).where(Transaction.id == transaction.id)
    )
    if not euros:
        _refuse("There's no exchange rate for this payment's day.")
    values = {"amount": euros, "transaction_amount": signed, "on": transaction.occurred_on}
    await session.execute(
        insert(Settlement)
        .values(
            id=uuid.uuid7(),
            user_id=principal.user_id,
            person_id=body.person_id,
            method=SettlementMethod.BANK,
            transaction_id=transaction.id,
            **values,
        )
        .on_conflict_do_update(constraint="uq_settlements_transaction_id_person_id", set_=values)
    )
    if transaction.amount > 0 and (name := sender_key(transaction)):
        await session.execute(
            insert(PersonName).values(person_id=body.person_id, name=name).on_conflict_do_nothing()
        )
    await session.commit()
    (out,) = await load_transactions(session, principal, [transaction.id])
    return out


@router.get("/splits/suggestions", operation_id="listSettlementSuggestions")
async def list_settlement_suggestions(
    session: DbSession, principal: CurrentPrincipal
) -> list[schemas.SettlementSuggestion]:
    """Money in that looks like somebody paying the user back. Nothing settles by itself."""
    found = await suggestions(session, principal.user_id, date.today())
    if not found:
        return []
    shown = await load_transactions(session, principal, [one.transaction_id for one in found])
    names = {
        balance.person.id: balance.person.name
        for balance in await balances(session, principal.user_id)
    }
    return [
        schemas.SettlementSuggestion(
            transaction=transaction, person_id=one.person_id, name=names[one.person_id]
        )
        for one, transaction in zip(found, shown, strict=True)
    ]


@router.post(
    "/splits/dismissals",
    operation_id="dismissSettlement",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def dismiss_settlement(
    body: schemas.DismissalIn, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """This payment isn't that person paying back: don't suggest it again."""
    transaction = await visible_transaction(session, principal, body.transaction_id)
    await _own_person(session, principal, body.person_id)
    await session.execute(
        insert(SettlementDismissal)
        .values(transaction_id=transaction.id, person_id=body.person_id, user_id=principal.user_id)
        .on_conflict_do_nothing()
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/splits/people/{person_id}/payments", operation_id="findPersonPayments")
async def find_person_payments(
    person_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> list[schemas.TransactionOut]:
    """Payments of the last year that could settle with them, the likeliest first."""
    await _own_person(session, principal, person_id)
    ids = await payments_for(session, principal.user_id, person_id, date.today(), FIND_LIMIT)
    return await load_transactions(session, principal, ids)


@router.get("/transactions/{transaction_id}/refundable", operation_id="listRefundableSplits")
async def list_refundable_splits(
    transaction_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> list[schemas.RefundableSplit]:
    """The split payments this money in could be a refund of, newest first."""
    transaction = await visible_transaction(session, principal, transaction_id)
    splits = await session.scalars(
        select(Split)
        .where(
            Split.user_id == principal.user_id,
            Split.refund_of.is_(None),
            Split.paid_by.is_(None),
            Split.currency == transaction.currency,
            Split.on <= transaction.occurred_on,
            Split.total >= transaction.amount,
        )
        .order_by(Split.on.desc(), Split.id.desc())
        .limit(FIND_LIMIT)
    )
    found = [(split, split.total - await _refunded(session, split.id)) for split in splits]
    return [
        schemas.RefundableSplit(
            split_id=split.id,
            title=split.title,
            on=split.on,
            total=split.total,
            currency=split.currency,
            left=left,
        )
        for split, left in found
        if left >= transaction.amount
    ]


@router.put("/transactions/{transaction_id}/refund", operation_id="refundSplit")
async def refund_split(
    transaction_id: uuid.UUID,
    body: schemas.RefundIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.TransactionOut:
    """Money back for a split payment: everyone gets their share of it, so each owes less. It
    takes the payment's category if it has none, to lower the same spending."""
    transaction = await visible_transaction(session, principal, transaction_id)
    split = await session.scalar(
        select(Split)
        .where(Split.id == body.split_id, Split.user_id == principal.user_id)
        .with_for_update()
    )
    if split is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such split.")
    if transaction.amount <= 0 or split.refund_of is not None or split.paid_by is not None:
        _refuse("Only money in can be a refund, and only of a payment.")
    await _check_can_settle(session, principal, transaction)
    if await settled_by(session, principal.user_id, [transaction.id]):
        _refuse("This payment settles a debt. Undo that first.")
    if transaction.currency != split.currency:
        _refuse("The refund is in another currency.")
    if transaction.amount > split.total - await _refunded(session, split.id):
        _refuse("That's more than is left to refund.")
    refund = Split(
        user_id=principal.user_id,
        transaction_id=transaction.id,
        title=split.title,
        on=transaction.occurred_on,
        total=transaction.amount,
        currency=transaction.currency,
        method=SplitMethod.AMOUNTS,
        refund_of=split.id,
    )
    session.add(refund)
    await session.flush()
    await _share_refunds(session, split)
    await _take_category(session, principal, transaction.id, split.transaction_id)
    await session.commit()
    (out,) = await load_transactions(session, principal, [transaction.id])
    if out.split is None:
        # Too small for anybody to get a cent of it.
        await session.execute(delete(Split).where(Split.id == refund.id))
        await session.commit()
        _refuse("There's nothing in it for the others.")
    return out


@router.post(
    "/splits/paid-by-others",
    operation_id="addPaidByOther",
    status_code=status.HTTP_201_CREATED,
)
async def add_paid_by_other(
    body: schemas.PaidByOtherIn, session: DbSession, principal: CurrentPrincipal
) -> schemas.SplitPersonOut:
    """Somebody else paid: the user's part is spending on that day, and they owe it."""
    if (await _own_person(session, principal, body.person_id)).archived_at is not None:
        _refuse("They're archived.")
    return await _save_paid_by_other(session, principal, Split(user_id=principal.user_id), body)


@router.put("/splits/paid-by-others/{split_id}", operation_id="updatePaidByOther")
async def update_paid_by_other(
    split_id: uuid.UUID,
    body: schemas.PaidByOtherIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.SplitPersonOut:
    split = await session.get(Split, split_id)
    if split is None or split.user_id != principal.user_id or split.paid_by is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such split.")
    await _own_person(session, principal, body.person_id)
    return await _save_paid_by_other(session, principal, split, body)


@router.get("/splits/other-spending", operation_id="listOtherSpending")
async def list_other_spending(
    session: DbSession,
    principal: CurrentPrincipal,
    date_from: date,
    date_to: date,
    category_id: Annotated[uuid.UUID | None, Query(description="A group takes in its own")] = None,
) -> list[schemas.OtherSpendingOut]:
    """Spending with no bank transaction, both days included, newest first."""
    end = date_to + timedelta(days=1)
    found = await other_spending(session, principal.user_id, date_from, end)
    if category_id is not None:
        inside = set(
            await session.scalars(
                select(Category.id).where(
                    Category.user_id == principal.user_id,
                    or_(Category.id == category_id, Category.parent_id == category_id),
                )
            )
        )
        found = [entry for entry in found if entry.category_id in inside]
    return [schemas.OtherSpendingOut.model_validate(entry, from_attributes=True) for entry in found]


@router.post("/splits/groups", operation_id="addSplitGroup", status_code=status.HTTP_201_CREATED)
async def add_split_group(
    body: schemas.SplitGroupIn, session: DbSession, principal: CurrentPrincipal
) -> schemas.SplitGroupOut:
    return await _save_group(session, principal, SplitGroup(user_id=principal.user_id), body)


@router.put("/splits/groups/{group_id}", operation_id="updateSplitGroup")
async def update_split_group(
    group_id: uuid.UUID,
    body: schemas.SplitGroupIn,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.SplitGroupOut:
    group = await _own_group(session, principal, group_id)
    return await _save_group(session, principal, group, body)


@router.delete(
    "/splits/groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteSplitGroup",
)
async def delete_split_group(
    group_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """Its people and what was split with them stay."""
    await session.delete(await _own_group(session, principal, group_id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Helpers


async def _always_split(
    session: AsyncSession, principal: Principal, merchant: str, body: schemas.SplitIn
) -> None:
    """A rule that splits this merchant's payments like this one from now on. It replaces the one
    made the same way before."""
    wanted = schemas.RuleIn(
        name=f"Split {merchant}"[:100],
        conditions=[
            Condition(field="counterparty", op="equals", value=merchant),
            Condition(field="direction", op="is", value="out"),
        ],
        actions=[
            SplitPayment(
                type="split",
                method=(
                    SplitMethod.EQUAL if body.method is SplitMethod.EQUAL else SplitMethod.PARTS
                ),
                own_parts=body.own_parts,
                shares=[SplitPart(person_id=s.person_id, parts=s.parts) for s in body.shares],
            )
        ],
    )
    conditions = [condition.model_dump(mode="json") for condition in wanted.conditions]
    rules = list(await session.scalars(select(Rule).where(Rule.user_id == principal.user_id)))
    rule = next(
        (
            rule
            for rule in rules
            if rule.conditions == conditions and [a["type"] for a in rule.actions] == ["split"]
        ),
        None,
    )
    if rule is None:
        last = max((rule.position for rule in rules), default=0)
        rule = Rule(user_id=principal.user_id, position=last + 1)
    apply_rule(rule, wanted)
    rule.updated_at = datetime.now(UTC)
    session.add(rule)
    await session.flush()
    await run_all(session, principal.user_id)


async def _save_paid_by_other(
    session: AsyncSession, principal: Principal, split: Split, body: schemas.PaidByOtherIn
) -> schemas.SplitPersonOut:
    title = body.title.strip()
    if not title:
        _refuse("Say what it was for.")
    # A category archived since stays on what already had it.
    if body.category_id != split.category_id:
        split.category_id = await _expense_category(session, principal, body.category_id)
    split.title, split.on, split.paid_by = title, body.on, body.person_id
    split.total, split.currency, split.method = body.amount, "EUR", SplitMethod.AMOUNTS
    session.add(split)
    await session.flush()
    await session.execute(delete(SplitShare).where(SplitShare.split_id == split.id))
    session.add(SplitShare(split_id=split.id, person_id=body.person_id, amount=body.amount))
    await session.commit()
    return _person_out(await _balance(session, principal, body.person_id))


async def _own_group(
    session: AsyncSession, principal: Principal, group_id: uuid.UUID
) -> SplitGroup:
    group = await session.get(SplitGroup, group_id)
    if group is None or group.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such group.")
    return group


async def _groups(
    session: AsyncSession, principal: Principal, group_id: uuid.UUID | None = None
) -> list[schemas.SplitGroupOut]:
    query = (
        select(SplitGroup, SplitGroupMember, Person.name)
        .join(SplitGroupMember, SplitGroupMember.group_id == SplitGroup.id)
        .join(Person, Person.id == SplitGroupMember.person_id)
        .where(SplitGroup.user_id == principal.user_id, Person.archived_at.is_(None))
        .order_by(SplitGroup.name, SplitGroup.id, Person.name, Person.id)
    )
    if group_id is not None:
        query = query.where(SplitGroup.id == group_id)
    rows = (await session.execute(query)).tuples().all()
    return [
        schemas.SplitGroupOut(
            id=group.id,
            name=group.name,
            own_parts=group.own_parts,
            members=[
                schemas.SplitGroupMemberOut(
                    person_id=member.person_id, name=name, parts=member.parts
                )
                for _, member, name in members
            ],
        )
        for group, members in groupby(rows, key=lambda row: row[0])
    ]


async def _save_group(
    session: AsyncSession, principal: Principal, group: SplitGroup, body: schemas.SplitGroupIn
) -> schemas.SplitGroupOut:
    name = body.name.strip()
    if not name:
        _refuse("A group needs a name.")
    ids = [member.person_id for member in body.members]
    if len(set(ids)) != len(ids):
        _refuse("Each person is in a group once.")
    for person_id in ids:
        if (await _own_person(session, principal, person_id)).archived_at is not None:
            _refuse("An archived person can't be in a group.")
    taken = await session.scalar(
        select(SplitGroup.id).where(
            SplitGroup.user_id == principal.user_id,
            func.lower(SplitGroup.name) == name.lower(),
            SplitGroup.id.is_distinct_from(group.id),
        )
    )
    if taken and await _groups(session, principal, taken):
        raise HTTPException(status.HTTP_409_CONFLICT, f"There's already a group {name}.")
    if taken:  # everybody in it is archived or gone, so it no longer shows
        await session.execute(delete(SplitGroup).where(SplitGroup.id == taken))
    group.name, group.own_parts = name, body.own_parts
    session.add(group)
    await session.flush()
    await session.execute(delete(SplitGroupMember).where(SplitGroupMember.group_id == group.id))
    session.add_all(
        SplitGroupMember(group_id=group.id, person_id=member.person_id, parts=member.parts)
        for member in body.members
    )
    await session.commit()
    (saved,) = await _groups(session, principal, group.id)
    return saved


FIND_LIMIT = 30


async def _refunded(session: AsyncSession, split_id: uuid.UUID) -> Decimal:
    query = select(func.sum(Split.total)).where(Split.refund_of == split_id)
    return await session.scalar(query) or Decimal()


async def _share_refunds(session: AsyncSession, split: Split) -> None:
    """Divide what came back of a split again, as its shares are now."""
    refunds = list(
        await session.scalars(
            select(Split).where(Split.refund_of == split.id).order_by(Split.on, Split.id)
        )
    )
    if not refunds:
        return
    shares = list(
        await session.scalars(
            select(SplitShare).where(SplitShare.split_id == split.id).order_by(SplitShare.person_id)
        )
    )
    await session.execute(
        delete(SplitShare).where(SplitShare.split_id.in_([refund.id for refund in refunds]))
    )
    divided = refund_shares(
        split.total, [share.amount for share in shares], [refund.total for refund in refunds]
    )
    session.add_all(
        SplitShare(split_id=refund.id, person_id=share.person_id, amount=amount)
        for refund, amounts in zip(refunds, divided, strict=True)
        for share, amount in zip(shares, amounts, strict=True)
        if amount > 0
    )
    # A refund with nothing for the others is just the user's money back.
    for refund, amounts in zip(refunds, divided, strict=True):
        if not any(amount > 0 for amount in amounts):
            await session.delete(refund)


async def _take_category(
    session: AsyncSession, principal: Principal, to: uuid.UUID, of: uuid.UUID | None
) -> None:
    assigned = select(CategoryAssignment.category_id).where(
        CategoryAssignment.user_id == principal.user_id
    )
    if of is None or await session.scalar(assigned.where(CategoryAssignment.transaction_id == to)):
        return
    category_id = await session.scalar(assigned.where(CategoryAssignment.transaction_id == of))
    if category_id is not None:
        session.add(
            CategoryAssignment(
                user_id=principal.user_id,
                transaction_id=to,
                category_id=category_id,
                source=Source.MANUAL,
            )
        )


async def _forget_sender(session: AsyncSession, settlement: Settlement) -> None:
    """An undone link was a mistake: its sender isn't this person, unless another payment of
    theirs has the same."""
    if settlement.transaction_id is None:
        return
    undone = await session.get(Transaction, settlement.transaction_id)
    if undone is None:
        return
    name = sender_key(undone)
    theirs = await session.scalars(
        select(Transaction)
        .join(Settlement, Settlement.transaction_id == Transaction.id)
        .where(Settlement.person_id == settlement.person_id, Transaction.amount > 0)
    )
    if all(sender_key(one) != name for one in theirs):
        await session.execute(
            delete(PersonName).where(
                PersonName.person_id == settlement.person_id, PersonName.name == name
            )
        )


async def _check_can_settle(
    session: AsyncSession, principal: Principal, transaction: Transaction
) -> None:
    if transaction.status is not TransactionStatus.BOOKED or transaction.amount == 0:
        _refuse("This payment is still pending.")
    alone = await session.scalar(
        sole_account_ids(principal.user_id).where(AccountOwner.account_id == transaction.account_id)
    )
    if alone is None:
        _refuse("Payments from a shared account can't be used.")
    if transaction.id in await splits_of(session, principal.user_id, [transaction.id]):
        _refuse("This payment is split. Remove the split first.")
    (shown,) = await load_transactions(session, principal, [transaction.id])
    if shown.kind is TransactionKind.TRANSFER and not shown.settles:
        _refuse("This is a transfer.")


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
        _refuse("Pick one of your expense categories.")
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

"""Finance HTTP API: linking banks, syncing, accounts and transactions.

Every query that returns account data is scoped through `finance.scoping` (ADR-0011).
"""

import ipaddress
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from hubnisio.core.auth import Principal, require_recent_passkey
from hubnisio.core.crypto import SecretBox, get_box
from hubnisio.core.models import User
from hubnisio.core.settings import get_settings
from hubnisio.finance import joint, linking, schemas, sync, tasks
from hubnisio.finance.balances import latest_balances
from hubnisio.finance.deps import CurrentPrincipal, DbSession
from hubnisio.finance.insights.spending import add_months, month_start
from hubnisio.finance.keys import NoBankApp, bank_client
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    BalanceSnapshot,
    Category,
    CategoryAssignment,
    CategoryKind,
    Connection,
    ConnectionStatus,
    ProviderAccount,
    ProviderName,
    RecurringSeries,
    Settlement,
    SettlementDismissal,
    Source,
    Split,
    SyncRun,
    SyncStatus,
    Transaction,
    TransactionAnnotation,
    TransactionKind,
    Transfer,
    TransferDismissal,
)
from hubnisio.finance.naming import account_name
from hubnisio.finance.providers.enable_banking.client import (
    EnableBankingClient,
    psu_headers_from_request,
)
from hubnisio.finance.providers.enable_banking.errors import EnableBankingError, SessionEnded
from hubnisio.finance.scoping import listed_account_ids, visible_account_ids
from hubnisio.finance.sync import SyncTrigger

router = APIRouter(prefix="/finance", tags=["finance"])

BANK_LIST_TTL = 6 * 3600  # seconds
# A run still "running" after this long crashed; don't show it as syncing forever.
STALE_RUN = timedelta(minutes=30)

_bank_cache: dict[str, tuple[float, list[schemas.Bank]]] = {}


async def get_enable_banking(
    session: DbSession, principal: CurrentPrincipal
) -> AsyncIterator[EnableBankingClient]:
    try:
        client = await bank_client(session, principal.user_id)
    except NoBankApp as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Save your Enable Banking key first."
        ) from exc
    async with client:
        yield client


def bank_opener(
    session: DbSession, principal: CurrentPrincipal
) -> Callable[[], Awaitable[EnableBankingClient]]:
    """For what may not need a bank at all, such as disconnecting a broker."""
    return lambda: bank_client(session, principal.user_id)


Banking = Annotated[EnableBankingClient, Depends(get_enable_banking)]
OpenBank = Annotated[Callable[[], Awaitable[EnableBankingClient]], Depends(bank_opener)]
Box = Annotated[SecretBox, Depends(get_box)]


def _bad_gateway(exc: EnableBankingError) -> HTTPException:
    return HTTPException(
        status.HTTP_502_BAD_GATEWAY, f"Enable Banking error: {exc.code or exc.status}"
    )


# Banks and linking


@router.get("/bank-countries", operation_id="listBankCountries")
async def list_bank_countries(client: Banking) -> list[str]:
    """The countries (ISO 3166 codes) whose banks the caller's application can link."""
    try:
        application = await client.get_application()
    except EnableBankingError as exc:
        raise _bad_gateway(exc) from exc
    return sorted(application.countries)


@router.get("/banks", operation_id="listBanks")
async def list_banks(
    client: Banking, country: Annotated[str, Query(pattern=r"^[A-Z]{2}$")]
) -> list[schemas.Bank]:
    cached = _bank_cache.get(country)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]
    try:
        banks = await client.get_aspsps(country)
    except EnableBankingError as exc:
        raise _bad_gateway(exc) from exc
    result = sorted(
        (
            schemas.Bank(name=bank.name, country=bank.country, logo=bank.logo, beta=bank.beta)
            for bank in banks
            if "personal" in bank.psu_types or not bank.psu_types
        ),
        key=lambda bank: bank.name.casefold(),
    )
    _bank_cache[country] = (time.monotonic() + BANK_LIST_TTL, result)
    return result


@router.post(
    "/connections",
    status_code=status.HTTP_201_CREATED,
    operation_id="startConnection",
    dependencies=[Depends(require_recent_passkey)],
)
async def start_connection(
    body: schemas.StartConnection,
    session: DbSession,
    principal: CurrentPrincipal,
    client: Banking,
) -> schemas.StartedConnection:
    try:
        url = await linking.start_connection(
            session,
            client,
            principal,
            institution_name=body.institution_name,
            country=body.country,
            redirect_url=get_settings().enable_banking_redirect_url,
        )
    except linking.UnknownBank as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such bank.") from exc
    except EnableBankingError as exc:
        raise _bad_gateway(exc) from exc
    await session.commit()
    return schemas.StartedConnection(url=url)


@router.post("/connections/complete", operation_id="completeConnection")
async def complete_connection(
    body: schemas.CompleteConnection,
    session: DbSession,
    principal: CurrentPrincipal,
    client: Banking,
    box: Box,
) -> schemas.ConnectionOut:
    try:
        connection, completed = await linking.complete_connection(
            session, client, box, principal, code=body.code, state=body.state
        )
    except linking.UnknownAuthorization as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This link isn't pending for you. Start again."
        ) from exc
    except linking.AuthorizationLost as exc:
        await session.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This authorization was already used. Start again."
        ) from exc
    except EnableBankingError as exc:
        raise _bad_gateway(exc) from exc
    await session.commit()
    if completed:
        # Full history is often available only for about an hour after linking.
        await tasks.defer_sync(connection.id, trigger=SyncTrigger.INITIAL)
    (out,) = await _connections_out(session, principal, connection_ids=[connection.id])
    return out


@router.get("/connections", operation_id="listConnections")
async def list_connections(
    session: DbSession, principal: CurrentPrincipal
) -> list[schemas.ConnectionOut]:
    return await _connections_out(session, principal)


@router.delete(
    "/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteConnection",
    dependencies=[Depends(require_recent_passkey)],
)
async def delete_connection(
    connection_id: uuid.UUID,
    session: DbSession,
    principal: CurrentPrincipal,
    open_bank: OpenBank,
    box: Box,
) -> Response:
    """Close the bank session (and consent, where the bank supports it), or forget the
    broker's key. The accounts and their history stay."""
    connection = await _own_connection(session, principal, connection_id)
    if connection.status is ConnectionStatus.ACTIVE and connection.session_id_encrypted:
        session_id = box.decrypt(
            connection.session_id_encrypted, linking.session_id_context(connection.id)
        )
        try:
            async with await open_bank() as client:
                await client.delete_session(session_id)
        except NoBankApp, SessionEnded:
            pass
        except EnableBankingError as exc:
            raise _bad_gateway(exc) from exc
    connection.status = ConnectionStatus.REVOKED
    connection.session_id_encrypted = None
    connection.key_encrypted = None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/connections/{connection_id}/sync",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="syncConnection",
)
async def sync_connection(
    connection_id: uuid.UUID,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.SyncQueued:
    connection = await _own_connection(session, principal, connection_id)
    if connection.status is not ConnectionStatus.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Link this bank again first.")
    # Only banks have a limit that the user's presence lifts.
    banking = connection.provider is ProviderName.ENABLE_BANKING
    queued = await tasks.defer_sync(
        connection.id,
        trigger=SyncTrigger.USER,
        psu_headers=_psu_headers(request) if banking else None,
    )
    return schemas.SyncQueued(queued=queued)


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED, operation_id="syncBanks")
async def sync_banks(
    request: Request, session: DbSession, principal: CurrentPrincipal
) -> schemas.BanksSync:
    """Sync your banks if it's worth it: called when the app opens and on pull to refresh.
    With the user's details the bank sets no limit; without them this may only use the fetches
    the schedule leaves over."""
    psu_headers = _psu_headers(request)
    due = await sync.refreshable_connection_ids(
        session, principal.user_id, attended=psu_headers is not None
    )
    queued = [
        await tasks.defer_sync(connection_id, trigger=SyncTrigger.USER, psu_headers=psu_headers)
        for connection_id in due
    ]
    return schemas.BanksSync(queued=sum(queued))


# Accounts


@router.get("/accounts", operation_id="listAccounts")
async def list_accounts(
    session: DbSession, principal: CurrentPrincipal, include_hidden: bool = False
) -> list[schemas.AccountOut]:
    """Hidden accounts are left out unless `include_hidden` (ADR-0007, "Retiring an
    account")."""
    scope = visible_account_ids(principal) if include_hidden else listed_account_ids(principal)
    accounts = [
        (account, own)
        for account, own in await session.execute(
            select(Account, AccountOwner)
            .join(AccountOwner, AccountOwner.account_id == Account.id)
            .where(Account.id.in_(scope), AccountOwner.user_id == principal.user_id)
            # Accounts linked together share `created_at`: the id keeps their order
            # stable across updates, so the rows don't swap under the user's cursor.
            .order_by(
                AccountOwner.position.nulls_last(),
                Account.institution_name,
                Account.created_at,
                Account.id,
            )
        )
    ]
    ids = [account.id for account, _ in accounts]
    balances = await latest_balances(session, ids)
    counts = await _transaction_counts(session, ids)
    shared = await _shared_with(session, principal, ids)
    return [
        _account_out(account, own, balances.get(account.id), counts, shared)
        for account, own in accounts
    ]


@router.put("/accounts/order", status_code=status.HTTP_204_NO_CONTENT, operation_id="orderAccounts")
async def order_accounts(
    body: schemas.AccountOrder, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """Your own order, the main account first. Accounts left out come after these."""
    owned = {
        own.account_id: own
        for own in await session.scalars(
            select(AccountOwner).where(AccountOwner.user_id == principal.user_id)
        )
    }
    if not owned.keys() >= set(body.account_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such account.")
    places = {account_id: place for place, account_id in enumerate(body.account_ids)}
    for account_id, own in owned.items():
        own.position = places.get(account_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/accounts/{account_id}", operation_id="updateAccount")
async def update_account(
    account_id: uuid.UUID,
    body: schemas.AccountUpdate,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.AccountOut:
    """Only an account's owners can change it. Everything but its name is this owner's own
    choice: on a joint account, the other owner's stay as they are."""
    account, own = await _own_account(session, principal, account_id)
    if body.pot_category_id is not None:
        await _pot_category(session, principal, body.pot_category_id)
    if "display_name" in body.model_fields_set:
        account.display_name = (body.display_name or "").strip() or None
    if body.include_in_net_worth is not None:
        own.include_in_net_worth = body.include_in_net_worth
    if body.hidden is not None and body.hidden != (own.hidden_at is not None):
        own.hidden_at = datetime.now(UTC) if body.hidden else None
    if body.is_pot is not None:
        own.is_pot = body.is_pot
    if "pot_category_id" in body.model_fields_set:
        own.pot_category_id = body.pot_category_id
    await session.commit()
    return await _one_account_out(session, principal, account, own)


@router.delete(
    "/accounts/{account_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteAccount",
    responses={status.HTTP_409_CONFLICT: {"model": schemas.AccountDeleteBlocked}},
    dependencies=[Depends(require_recent_passkey)],
)
async def delete_account(
    account_id: uuid.UUID,
    session: DbSession,
    principal: CurrentPrincipal,
    confirm: bool = False,
) -> Response:
    """Delete an account with its transactions and everything decided about them, its
    balances and its transfer pairs. An account with transactions needs `confirm=true`. A
    joint account stays, untouched, for its other owner: only this owner leaves it.

    A pair's side on an account that stays is kept as a transfer, so spending and income
    don't change. If the bank still offers the account, a re-link brings it back: hiding is
    the lasting way to retire it."""
    account, own = await _own_account(session, principal, account_id)
    count = (await _transaction_counts(session, [account.id])).get(account.id, 0)
    kept = await _kept_transfer_sides(session, principal, account.id)
    if count and not confirm:
        blocked = schemas.AccountDeleteBlocked(
            detail="This account has transactions. Confirm to delete them with it.",
            transaction_count=count,
            transfer_count=len(kept),
        )
        return JSONResponse(blocked.model_dump(), status_code=status.HTTP_409_CONFLICT)
    await _keep_as_transfers(session, principal, kept)
    joint = await session.scalar(
        select(func.count())
        .select_from(AccountOwner)
        .where(AccountOwner.account_id == account.id, AccountOwner.user_id != principal.user_id)
    )
    if joint:
        await _leave(session, principal, own)
    else:
        await session.delete(account)  # the foreign keys cascade to the rest
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Joint accounts


@router.get("/joint-requests", operation_id="listJointRequests")
async def list_joint_requests(
    session: DbSession, principal: CurrentPrincipal
) -> list[schemas.JointRequestOut]:
    """Accounts you and somebody else both linked, until you agree to share them or don't."""
    return [
        schemas.JointRequestOut(
            id=request.id,
            step=request.step,
            account_id=request.account.id,
            account_name=account_name(request.account),
            person=request.person,
        )
        for request in await joint.open_requests(session, principal.user_id)
    ]


@router.post(
    "/joint-requests/{request_id}/agree",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="agreeJointRequest",
    dependencies=[Depends(require_recent_passkey)],
)
async def agree_joint_request(
    request_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """As the account's first owner: the other person may see it, with its whole history."""
    try:
        await joint.agree(session, principal.user_id, request_id)
    except joint.RequestGone as exc:
        raise _no_request() from exc
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/joint-requests/{request_id}/decline",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="declineJointRequest",
)
async def decline_joint_request(
    request_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal
) -> Response:
    """Each keeps a copy of their own."""
    try:
        await joint.decline(session, principal.user_id, request_id)
    except joint.RequestGone as exc:
        raise _no_request() from exc
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/joint-requests/{request_id}/join",
    operation_id="joinAccount",
    dependencies=[Depends(require_recent_passkey)],
)
async def join_account(
    request_id: uuid.UUID,
    body: schemas.JoinAccount,
    session: DbSession,
    principal: CurrentPrincipal,
) -> schemas.AccountOut:
    """As the newcomer, once the first owner agreed: your copy becomes part of their account,
    now yours too. What you decided about its transactions stays yours."""
    if body.pot_category_id is not None:
        await _pot_category(session, principal, body.pot_category_id)
    try:
        account_id = await joint.join(
            session,
            principal.user_id,
            request_id,
            is_pot=body.is_pot,
            pot_category_id=body.pot_category_id,
        )
    except joint.RequestGone as exc:
        raise _no_request() from exc
    except joint.StillSyncing as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This account is still syncing. Try again in a minute."
        ) from exc
    await session.commit()
    account, own = await _own_account(session, principal, account_id)
    return await _one_account_out(session, principal, account, own)


@router.get("/accounts/{account_id}/contributions", operation_id="getAccountContributions")
async def get_account_contributions(
    account_id: uuid.UUID, month: date, session: DbSession, principal: CurrentPrincipal
) -> schemas.AccountContributions:
    """What each owner put into one of your accounts in `month`'s month."""
    account, _ = await _own_account(session, principal, account_id)
    start = month_start(month)
    rows = await joint.put_in(session, account.id, start, add_months(start, 1))
    names = {
        user_id: name
        for user_id, name in await session.execute(
            select(User.id, User.display_name).where(User.id.in_([row.user_id for row in rows]))
        )
    }
    owners = [
        schemas.PutInOut(
            name=names[row.user_id], is_you=row.user_id == principal.user_id, amount=row.amount
        )
        for row in rows
        if row.user_id is not None
    ]
    return schemas.AccountContributions(
        currency=account.currency,
        owners=sorted(owners, key=lambda owner: (not owner.is_you, owner.name or "")),
        other=next(row.amount for row in rows if row.user_id is None),
    )


# Helpers


def _no_request() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to answer here any more.")


async def _shared_with(
    session: AsyncSession, principal: Principal, account_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """The other owners' names, for accounts the principal owns."""
    found: dict[uuid.UUID, list[str]] = {}
    for account_id, name in await session.execute(
        select(AccountOwner.account_id, User.display_name)
        .join(User, User.id == AccountOwner.user_id)
        .where(AccountOwner.account_id.in_(account_ids), AccountOwner.user_id != principal.user_id)
        .order_by(User.display_name)
    ):
        found.setdefault(account_id, []).append(name)
    return found


async def _one_account_out(
    session: AsyncSession, principal: Principal, account: Account, own: AccountOwner
) -> schemas.AccountOut:
    balances = await latest_balances(session, [account.id])
    counts = await _transaction_counts(session, [account.id])
    shared = await _shared_with(session, principal, [account.id])
    return _account_out(account, own, balances.get(account.id), counts, shared)


async def _own_account(
    session: AsyncSession, principal: Principal, account_id: uuid.UUID
) -> tuple[Account, AccountOwner]:
    """One of the principal's own accounts, and their settings for it. Any other is a 404, so
    another user's account doesn't even show that it exists. The account stays locked, so two
    owners leaving at once take turns and the last one deletes it."""
    row = (
        await session.execute(
            select(Account, AccountOwner)
            .join(AccountOwner, AccountOwner.account_id == Account.id)
            .where(Account.id == account_id, AccountOwner.user_id == principal.user_id)
            .with_for_update(of=Account)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such account among yours.")
    return row[0], row[1]


async def _leave(session: AsyncSession, principal: Principal, own: AccountOwner) -> None:
    """One owner leaves a joint account: their ownership, their connections' links to it and
    everything they decided about its transactions go. The bank data stays for the others."""
    transactions = select(Transaction.id).where(Transaction.account_id == own.account_id)
    for model in (TransactionAnnotation, CategoryAssignment):
        await session.execute(
            delete(model).where(
                model.user_id == principal.user_id, model.transaction_id.in_(transactions)
            )
        )
    for pair in (Transfer, TransferDismissal):
        await session.execute(
            delete(pair).where(
                pair.user_id == principal.user_id,
                or_(pair.outgoing_id.in_(transactions), pair.incoming_id.in_(transactions)),
            )
        )
    # The debts of a split stay; its payment is no longer theirs to see.
    for model in (Split, Settlement):
        await session.execute(
            update(model)
            .where(model.user_id == principal.user_id, model.transaction_id.in_(transactions))
            .values(transaction_id=None)
        )
    await session.execute(
        delete(SettlementDismissal).where(
            SettlementDismissal.user_id == principal.user_id,
            SettlementDismissal.transaction_id.in_(transactions),
        )
    )
    await session.execute(
        delete(RecurringSeries).where(
            RecurringSeries.user_id == principal.user_id,
            RecurringSeries.account_id == own.account_id,
        )
    )
    await session.execute(
        delete(ProviderAccount).where(
            ProviderAccount.account_id == own.account_id,
            ProviderAccount.connection_id.in_(
                select(Connection.id).where(Connection.user_id == principal.user_id)
            ),
        )
    )
    await session.delete(own)


async def _pot_category(
    session: AsyncSession, principal: Principal, category_id: uuid.UUID
) -> Category:
    """One of the principal's expense categories in use: where contributions to a pot count."""
    category = await session.scalar(
        select(Category).where(
            Category.id == category_id,
            Category.user_id == principal.user_id,
        )
    )
    if category is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such category.")
    if category.kind != CategoryKind.EXPENSE or category.archived_at is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Contributions to a pot need an expense category that isn't archived.",
        )
    return category


async def _transaction_counts(
    session: AsyncSession, account_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        select(Transaction.account_id, func.count())
        .where(Transaction.account_id.in_(account_ids))
        .group_by(Transaction.account_id)
    )
    return {account_id: count for account_id, count in rows}


async def _kept_transfer_sides(
    session: AsyncSession, principal: Principal, account_id: uuid.UUID
) -> list[uuid.UUID]:
    """For each of the principal's transfer pairs between this account and another: the other
    side's ID."""
    outgoing, incoming = aliased(Transaction), aliased(Transaction)
    rows = await session.execute(
        select(outgoing.id, outgoing.account_id, incoming.id)
        .select_from(Transfer)
        .join(outgoing, outgoing.id == Transfer.outgoing_id)
        .join(incoming, incoming.id == Transfer.incoming_id)
        .where(
            Transfer.user_id == principal.user_id,
            or_(outgoing.account_id == account_id, incoming.account_id == account_id),
            outgoing.account_id != incoming.account_id,
        )
    )
    return [
        incoming_id if outgoing_account == account_id else outgoing_id
        for outgoing_id, outgoing_account, incoming_id in rows
    ]


async def _keep_as_transfers(
    session: AsyncSession, principal: Principal, transaction_ids: Sequence[uuid.UUID]
) -> None:
    """Mark these as transfers (source `auto`) before their pairs go, unless their kind was
    set by hand. The rules engine leaves an `auto` kind alone (categorize/engine.py)."""
    annotations = {
        annotation.transaction_id: annotation
        for annotation in await session.scalars(
            select(TransactionAnnotation).where(
                TransactionAnnotation.user_id == principal.user_id,
                TransactionAnnotation.transaction_id.in_(transaction_ids),
            )
        )
    }
    for transaction_id in transaction_ids:
        annotation = annotations.get(transaction_id)
        if annotation is None:
            annotation = TransactionAnnotation(
                transaction_id=transaction_id, user_id=principal.user_id, tags=[]
            )
            session.add(annotation)
        elif annotation.kind_source is Source.MANUAL:
            continue
        annotation.kind_override = TransactionKind.TRANSFER
        annotation.kind_source = Source.AUTO
    await session.flush()


async def _own_connection(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    connection = await session.scalar(
        select(Connection).where(
            Connection.id == connection_id,
            Connection.user_id == principal.user_id,
        )
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such connection.")
    return connection


async def _connections_out(
    session: AsyncSession,
    principal: Principal,
    *,
    connection_ids: Sequence[uuid.UUID] | None = None,
) -> list[schemas.ConnectionOut]:
    """The principal's own connections: consent is personal. Abandoned and closed
    ones are left out."""
    query = select(Connection).where(Connection.user_id == principal.user_id)
    if connection_ids is None:
        query = query.where(
            Connection.status.in_([ConnectionStatus.ACTIVE, ConnectionStatus.EXPIRED])
        )
    else:
        query = query.where(Connection.id.in_(connection_ids))
    connections = list(await session.scalars(query.order_by(Connection.created_at)))
    ids = [connection.id for connection in connections]

    account_ids: dict[uuid.UUID, list[uuid.UUID]] = {id_: [] for id_ in ids}
    for connection_id, account_id in await session.execute(
        select(ProviderAccount.connection_id, ProviderAccount.account_id)
        .where(ProviderAccount.connection_id.in_(ids))
        .order_by(ProviderAccount.account_id)
    ):
        account_ids[connection_id].append(account_id)

    now = datetime.now(UTC)
    syncing = set(
        await session.scalars(
            select(SyncRun.connection_id).where(
                SyncRun.connection_id.in_(ids),
                SyncRun.status == SyncStatus.RUNNING,
                SyncRun.started_at > now - STALE_RUN,
            )
        )
    )
    latest = (
        select(SyncRun.connection_id, SyncRun.status, SyncRun.error_code)
        .where(SyncRun.connection_id.in_(ids), SyncRun.finished_at.is_not(None))
        .order_by(SyncRun.connection_id, SyncRun.finished_at.desc())
        .ext(distinct_on(SyncRun.connection_id))
    )
    last_error = {
        connection_id: error_code if run_status is SyncStatus.FAILED else None
        for connection_id, run_status, error_code in await session.execute(latest)
    }

    return [
        schemas.ConnectionOut(
            id=connection.id,
            provider=connection.provider,
            institution_name=connection.institution_name,
            institution_country=connection.institution_country,
            status=connection.status,
            valid_until=connection.valid_until,
            days_left=(
                max((connection.valid_until - now).days, 0) if connection.valid_until else None
            ),
            last_synced_at=connection.last_synced_at,
            syncing=connection.id in syncing,
            last_error=last_error.get(connection.id),
            account_ids=account_ids[connection.id],
        )
        for connection in connections
    ]


def _account_out(
    account: Account,
    own: AccountOwner,
    balance: BalanceSnapshot | None,
    transaction_counts: dict[uuid.UUID, int],
    shared_with: dict[uuid.UUID, list[str]],
) -> schemas.AccountOut:
    return schemas.AccountOut(
        id=account.id,
        name=account_name(account),
        institution_name=account.institution_name,
        iban_masked=f"{account.iban[:4]} •••• {account.iban[-4:]}" if account.iban else None,
        currency=account.currency,
        cash_account_type=account.cash_account_type,
        include_in_net_worth=own.include_in_net_worth,
        hidden_at=own.hidden_at,
        is_pot=own.is_pot,
        pot_category_id=own.pot_category_id,
        is_investment=account.is_investment,
        transaction_count=transaction_counts.get(account.id, 0),
        shared_with=shared_with.get(account.id, []),
        balance=(
            schemas.Balance(
                balance_type=balance.balance_type,
                amount=balance.amount,
                currency=balance.currency,
                fetched_at=balance.fetched_at,
            )
            if balance
            else None
        ),
    )


def _psu_headers(request: Request) -> dict[str, str] | None:
    """The user's details for the bank, which lift its limit on unattended fetches. Only sent
    with a public IP address: behind the dev proxy or a VPN the app sees a private one."""
    host = request.client.host if request.client else None
    try:
        if host is None or not ipaddress.ip_address(host).is_global:
            return None
    except ValueError:
        return None
    return psu_headers_from_request(host, request.headers)

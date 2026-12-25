"""The data the AI tests share (tests/test_analytics.py, tests/test_ai.py): a login per member,
and the cases the views and the MCP tools must agree with the app on."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from people import Home, add
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from hubnisio.core.auth import Principal
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import User
from hubnisio.finance.models import (
    Account,
    AccountOwner,
    BalanceSnapshot,
    Budget,
    BudgetLimit,
    Cadence,
    CategoryAssignment,
    Connection,
    ConnectionStatus,
    Counterparty,
    FxRate,
    FxSource,
    Overspend,
    Person,
    ProviderAccount,
    ProviderName,
    RecurringSeries,
    RecurringStatus,
    Review,
    Settlement,
    SettlementMethod,
    Source,
    Split,
    SplitGroup,
    SplitGroupMember,
    SplitMethod,
    SplitShare,
    TransactionAnnotation,
    TransactionKind,
    TransactionStatus,
    Transfer,
)

SEPTEMBER, OCTOBER = date(2026, 9, 1), date(2026, 10, 1)


@dataclass(frozen=True)
class Login:
    role: str
    dsn: str


async def email_of(principal: Principal) -> str:
    async with get_sessionmaker()() as session:
        email = await session.scalar(select(User.email).where(User.id == principal.user_id))
    assert email is not None
    return email


@dataclass(frozen=True)
class Data:
    hers: uuid.UUID  # the member's private account
    hidden: uuid.UUID  # the owner's, hidden
    owner_private: set[uuid.UUID]  # transactions on the owner's private account
    member_private: set[uuid.UUID]  # on the member's


async def new_account(
    home: Home,
    name: str,
    owner: Principal,
    *,
    hidden: bool = False,
    currency: str = "EUR",
) -> uuid.UUID:
    async with get_sessionmaker()() as session, session.begin():
        account = Account(
            institution_name="Revolut",
            currency=currency,
            display_name=name,
        )
        session.add(account)
        await session.flush()
        session.add(
            AccountOwner(
                account_id=account.id,
                user_id=owner.user_id,
                hidden_at=datetime(2026, 10, 1, tzinfo=UTC) if hidden else None,
            )
        )
    return account.id


async def save(*items: Any) -> None:
    async with get_sessionmaker()() as session, session.begin():
        session.add_all(items)


async def forget(home: Home) -> None:
    """Delete the accounts of the two people in `home`, and the test currency's rates."""
    async with get_sessionmaker()() as session, session.begin():
        owned = select(AccountOwner.account_id).where(
            AccountOwner.user_id.in_([home.owner.user_id, home.member.user_id])
        )
        await session.execute(delete(Account).where(Account.id.in_(owned)))
        await session.execute(delete(FxRate).where(FxRate.quote_currency == "XTQ"))


async def populate(home: Home) -> Data:
    """What both people have, and what each decided about it. On the joint accounts they decided
    different things: the owner's `savings` is a shared pot, the member's isn't."""
    owner, member = home.owner.user_id, home.member.user_id
    food, groceries = home.categories["Food"], home.categories["Groceries"]
    rent = home.categories["Rent & mortgage"]
    hers = await new_account(home, "Rui privado", home.member)
    theirs = await new_account(home, "Rui", home.member)
    hidden = await new_account(home, "Antiga", home.owner, hidden=True)
    merchant = Counterparty(user_id=owner, name="Pingo")
    her_merchant = Counterparty(user_id=member, name="Pingo")
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            update(AccountOwner)
            .where(AccountOwner.account_id == home.savings, AccountOwner.user_id == owner)
            .values(is_pot=True, pot_category_id=rent)
        )
        # fx_rates is global: a test-only currency, its rate the same in every test.
        await session.execute(
            insert(FxRate)
            .values(quote_currency="XTQ", on=OCTOBER, rate=Decimal(4), source=FxSource.ECB)
            .on_conflict_do_nothing(index_elements=["quote_currency", "on"])
        )
        session.add_all([merchant, her_merchant])
    # The bank connections the accounts come through: the owner's BPI one, and the member's.
    async with get_sessionmaker()() as session, session.begin():
        bpi = await session.scalar(select(Connection.id).where(Connection.user_id == owner))
        revolut = Connection(
            user_id=home.member.user_id,
            provider=ProviderName.ENABLE_BANKING,
            institution_name="Revolut",
            institution_country="PT",
            status=ConnectionStatus.ACTIVE,
        )
        session.add(revolut)
        await session.flush()
        session.add_all(
            ProviderAccount(
                connection_id=connection, provider_account_uid=uuid.uuid4().hex, account_id=account
            )
            for connection, account in (
                (bpi, home.shared),
                (bpi, home.savings),
                (bpi, home.private),
                (revolut.id, hers),
                (revolut.id, theirs),
            )
        )

    # The joint account.
    weekly = await add(home, "-50.00", 3, description="PINGO DOCE")
    rent_paid = await add(home, "-1200.00", 1)
    rent_back = await add(home, "600.00", 2)  # a repayment: lowers Rent
    await add(home, "2000.00", 1)
    await add(home, "-30.00", 4)
    overridden = await add(home, "-20.00", 5)  # uncategorized, overridden to income
    overridden_category = await add(home, "-15.00", 6)  # in Groceries, overridden to income
    foreign = await add(home, "-40.00", 7, currency="XTQ")  # 10 euros
    await add(home, "-7.00", 8, currency="XTN")  # no rate
    await add(home, "-5.00", 9, status=TransactionStatus.PENDING)
    lone_transfer = await add(home, "-60.00", 10)  # overridden to a transfer
    september = await add(home, "-80.00", 0, on=date(2026, 9, 15))
    # Into the pot and back; to the owner's private account; the member's into the pot.
    to_pot = await add(home, "-300.00", 12)
    into_pot = await add(home, "300.00", 12, account=home.savings)
    from_pot = await add(home, "-50.00", 20, account=home.savings)
    back = await add(home, "50.00", 20)
    to_private = await add(home, "-100.00", 15)
    on_private = await add(home, "100.00", 15, account=home.private)
    their_out = await add(home, "-200.00", 5, account=theirs)
    their_in = await add(home, "200.00", 5, account=home.savings)
    # The pot's own spending, the private accounts, the member's other one, a hidden one.
    pot_spends = await add(home, "-120.00", 14, account=home.savings)
    private_groceries = await add(home, "-75.00", 16, account=home.private)
    private_big = await add(home, "-999.00", 17, account=home.private)
    hers_one = await add(home, "-44.00", 18, account=hers)
    hers_two = await add(home, "-6.00", 19, account=hers)
    their_groceries = await add(home, "-25.00", 6, account=theirs)
    await add(home, "-10.00", 0, on=date(2026, 9, 3), account=hidden)

    def categorized(
        transaction: uuid.UUID,
        category: uuid.UUID,
        source: Source = Source.MANUAL,
        *,
        by: uuid.UUID = owner,
    ) -> CategoryAssignment:
        return CategoryAssignment(
            user_id=by, transaction_id=transaction, category_id=category, source=source
        )

    def annotated(
        transaction: uuid.UUID, *, by: uuid.UUID = owner, **fields: Any
    ) -> TransactionAnnotation:
        return TransactionAnnotation(user_id=by, transaction_id=transaction, **fields)

    def override(
        transaction: uuid.UUID, kind: TransactionKind, *, by: uuid.UUID = owner
    ) -> TransactionAnnotation:
        return annotated(transaction, by=by, kind_override=kind, kind_source=Source.MANUAL)

    def paired(outgoing: uuid.UUID, incoming: uuid.UUID, *, by: uuid.UUID = owner) -> Transfer:
        return Transfer(user_id=by, outgoing_id=outgoing, incoming_id=incoming, source=Source.AUTO)

    her_groceries = home.member_categories["Groceries"]
    her_pharmacy = home.member_categories["Pharmacy"]
    await save(
        categorized(weekly, groceries),
        categorized(rent_paid, rent, Source.RULE),
        categorized(rent_back, rent),
        categorized(overridden_category, groceries),
        categorized(foreign, groceries),
        categorized(september, groceries),
        categorized(pot_spends, groceries),
        categorized(private_groceries, groceries),
        categorized(their_groceries, her_groceries, by=member),
        categorized(to_pot, groceries),  # ignored: the pot's category wins
        annotated(weekly, counterparty_id=merchant.id, tags=["food"], note="weekly shop"),
        override(overridden, TransactionKind.INCOME),
        override(overridden_category, TransactionKind.INCOME),
        override(lone_transfer, TransactionKind.TRANSFER),
        annotated(private_groceries, counterparty_id=merchant.id),
        annotated(hers_one, by=member, counterparty_id=her_merchant.id),
        annotated(hers_two, by=member, counterparty_id=her_merchant.id),
        # What the member decided about the same joint transactions.
        categorized(weekly, her_pharmacy, by=member),
        annotated(weekly, by=member, counterparty_id=her_merchant.id, tags=["hers"], note="hers"),
        categorized(pot_spends, her_groceries, by=member),
        override(rent_paid, TransactionKind.TRANSFER, by=member),
        paired(to_pot, into_pot, by=member),
        paired(to_pot, into_pot),
        paired(from_pot, back),
        paired(to_private, on_private),
        paired(their_out, their_in, by=member),
    )
    await save(
        *(
            BalanceSnapshot(
                account_id=account,
                balance_type=balance_type,
                amount=Decimal(amount),
                currency="EUR",
                reference_date=date(2026, 10, day),
                fetched_at=datetime(2026, 10, day, 12, tzinfo=UTC),
            )
            for account, balance_type, amount, day in (
                (home.shared, "ITAV", "500.00", 20),
                (home.shared, "CLBD", "520.00", 20),
                (home.shared, "ITAV", "600.00", 21),
                (home.shared, "CLBD", "610.00", 21),
                (home.shared, "XXXX", "1.00", 21),
                (home.private, "CLBD", "100.00", 21),
                (home.savings, "ITAV", "180.00", 21),
                (hers, "ITAV", "44.00", 21),
                (hidden, "CLBD", "10.00", 21),
            )
        ),
        *(
            RecurringSeries(
                user_id=by,
                account_id=account,
                match_key=name.lower(),
                name=name,
                cadence=Cadence.MONTHLY,
                kind=TransactionKind.EXPENSE,
                expected_amount=Decimal("-9.99"),
                currency="EUR",
                occurrences=3,
                first_seen_on=date(2026, 8, 1),
                last_seen_on=date(2026, 10, 1),
                next_expected_on=date(2026, 11, 1),
                status=RecurringStatus.ACTIVE,
                review=review,
            )
            for by, account, name, review in (
                (owner, home.shared, "Netflix", Review.CONFIRMED),
                (owner, home.private, "Gym", Review.SUGGESTED),
                (member, hers, "Spotify", Review.CONFIRMED),
                (owner, home.shared, "Jornal", Review.DISMISSED),
                (member, home.shared, "Netflix", Review.SUGGESTED),
            )
        ),
    )
    # Payments split with other people, one without an exchange rate, and debts settled.
    rita = Person(user_id=owner, name="Rita")
    hugo = Person(user_id=member, name="Hugo")
    await save(rita, hugo)

    def split(by: uuid.UUID, of: uuid.UUID, total: str, currency: str = "EUR") -> Split:
        return Split(
            user_id=by,
            transaction_id=of,
            title="Dinner",
            on=date(2026, 10, 9),
            total=Decimal(total),
            currency=currency,
            method=SplitMethod.EQUAL,
        )

    def settled(
        person: Person, method: SettlementMethod, amount: str, category: uuid.UUID | None = None
    ) -> Settlement:
        return Settlement(
            user_id=person.user_id,
            person_id=person.id,
            method=method,
            amount=Decimal(amount),
            on=date(2026, 10, 20),
            category_id=category,
        )

    splits = [
        (split(owner, private_groceries, "10.00"), rita, "3.33"),
        (split(owner, foreign, "40.00", "XTQ"), rita, "4.00"),
        (split(owner, private_big, "10.00"), rita, "2.50"),
        (split(member, hers_one, "10.00"), hugo, "1.25"),
    ]
    await save(*(entry for entry, _, _ in splits))
    await save(
        *(
            SplitShare(split_id=entry.id, person_id=person.id, amount=Decimal(amount))
            for entry, person, amount in splits
        ),
        settled(rita, SettlementMethod.CASH, "1.00"),
        settled(rita, SettlementMethod.WRITE_OFF, "2.22", groceries),
        settled(hugo, SettlementMethod.WRITE_OFF, "0.75", her_groceries),
    )
    # What somebody else paid, and a group.
    taxi = split(owner, private_big, "8.50")
    taxi.transaction_id, taxi.paid_by, taxi.category_id = None, rita.id, groceries
    theirs_too = split(member, hers_one, "3.10")
    theirs_too.transaction_id, theirs_too.paid_by = None, hugo.id
    theirs_too.category_id = home.member_categories["Groceries"]
    home_group = SplitGroup(user_id=owner, name="Home")
    await save(taxi, theirs_too, home_group)
    await save(
        SplitShare(split_id=taxi.id, person_id=rita.id, amount=Decimal("8.50")),
        SplitShare(split_id=theirs_too.id, person_id=hugo.id, amount=Decimal("3.10")),
        SplitGroupMember(group_id=home_group.id, person_id=rita.id),
    )
    # Bank payments that settle: all of one, part of one with a category, one in
    # another currency, and one to the person. And money back for a split payment.
    paid_all = await add(home, "20.00", 21, account=home.private)
    paid_part = await add(home, "50.00", 21, account=home.private)
    paid_foreign = await add(home, "12.00", 7, account=home.private, currency="XTQ")
    paid_them = await add(home, "-8.00", 22, account=home.private)
    refund = await add(home, "6.00", 23, account=home.private)
    money_back = split(owner, refund, "6.00")
    money_back.refund_of = splits[0][0].id
    await save(money_back)
    await save(
        SplitShare(split_id=money_back.id, person_id=rita.id, amount=Decimal("1.99")),
        *(
            Settlement(
                user_id=owner,
                person_id=rita.id,
                method=SettlementMethod.BANK,
                amount=Decimal(amount),
                on=date(2026, 10, 21),
                transaction_id=of,
                transaction_amount=Decimal(of_it),
            )
            for of, amount, of_it in (
                (paid_all, "20.00", "20.00"),
                (paid_part, "15.00", "15.00"),
                (paid_foreign, "1.00", "4.00"),
                (paid_them, "-8.00", "-8.00"),
            )
        ),
        CategoryAssignment(
            user_id=owner, transaction_id=refund, category_id=groceries, source=Source.MANUAL
        ),
    )
    # The overall budget, a group's and a sub-limit inside it, changed from October on.
    overall = Budget(user_id=owner, category_id=None, rollover=True)
    group = Budget(user_id=owner, category_id=food, overspend=Overspend.CARRY)
    sub = Budget(user_id=owner, category_id=groceries, rollover=True)
    her_overall = Budget(user_id=member, category_id=None)
    her_group = Budget(user_id=member, category_id=home.member_categories["Food"])
    await save(overall, group, sub, her_overall, her_group)
    await save(
        BudgetLimit(budget_id=overall.id, starts_on=SEPTEMBER, amount=Decimal(1000)),
        BudgetLimit(budget_id=group.id, starts_on=SEPTEMBER, amount=Decimal(200)),
        BudgetLimit(budget_id=group.id, starts_on=OCTOBER, amount=Decimal(150)),
        BudgetLimit(budget_id=her_overall.id, starts_on=SEPTEMBER, amount=Decimal(777)),
        BudgetLimit(budget_id=her_group.id, starts_on=SEPTEMBER, amount=Decimal(70)),
        BudgetLimit(budget_id=sub.id, starts_on=SEPTEMBER, amount=Decimal(100)),
    )
    return Data(
        hers=hers,
        hidden=hidden,
        owner_private={
            on_private,
            private_groceries,
            private_big,
            paid_all,
            paid_part,
            paid_foreign,
            paid_them,
            refund,
        },
        member_private={hers_one, hers_two},
    )

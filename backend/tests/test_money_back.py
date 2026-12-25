"""Money back (ADR-0012): bank payments that settle debts, refunds of split payments, and the
suggestions of who paid."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from people import Home, add, api, refresh
from sqlalchemy import delete, func, select
from test_splits import equally, get, person, refused, send, the_month

from hubnisio.core.db import get_sessionmaker
from hubnisio.finance.models import PersonName, Transaction, Transfer
from hubnisio.finance.splits import Entry, refund_shares
from hubnisio.finance.splits_match import Debtor, Part, Payment, Suggestion, open_parts, suggest

TODAY = date.today()


def amounts(*values: str) -> list[Decimal]:
    return [Decimal(value) for value in values]


def test_a_refund_is_shared_as_the_payment_was() -> None:
    def shared(total: str, shares: list[str], *refunds: str) -> list[list[str]]:
        divided = refund_shares(Decimal(total), amounts(*shares), amounts(*refunds))
        return [[str(amount) for amount in row] for row in divided]

    assert shared("10.00", ["3.33", "3.33"], "5.00") == [["1.66", "1.66"]]
    # All of it back, in pieces: nobody is left owing a cent.
    assert shared("10.00", ["3.33", "3.33"], "5.00", "5.00") == [["1.66", "1.66"], ["1.67", "1.67"]]
    # Nothing of it was the user's: every cent is the others'.
    assert shared("10.00", ["3.34", "3.33", "3.33"], "1.00") == [["0.34", "0.33", "0.33"]]


def test_the_oldest_debts_are_paid_first() -> None:
    def entry(day: int, amount: str | None) -> Entry:
        return Entry(date(2026, 10, day), None, Decimal(amount) if amount else None)

    entries = [entry(9, "-25"), entry(5, "20"), entry(1, "10"), entry(7, "8"), entry(8, None)]
    assert open_parts(entries) == [
        Part(date(2026, 10, 5), Decimal(5)),
        Part(date(2026, 10, 7), Decimal(8)),
    ]
    assert open_parts([entry(1, "10"), entry(2, "-12")]) == []


ANA, RUI = uuid.uuid4(), uuid.uuid4()


def owes(who: uuid.UUID, *parts: str, name: str | None = None, day: int = 1) -> Debtor:
    return Debtor(
        who,
        [Part(date(2026, 10, day), Decimal(part)) for part in parts],
        frozenset({name} if name else ()),
    )


def paid(amount: str, sender: str = "", day: int = 10) -> Payment:
    return Payment(uuid.uuid4(), date(2026, 10, day), Decimal(amount), sender)


def test_suggestions_need_one_clear_match() -> None:
    def who(debtors: list[Debtor], *payments: Payment) -> list[tuple[int, uuid.UUID]]:
        ids = [payment.id for payment in payments]
        found = suggest(debtors, payments, set())
        return [(ids.index(one.transaction_id), one.person_id) for one in found]

    ana = owes(ANA, "10", "20", "5", "1")
    # Everything, one part, or a few together. Not just any amount.
    for amount in ("36", "20", "15"):
        assert who([ana], paid(amount)) == [(0, ANA)]
    assert who([ana], paid("13")) == []
    # Before the debt, it can't be paying it.
    assert who([owes(ANA, "10", day=11)], paid("10")) == []
    # Two people owe the same: only a known name tells.
    assert who([owes(ANA, "10"), owes(RUI, "10")], paid("10")) == []
    both = [owes(ANA, "10", name="ana s"), owes(RUI, "10")]
    assert who(both, paid("10", "ana s")) == [(0, ANA)]
    # A name known as somebody else's is never a third person's.
    assert who([owes(ANA, "10"), owes(RUI, name="rui p")], paid("10", "rui p")) == []
    # Two payments for one debt: neither, unless one has the name.
    assert who([owes(ANA, "10")], paid("10"), paid("10")) == []
    named = owes(ANA, "10", name="ana s")
    assert who([named], paid("10"), paid("10", "ana s")) == [(1, ANA)]
    refused_one = paid("10")
    assert suggest([named], [refused_one], {(refused_one.id, ANA)}) == []
    assert suggest([named], [refused_one], set()) == [Suggestion(refused_one.id, ANA)]


async def settle(client: httpx.AsyncClient, payment: uuid.UUID, who: str, amount: str) -> Any:
    body = {"person_id": who, "amount": amount}
    return await send(client, "POST", f"transactions/{payment}/settlements", body)


@pytest.mark.anyio
async def test_the_bank_agrees_with_money_back(home: Home) -> None:
    """The change in the bank is income, less spending, less what others came to owe."""
    dinner = await add(home, "-100.00", 3, account=home.private)
    from_ana = await add(home, "50.00", 8, account=home.private, counterparty="ANA SILVA")
    back = await add(home, "30.00", 9, account=home.private)
    to_rui = await add(home, "-12.00", 10, account=home.private)
    await refresh(home)
    bank = Decimal("-32.00")
    async with api(home.owner) as client:
        groceries = {"category_id": str(home.categories["Groceries"])}
        await send(client, "PATCH", f"transactions/{dinner}", groceries)
        before = await the_month(client)
        ana, rui = await person(client, "Ana"), await person(client, "Rui")

        async def check() -> tuple[Decimal, Decimal]:
            income, spending = await the_month(client)
            assert bank == income - spending - Decimal((await get(client, "splits"))["net"])
            return income, spending

        split = await send(client, "PUT", f"transactions/{dinner}/split", equally(ana, rui))
        assert await check() == (80, Decimal("45.34"))
        # Part of what Ana sent: the rest stays income.
        seen = await settle(client, from_ana, ana, "33.33")
        assert (seen["own_amount"], seen["kind"]) == ("16.6700", "income")
        assert [one["name"] for one in seen["settles"]] == ["Ana"]
        assert await check() == (Decimal("46.67"), Decimal("45.34"))
        # The shop gave some back: everyone's share of it, in the payment's category.
        split_id = split["split"]["id"]
        [offered] = await get(client, f"transactions/{back}/refundable")
        assert (offered["split_id"], offered["left"]) == (split_id, "100.0000")
        seen = await send(client, "PUT", f"transactions/{back}/refund", {"split_id": split_id})
        assert Decimal(seen["own_amount"]) == Decimal("10.02")
        assert (seen["category"]["name"], seen["split"]["refund_of"]) == ("Groceries", split_id)
        assert await check() == (Decimal("16.67"), Decimal("35.32"))
        # The user pays Rui: he now owes that too, and it isn't spending.
        seen = await settle(client, to_rui, rui, "12.00")
        assert (Decimal(seen["own_amount"]), seen["kind"]) == (0, "transfer")
        assert await check() == (Decimal("16.67"), Decimal("23.32"))
        for kind, count in (("transfer", 1), ("expense", 2), ("income", 1)):
            found = await get(client, "transactions", kind=kind)
            assert len(found["items"]) == count, kind
        month = await get(client, "insights/spending/month", month="2026-10-01")
        assert Decimal(str(month["total"])) == Decimal("23.32")

        # Changing the split shares the refund again.
        await send(client, "PUT", f"transactions/{dinner}/split", equally(ana))
        await check()
        detail = await get(client, f"splits/people/{ana}")
        assert Decimal(detail["person"]["balance"]) == 50 - 15 - Decimal("33.33")
        # Undone, everything is as it was.
        for id_ in (ana, rui):
            for entry in (await get(client, f"splits/people/{id_}"))["entries"]:
                if entry["settlement_id"]:
                    await send(client, "DELETE", f"splits/settlements/{entry['settlement_id']}")
        await send(client, "DELETE", f"splits/{split_id}")
        assert Decimal((await get(client, "splits"))["net"]) == 0
        income, spending = await the_month(client)
        # The refund keeps the category it took: it lowers that spending, as the bank's row does.
        assert (income, spending) == (before[0] - 30, before[1] - 30)


@pytest.mark.anyio
async def test_what_can_settle(home: Home) -> None:
    joint = await add(home, "10.00", 4)
    pair = [
        await add(home, "-25.00", 4, account=home.private),
        await add(home, "25.00", 4),
    ]
    payment = await add(home, "20.00", 5, account=home.private)
    dinner = await add(home, "-20.00", 3, account=home.private)
    nowhere = await add(home, "20.00", 5, account=home.private, currency="XTZ")
    await refresh(home)
    async with api(home.owner) as client:
        ana, rui = await person(client, "Ana"), await person(client, "Rui")
        split = await send(client, "PUT", f"transactions/{dinner}/split", equally(ana))

        async def no(id_: uuid.UUID, who: str, amount: str) -> None:
            body = {"person_id": who, "amount": amount}
            assert await refused(client, "POST", f"transactions/{id_}/settlements", body) == 422

        for id_ in (joint, pair[0], dinner, nowhere):
            await no(id_, ana, "1")
        await no(payment, ana, "20.01")
        await settle(client, payment, ana, "15")
        await no(payment, rui, "5.01")
        # Two people in one payment, and again for the same person changes how much.
        await settle(client, payment, rui, "5")
        await settle(client, payment, ana, "10")
        [seen] = [
            one for one in (await get(client, "transactions"))["items"] if one["id"] == str(payment)
        ]
        assert Decimal(seen["own_amount"]) == 5
        # What settles can't be a transfer, a refund or split.
        refund = {"split_id": split["split"]["id"]}
        assert await refused(client, "PUT", f"transactions/{payment}/refund", refund) == 422
        kind = {"kind": "transfer"}
        assert await refused(client, "PATCH", f"transactions/{payment}", kind) == 409
        by_hand = {"method": "bank", "amount": "1", "on": "2026-10-10"}
        assert await refused(client, "POST", f"splits/people/{ana}/settlements", by_hand) == 422
        # A refund can't be more than the payment.
        more = await add(home, "20.01", 6, account=home.private)
        assert await get(client, f"transactions/{more}/refundable") == []
        assert await refused(client, "PUT", f"transactions/{more}/refund", refund) == 422
        # Its payment gone, the debt stays paid.
        balance = (await get(client, f"splits/people/{ana}"))["person"]["balance"]
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(delete(Transaction).where(Transaction.id == payment))
        detail = await get(client, f"splits/people/{ana}")
        assert detail["person"]["balance"] == balance
        assert [e["transaction_id"] for e in detail["entries"] if e["settlement_id"]] == [None]


@pytest.mark.anyio
async def test_transfer_matching_leaves_settling_payments_alone(home: Home) -> None:
    payment = await add(home, "55.00", 4, account=home.private)
    async with api(home.owner) as client:
        await settle(client, payment, await person(client, "Ana"), "55")
    await add(home, "-55.00", 5)
    await refresh(home)
    async with get_sessionmaker()() as session:
        pairs = select(func.count()).where(Transfer.incoming_id == payment)
        assert await session.scalar(pairs) == 0


@pytest.mark.anyio
async def test_suggesting_finding_and_remembering(home: Home) -> None:
    def ago(days: int) -> date:
        return TODAY - timedelta(days=days)

    def there(amount: str, days: int, name: str | None = None) -> Any:
        return add(home, amount, 1, on=ago(days), account=home.private, counterparty=name)

    dinner = await there("-40.00", 20)
    first = await there("20.00", 10, "ANA M SILVA 123")
    other = await there("7.00", 9, "LOJA")
    async with api(home.owner) as client:
        assert await get(client, "splits/suggestions") == []
        ana = await person(client, "Ana")
        await send(client, "PUT", f"transactions/{dinner}/split", equally(ana))
        [one] = await get(client, "splits/suggestions")
        assert (one["transaction"]["id"], one["name"]) == (str(first), "Ana")
        found = await get(client, f"splits/people/{ana}/payments")
        assert [payment["id"] for payment in found] == [str(first), str(other)]
        # "Not this" is remembered, but it can still be found by hand.
        body = {"transaction_id": str(first), "person_id": ana}
        await send(client, "POST", "splits/dismissals", body)
        await send(client, "POST", "splits/dismissals", body)
        assert await get(client, "splits/suggestions") == []
        assert len(await get(client, f"splits/people/{ana}/payments")) == 2
        await settle(client, first, ana, "20")
        # Even now, so what's found is still money in.
        assert [p["id"] for p in await get(client, f"splits/people/{ana}/payments")] == [str(other)]

        async def names() -> list[str]:
            async with get_sessionmaker()() as session:
                query = select(PersonName.name).where(PersonName.person_id == uuid.UUID(ana))
                return list(await session.scalars(query))

        assert await names() == ["ana m silva"]
        # Next time her name decides between her and somebody who owes the same.
        for day, who in ((8, ana), (7, await person(client, "Rui"))):
            await send(
                client, "PUT", f"transactions/{await there('-30.00', day)}/split", equally(who)
            )
        again = await there("15.00", 2, "Ana M. Silva 456")
        nameless = await there("15.00", 1)
        [one] = await get(client, "splits/suggestions")
        assert (one["transaction"]["id"], one["person_id"]) == (str(again), ana), nameless
        # Undoing the link forgets the name.
        detail = await get(client, f"splits/people/{ana}")
        [settled] = [e["settlement_id"] for e in detail["entries"] if e["settlement_id"]]
        await send(client, "DELETE", f"splits/settlements/{settled}")
        assert await names() == []

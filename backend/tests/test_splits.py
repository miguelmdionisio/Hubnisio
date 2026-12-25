"""Payments split with other people (ADR-0012): only the user's own part is spending, and what the
others owe is worked out from their parts and what they settled."""

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from people import Home, add, api, refresh
from sqlalchemy import delete, select, update

from hubnisio.core.db import get_sessionmaker
from hubnisio.finance.models import (
    AccountOwner,
    SplitMethod,
    Transaction,
    TransactionStatus,
    Transfer,
)
from hubnisio.finance.splits import CannotDivide, Wanted, divide

pytestmark = pytest.mark.anyio

OCTOBER = {"months": 1, "until": "2026-10-01"}


def parts(total: str, method: SplitMethod, own: int, *others: Wanted) -> list[str]:
    return [str(amount) for amount in divide(Decimal(total), method, own, others)]


def one(amount: str | None = None, n: int = 1) -> Wanted:
    return Wanted(uuid.uuid4(), Decimal(amount) if amount else None, n)


def test_dividing_leaves_the_odd_cents_to_the_payer() -> None:
    assert parts("10.00", SplitMethod.EQUAL, 1, one(), one()) == ["3.33", "3.33"]
    assert parts("10.00", SplitMethod.PARTS, 2, one(n=1)) == ["3.33"]
    # Nothing of it the user's: the others have every cent.
    assert parts("10.00", SplitMethod.PARTS, 0, one(), one(), one()) == ["3.34", "3.33", "3.33"]
    assert parts("10.00", SplitMethod.AMOUNTS, 1, one("10.00")) == ["10.00"]
    for wrong in (
        (SplitMethod.AMOUNTS, one("6"), one("5")),
        (SplitMethod.AMOUNTS, one()),
        (SplitMethod.PARTS, one(n=1), one(n=99), one(n=99)),
    ):
        with pytest.raises(CannotDivide):
            divide(Decimal("0.05"), wrong[0], 1, wrong[1:])


async def get(client: httpx.AsyncClient, path: str, **params: Any) -> Any:
    response = await client.get(f"/api/finance/{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def send(client: httpx.AsyncClient, method: str, path: str, body: Any = None) -> Any:
    response = await client.request(method, f"/api/finance/{path}", json=body)
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.content else None


async def refused(client: httpx.AsyncClient, method: str, path: str, body: Any = None) -> int:
    response = await client.request(method, f"/api/finance/{path}", json=body)
    assert response.status_code >= 400, response.text
    return response.status_code


async def person(client: httpx.AsyncClient, name: str) -> str:
    return (await send(client, "POST", "splits/people", {"name": name}))["id"]


def equally(*people: str) -> dict[str, Any]:
    return {"method": "equal", "shares": [{"person_id": id_} for id_ in people]}


async def the_month(client: httpx.AsyncClient) -> tuple[Decimal, Decimal]:
    [month] = (await get(client, "insights/cash-flow", **OCTOBER))["months"]
    return Decimal(month["income"]), Decimal(month["spending"])


async def test_the_bank_agrees_to_the_cent(home: Home) -> None:
    """What the bank changed by is income, less spending, less what others came to owe."""
    dinner = await add(home, "-100.00", 3, account=home.private, description="TASCA")
    taxi = await add(home, "-10.01", 4, account=home.private)
    tickets = await add(home, "-60.00", 5, account=home.private)
    await add(home, "-7.77", 6, account=home.private)
    await add(home, "1500.00", 1, account=home.private)
    bank = Decimal("1500.00") - Decimal("100.00") - Decimal("10.01") - Decimal("60.00")
    bank -= Decimal("7.77")
    await refresh(home)
    async with api(home.owner) as client:
        before = await the_month(client)
        assert before == (Decimal("1500.00"), Decimal("177.78"))
        ana, rui = await person(client, "Ana"), await person(client, "Rui")
        split = await send(client, "PUT", f"transactions/{dinner}/split", equally(ana, rui))
        assert Decimal(split["own_amount"]) == Decimal("-33.34")
        assert [share["name"] for share in split["split"]["shares"]] == ["Ana", "Rui"]
        await send(
            client,
            "PUT",
            f"transactions/{taxi}/split",
            {"method": "parts", "own_parts": 2, "shares": [{"person_id": ana, "parts": 1}]},
        )
        await send(
            client,
            "PUT",
            f"transactions/{tickets}/split",
            {"method": "amounts", "shares": [{"person_id": rui, "amount": "60.00"}]},
        )

        async def check(cash: str = "0") -> Decimal:
            income, spending = await the_month(client)
            owed = Decimal((await get(client, "splits"))["net"])
            # Cash paid back lowers the debt without passing through the bank.
            assert bank == income - spending - owed - Decimal(cash)
            return spending

        assert await check() == Decimal("33.34") + Decimal("6.68") + 0 + Decimal("7.77")
        # Paid back in cash: neither income nor spending.
        cash = {"method": "cash", "amount": "20.00", "on": "2026-10-10"}
        await send(client, "POST", f"splits/people/{ana}/settlements", cash)
        spent = await check(cash="20.00")
        # Written off: spending on that day, in its category.
        groceries = str(home.categories["Groceries"])
        write_off = {
            "method": "write_off",
            "amount": "3.33",
            "on": "2026-10-12",
            "category_id": groceries,
        }
        left = await send(client, "POST", f"splits/people/{ana}/settlements", write_off)
        assert Decimal(left["balance"]) == Decimal("33.33") + Decimal("3.33") - 20 - Decimal("3.33")
        assert await check(cash="20.00") == spent + Decimal("3.33")

        month = await get(client, "insights/spending/month", month="2026-10-01")
        assert Decimal(str(month["total"])) == spent + Decimal("3.33")
        # Undone, everything is as it was.
        detail = await get(client, f"splits/people/{ana}")
        for entry in detail["entries"]:
            if entry["settlement_id"]:
                await send(client, "DELETE", f"splits/settlements/{entry['settlement_id']}")
        for id_ in (ana, rui):
            for entry in (await get(client, f"splits/people/{id_}"))["entries"]:
                await send(client, "DELETE", f"splits/{entry['split_id']}")
        assert await the_month(client) == before
        assert Decimal((await get(client, "splits"))["net"]) == 0


async def test_what_can_be_split(home: Home) -> None:
    ours = await add(home, "-10.00", 1)  # on the joint account
    money_in = await add(home, "10.00", 2, account=home.private)
    pending = await add(home, "-10.00", 3, account=home.private, status=TransactionStatus.PENDING)
    payment = await add(home, "-10.00", 4, account=home.private)
    lunch = await add(home, "-10.00", 5, account=home.private)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        for wrong in (ours, money_in, pending):
            assert await refused(client, "PUT", f"transactions/{wrong}/split", equally(ana)) == 422
        path = f"transactions/{payment}/split"
        assert await refused(client, "PUT", path, equally(ana, ana)) == 422
        assert await refused(client, "PUT", path, equally(str(uuid.uuid4()))) == 404
        too_much = {"method": "amounts", "shares": [{"person_id": ana, "amount": "10.01"}]}
        assert await refused(client, "PUT", path, too_much) == 422

        split = await send(client, "PUT", path, equally(ana))
        # A split payment isn't a transfer, by hand either.
        kind = {"kind": "transfer"}
        assert await refused(client, "PATCH", f"transactions/{payment}", kind) == 409
        await send(client, "PATCH", f"transactions/{lunch}", kind)
        assert await refused(client, "PUT", f"transactions/{lunch}/split", equally(ana)) == 422

        # Archived, they keep their splits but join no new one.
        await send(client, "PATCH", f"splits/people/{ana}", {"archived": True})
        await send(client, "PATCH", f"transactions/{lunch}", {"kind": None})
        assert await refused(client, "PUT", f"transactions/{lunch}/split", equally(ana)) == 422
        await send(client, "PUT", path, equally(ana))
        assert await refused(client, "DELETE", f"splits/people/{ana}") == 409
        await send(client, "DELETE", f"splits/{split['split']['id']}")
        await send(client, "DELETE", f"splits/people/{ana}")
        assert (await get(client, "splits"))["people"] == []


async def test_people_and_settlements_are_checked(home: Home) -> None:
    payment = await add(home, "-10.00", 4, account=home.private)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        assert await refused(client, "POST", "splits/people", {"name": " ana "}) == 409
        await send(client, "PATCH", f"splits/people/{ana}", {"name": "ANA"})
        await send(client, "PUT", f"transactions/{payment}/split", equally(ana))
        path = f"splits/people/{ana}/settlements"
        on = {"on": "2026-10-10"}
        food, salary = str(home.categories["Groceries"]), str(home.categories["Salary"])
        for wrong in (
            {"method": "cash", "amount": "0"},
            {"method": "cash", "amount": "1", "category_id": food},
            {"method": "write_off", "amount": "5.01", "category_id": food},
            {"method": "write_off", "amount": "-1", "category_id": food},
            {"method": "write_off", "amount": "5"},
            {"method": "write_off", "amount": "5", "category_id": salary},
        ):
            assert await refused(client, "POST", path, wrong | on) == 422, wrong
        # Paying more than the debt leaves credit, and the user can pay it back.
        paid = await send(client, "POST", path, {"method": "cash", "amount": "8"} | on)
        assert Decimal(paid["balance"]) == -3
        overview = await get(client, "splits")
        assert Decimal(overview["you_owe"]) == 3
        paid = await send(client, "POST", path, {"method": "cash", "amount": "-3"} | on)
        assert Decimal(paid["balance"]) == 0


async def test_transfer_matching_leaves_split_payments_alone(home: Home) -> None:
    out = await add(home, "-55.00", 4, account=home.private)
    async with api(home.owner) as client:
        await send(client, "PUT", f"transactions/{out}/split", equally(await person(client, "Ana")))
    await add(home, "55.00", 5)
    await refresh(home)
    async with get_sessionmaker()() as session:
        assert await session.scalar(select(Transfer.id).where(Transfer.outgoing_id == out)) is None


async def test_debts_outlive_their_payment(home: Home) -> None:
    payment = await add(home, "-10.00", 4, account=home.private, description="TASCA")
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        await send(client, "PUT", f"transactions/{payment}/split", equally(ana))
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(delete(Transaction).where(Transaction.id == payment))
        detail = await get(client, f"splits/people/{ana}")
        assert Decimal(detail["person"]["balance"]) == 5
        [entry] = detail["entries"]
        assert (entry["title"], entry["transaction_id"]) == ("TASCA", None)
        assert (await the_month(client))[1] == 0


async def test_each_owner_has_their_own_view(home: Home) -> None:
    """A split on an account that later became joint is the owner's own: the other sees all of
    the payment and nobody's name."""
    payment = await add(home, "-10.00", 4, account=home.private)
    async with api(home.owner) as client:
        await send(
            client, "PUT", f"transactions/{payment}/split", equally(await person(client, "Ana"))
        )
    async with get_sessionmaker()() as session, session.begin():
        session.add(AccountOwner(account_id=home.private, user_id=home.member.user_id))
    async with api(home.member) as client:
        [seen] = (await get(client, "transactions"))["items"]
        assert (seen["own_amount"], seen["split"]) == (seen["amount"], None)
        assert (await the_month(client))[1] == 10
        assert (await get(client, "splits"))["people"] == []


async def test_a_pot_cannot_be_split(home: Home) -> None:
    payment = await add(home, "-10.00", 4, account=home.private)
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            update(AccountOwner).where(AccountOwner.account_id == home.private).values(is_pot=True)
        )
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        assert await refused(client, "PUT", f"transactions/{payment}/split", equally(ana)) == 422


def paid(who: str, amount: str, category: object, **more: str) -> dict[str, str]:
    entry = {"person_id": who, "title": "Taxi", "on": "2026-10-08", "amount": amount}
    return entry | {"category_id": str(category)} | more


async def test_what_somebody_else_paid(home: Home) -> None:
    """The user's part is spending on its day, and paying it back isn't spending again."""
    shop = await add(home, "-30.00", 3, account=home.private)
    back = await add(home, "-8.50", 20, account=home.private)
    groceries, food = home.categories["Groceries"], home.categories["Food"]
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        await send(client, "PATCH", f"transactions/{shop}", {"category_id": str(groceries)})
        settles = {"person_id": ana, "amount": "8.50"}
        await send(client, "POST", f"transactions/{back}/settlements", settles)
        assert (await the_month(client))[1] == 30
        owed = await send(client, "POST", "splits/paid-by-others", paid(ana, "8.50", groceries))
        assert Decimal(owed["balance"]) == 0
        assert (await the_month(client))[1] == Decimal("38.50")

        # A category's rows add up to its total, and so do its group's.
        [split] = [e for e in (await get(client, f"splits/people/{ana}"))["entries"] if e["title"]]
        assert (split["paid_by_them"], Decimal(split["amount"])) == (True, Decimal("-8.50"))
        lent = {"method": "cash", "amount": "-2.00", "on": "2026-10-09"}
        await send(client, "POST", f"splits/people/{ana}/settlements", lent)
        write_off = {"method": "write_off", "amount": "2.00", "on": "2026-10-31"}
        write_off["category_id"] = str(groceries)
        await send(client, "POST", f"splits/people/{ana}/settlements", write_off)
        days = {"date_from": "2026-10-01", "date_to": "2026-10-31"}
        for category in (groceries, food):
            query = {"category_id": str(category)}
            month = await get(client, "insights/spending/month", month="2026-10-01", **query)
            rows = (await get(client, "transactions", **days, **query))["items"]
            others = await get(client, "splits/other-spending", **days, **query)
            assert [(o["title"], o["person"]) for o in others] == [(None, "Ana"), ("Taxi", "Ana")]
            total = sum(Decimal(o["amount"]) for o in others)
            total -= sum(Decimal(row["own_amount"]) for row in rows)
            assert Decimal(month["total"]) == total == Decimal("40.50")
            assert month["count"] == len(rows) + len(others)
        elsewhere = {"category_id": str(home.categories["Rent & mortgage"])}
        assert await get(client, "splits/other-spending", **days, **elsewhere) == []
        # One account's spending has no place for it.
        month = await get(
            client, "insights/spending/month", month="2026-10-01", account_id=str(home.private)
        )
        assert Decimal(month["total"]) == 30

        # Changed, then removed.
        path = f"splits/paid-by-others/{split['split_id']}"
        changed = await send(client, "PUT", path, paid(ana, "10.00", groceries, title="Uber"))
        assert Decimal(changed["balance"]) == Decimal("-1.50")
        assert await refused(client, "DELETE", f"categories/{groceries}") == 409
        await send(client, "DELETE", f"splits/{split['split_id']}")
        assert (await the_month(client))[1] == 32

        salary = home.categories["Salary"]
        for bad in (
            paid(ana, "1", salary),
            paid(ana, "0", groceries),
            paid(ana, "1", groceries, title="  "),
        ):
            assert await refused(client, "POST", "splits/paid-by-others", bad) == 422
        assert await refused(client, "PUT", path, paid(ana, "1", groceries)) == 404


async def test_groups_are_only_a_shortcut(home: Home) -> None:
    async with api(home.owner) as client:
        ana, rui = await person(client, "Ana"), await person(client, "Rui")

        def group(name: str, *members: tuple[str, int], own: int = 1) -> dict[str, Any]:
            who = [{"person_id": id_, "parts": parts} for id_, parts in members]
            return {"name": name, "own_parts": own, "members": who}

        house = await send(client, "POST", "splits/groups", group(" House ", (rui, 2), (ana, 1)))
        assert [(m["name"], m["parts"]) for m in house["members"]] == [("Ana", 1), ("Rui", 2)]
        assert (await get(client, "splits"))["groups"] == [house]
        assert await refused(client, "POST", "splits/groups", group("house", (ana, 1))) == 409
        assert await refused(client, "POST", "splits/groups", group("X", (ana, 1), (ana, 1))) == 422
        assert await refused(client, "POST", "splits/groups", group(" ", (ana, 1))) == 422
        path = f"splits/groups/{house['id']}"
        changed = await send(client, "PUT", path, group("House", (rui, 1), own=0))
        assert (changed["own_parts"], len(changed["members"])) == (0, 1)
        # Without anybody left it doesn't show, and its name is free.
        await send(client, "PATCH", f"splits/people/{rui}", {"archived": True})
        assert (await get(client, "splits"))["groups"] == []
        assert await refused(client, "POST", "splits/groups", group("X", (rui, 1))) == 422
        again = await send(client, "POST", "splits/groups", group("House", (ana, 1)))
        await send(client, "DELETE", f"splits/groups/{again['id']}")
        overview = await get(client, "splits")
        assert (overview["groups"], len(overview["people"])) == ([], 2)

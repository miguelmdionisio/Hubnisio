"""Payments that rules split (M11 S5, ADR-0012): once, from the day the rule was made, and never
over what the user decided."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from people import Home, add, api, refresh
from sqlalchemy import delete, select, update

from hubnisio.core.db import get_sessionmaker
from hubnisio.finance.categorize.run import after_sync
from hubnisio.finance.models import Rule, Split, Transaction

pytestmark = pytest.mark.anyio

TODAY = date.today()


async def send(client: httpx.AsyncClient, method: str, path: str, body: Any = None) -> Any:
    response = await client.request(method, f"/api/finance/{path}", json=body)
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.content else None


async def person(client: httpx.AsyncClient, name: str) -> str:
    return (await send(client, "POST", "splits/people", {"name": name}))["id"]


async def balance(client: httpx.AsyncClient, who: str) -> Decimal:
    return Decimal((await send(client, "GET", f"splits/people/{who}"))["person"]["balance"])


def thirds(*people: str) -> dict[str, Any]:
    shares = [{"person_id": who, "parts": 1} for who in people]
    return {"method": "parts", "own_parts": 2, "shares": shares, "always": True}


async def spend(home: Home, amount: str, days_ago: int = 0, **more: Any) -> uuid.UUID:
    more = {"account": home.private, "counterparty": "Netflix"} | more
    return await add(home, amount, 1, on=TODAY - timedelta(days=days_ago), **more)


async def test_always_split_like_this(home: Home) -> None:
    old, first = await spend(home, "-9.00", 30), await spend(home, "-12.00", 1)
    await refresh(home)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        out = await send(client, "PUT", f"transactions/{first}/split", thirds(ana))
        assert out["split"]["rule_id"] is None  # this one was by hand
        [rule] = [r for r in await send(client, "GET", "rules") if r["name"] == "Split Netflix"]
        assert rule["actions"][0]["from_day"] == TODAY.isoformat()
        assert await balance(client, ana) == 4  # never the past

        # What the next sync brings is split; what isn't the user's own spending isn't.
        started = datetime.now(UTC) - timedelta(minutes=1)
        new = await spend(home, "-15.00")
        await spend(home, "-15.00", account=home.shared)
        await spend(home, "15.00")
        await spend(home, "-0.01")
        other = await spend(home, "-15.00", counterparty="Worten")
        async with get_sessionmaker()() as session, session.begin():
            await after_sync(session, home.owner.user_id, started)
        assert await balance(client, ana) == 9
        listed = (await send(client, "GET", "transactions?limit=200"))["items"]
        split = {t["id"]: t["split"] for t in listed}
        assert split[str(new)]["rule_id"] == rule["id"]
        assert (split[str(other)], split[str(old)]) == (None, None)

        # Edited, it stays edited; removed, it stays removed.
        by_hand = thirds(ana) | {"method": "equal", "always": False}
        out = await send(client, "PUT", f"transactions/{new}/split", by_hand)
        assert out["split"]["rule_id"] is None
        await send(client, "POST", "rules/run")
        assert await balance(client, ana) == Decimal("11.50")
        await send(client, "DELETE", f"splits/{out['split']['id']}")
        await send(client, "POST", "rules/run")
        assert await balance(client, ana) == 4

        # Again with somebody else: one rule still, for what comes next.
        rui = await person(client, "Rui")
        await send(client, "PUT", f"transactions/{first}/split", thirds(ana, rui))
        [again] = [r for r in await send(client, "GET", "rules") if r["name"] == "Split Netflix"]
        assert (again["id"], len(again["actions"][0]["shares"])) == (rule["id"], 2)
        await spend(home, "-20.00")
        await send(client, "POST", "rules/run")
        assert (await balance(client, ana), await balance(client, rui)) == (8, 8)

        # Archived, a person is in no new split, and nor are the others.
        await send(client, "PATCH", f"splits/people/{rui}", {"archived": True})
        await spend(home, "-40.00")
        await send(client, "POST", "rules/run")
        assert await balance(client, ana) == 8
        # The rule can still be turned off, and deleting it keeps what it split.
        body = {key: again[key] for key in ("name", "match", "conditions", "actions")}
        await send(client, "PUT", f"rules/{rule['id']}", body | {"enabled": False})
        response = await client.put(f"/api/finance/rules/{rule['id']}", json=body)
        assert response.status_code == 422
        await send(client, "DELETE", f"rules/{rule['id']}")
        assert await balance(client, ana) == 8


async def test_a_rule_never_starts_in_the_past(home: Home) -> None:
    """Whatever day is sent, and also when what it matches changes or it was off."""
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        action = {"type": "split", "shares": [{"person_id": ana}], "from_day": "2020-01-01"}
        rule = {
            "name": "Mine",
            "conditions": [{"field": "description", "op": "contains", "value": "xyz"}],
            "actions": [action],
        }
        made = await send(client, "POST", "rules", rule)

        async def since(day: str, **changes: Any) -> str:
            async with get_sessionmaker()() as session, session.begin():
                actions = [made["actions"][0] | {"from_day": day}]
                await session.execute(
                    update(Rule).where(Rule.id == uuid.UUID(made["id"])).values(actions=actions)
                )
            out = await send(client, "PUT", f"rules/{made['id']}", rule | changes)
            return out["actions"][0]["from_day"]

        now = TODAY.isoformat()
        assert made["actions"][0]["from_day"] == now
        assert await since("2026-10-01", name="Renamed") == "2026-10-01"
        wider = [{"field": "description", "op": "contains", "value": "x"}]
        assert await since("2026-10-01", conditions=wider) == now
        assert await since("2026-10-01", enabled=False) == now
        assert await since("2026-10-01") == now  # back on

        twice = rule | {"actions": [action | {"shares": [{"person_id": ana}] * 2}]}
        assert (await client.post("/api/finance/rules", json=twice)).status_code == 422


async def test_a_payment_linked_again_isnt_split_twice(home: Home) -> None:
    """Deleting an account and linking it again brings its payments back as new rows."""
    await refresh(home)
    first = await spend(home, "-12.00", 1)
    await refresh(home)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        await send(client, "PUT", f"transactions/{first}/split", thirds(ana))
        gone = await spend(home, "-30.00")
        await send(client, "POST", "rules/run")
        assert await balance(client, ana) == 14
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(
                update(Split).where(Split.transaction_id == gone).values(transaction_id=None)
            )
            await session.execute(delete(Transaction).where(Transaction.id == gone))
        await spend(home, "-30.00")
        await send(client, "POST", "rules/run")
        assert await balance(client, ana) == 14


async def test_always_needs_a_merchant_and_parts(home: Home) -> None:
    nameless = await spend(home, "-12.00", counterparty=None, description="COMPRA 123")
    named = await spend(home, "-12.00")
    await refresh(home)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        fixed = {
            "method": "amounts",
            "shares": [{"person_id": ana, "amount": "5"}],
            "always": True,
        }
        for payment, body in ((nameless, thirds(ana)), (named, fixed)):
            path = f"/api/finance/transactions/{payment}/split"
            assert (await client.put(path, json=body)).status_code == 422
        assert await balance(client, ana) == 0


async def test_a_split_payment_stays_spending(home: Home) -> None:
    """Whatever a rule or a category says: else the debt would stay and the spending go."""
    dinner = await spend(home, "-12.00")
    await refresh(home)
    salary = str(home.categories["Salary"])
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        once = thirds(ana) | {"always": False}
        await send(client, "PUT", f"transactions/{dinner}/split", once)
        by_hand = {"category_id": salary}
        path = f"/api/finance/transactions/{dinner}"
        assert (await client.patch(path, json=by_hand)).status_code == 409
        for action in (
            {"type": "set_kind", "kind": "transfer"},
            {"type": "set_category", "category_id": salary},
        ):
            rule = {
                "name": "Wrong",
                "conditions": [{"field": "counterparty", "op": "equals", "value": "Netflix"}],
                "actions": [action],
            }
            await send(client, "POST", "rules", rule)
            [out] = (await send(client, "GET", "transactions"))["items"]
            assert (out["kind"], out["category"]) == ("expense", None)


async def test_a_relinked_account_gets_its_splits_back(home: Home) -> None:
    dinner, back = await spend(home, "-12.00", 3), await spend(home, "4.00", 2)
    await refresh(home)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        await send(client, "PUT", f"transactions/{dinner}/split", thirds(ana) | {"always": False})
        settles = {"person_id": ana, "amount": "4"}
        await send(client, "POST", f"transactions/{back}/settlements", settles)
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(delete(Transaction).where(Transaction.id.in_([dinner, back])))
        started = datetime.now(UTC) - timedelta(minutes=1)
        again, paid = await spend(home, "-12.00", 3), await spend(home, "4.00", 2)
        twins = [await spend(home, "-12.00", 3, counterparty="Worten")]
        async with get_sessionmaker()() as session, session.begin():
            await after_sync(session, home.owner.user_id, started, initial=True)
        listed = {t["id"]: t for t in (await send(client, "GET", "transactions"))["items"]}
        assert Decimal(listed[str(again)]["own_amount"]) == -8
        assert listed[str(paid)]["kind"] == "transfer"
        assert [listed[str(twin)]["split"] for twin in twins] == [None]
        assert await balance(client, ana) == 0


async def test_a_refund_left_with_nothing_for_others_is_let_go(home: Home) -> None:
    dinner, cent = await spend(home, "-12.00", 3), await spend(home, "0.02", 2)
    await refresh(home)
    async with api(home.owner) as client:
        ana = await person(client, "Ana")
        half = {"method": "equal", "shares": [{"person_id": ana}]}
        split = (await send(client, "PUT", f"transactions/{dinner}/split", half))["split"]["id"]
        await send(client, "PUT", f"transactions/{cent}/refund", {"split_id": split})
        tenth = {"method": "parts", "own_parts": 9, "shares": [{"person_id": ana, "parts": 1}]}
        await send(client, "PUT", f"transactions/{dinner}/split", tenth)
        async with get_sessionmaker()() as session:
            assert (
                await session.scalar(select(Split).where(Split.refund_of == uuid.UUID(split)))
                is None
            )
        assert await balance(client, ana) == Decimal("1.20")

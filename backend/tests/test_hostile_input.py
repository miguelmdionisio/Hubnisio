"""Input no page sends (M5 S6): refused, never an error page."""

import pytest
from people import Home, api

pytestmark = pytest.mark.anyio

READS = [
    ("finance/transactions", {"q": "a\x00b"}),
    ("finance/counterparties", {"q": "a\x00b"}),
    ("health/activities", {"q": "a\x00b"}),
    ("health/activities", {"cursor": "-99999999999999999999"}),
    ("health/activities/-99999999999999999999", {}),
    *(
        (path, {name: day})
        for day in ("0001-01-01", "9999-12-31")
        for path, name in (
            ("finance/insights/spending", "until"),
            ("finance/insights/spending/month", "month"),
            ("finance/insights/cash-flow", "until"),
            ("finance/investments", "until"),
            ("finance/budgets", "month"),
            ("health/activities", "to"),
            ("health/sleep/night", "date"),
        )
    ),
]


@pytest.mark.parametrize(("path", "params"), READS)
async def test_reads(home: Home, path: str, params: dict[str, str]) -> None:
    async with api(home.owner) as client:
        reply = await client.get(f"/api/{path}", params=params)
    assert reply.status_code in (400, 404, 422), reply.text


async def test_writes(home: Home) -> None:
    async with api(home.owner) as client:
        for method, path, body in (
            ("PATCH", f"finance/accounts/{home.private}", {"display_name": "a\x00b"}),
            ("POST", "finance/counterparties", {"name": "a\x00b"}),
            ("POST", "finance/categories", {"name": "a\x00b"}),
            ("POST", "people", {"name": "a\x00b", "email": "nul@example.com"}),
        ):
            reply = await client.request(method, f"/api/{path}", json=body)
            assert reply.status_code == 422, (path, reply.text)

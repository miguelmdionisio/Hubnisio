import os
import re
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from passkeys import Authenticator
from sqlalchemy import delete, func, select, update

from hubnisio.cli import bootstrap, enrol_link
from hubnisio.core import sessions
from hubnisio.core.auth import check_auth_config, get_principal, require_recent_passkey
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import (
    AuditEvent,
    AuthChallenge,
    EnrolmentLink,
    LoginSession,
    Passkey,
    PushSubscription,
    User,
)
from hubnisio.core.settings import Settings, get_settings
from hubnisio.main import ROUTERS, app

ORIGIN = "https://hub.test"
PUBLIC = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/login/options"),
    ("POST", "/api/auth/login/verify"),
    ("POST", "/api/auth/enrol/options"),
    ("POST", "/api/auth/enrol/verify"),
}


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Login required: no development user, and writes checked against the hub's origin."""
    monkeypatch.setenv("HUBNISIO_ENVIRONMENT", "production")
    monkeypatch.setenv("HUBNISIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("HUBNISIO_DEV_USER_EMAIL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def clean(migrated_database: str) -> None:
    """Rate limits count earlier tests' failures, so each test starts without them."""
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(delete(AuditEvent))
        await session.execute(delete(AuthChallenge))


@asynccontextmanager
async def browser(
    origin: str | None = ORIGIN, address: str = "127.0.0.1"
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(address, 123))
    headers = {"user-agent": "Mozilla/5.0 (iPhone) Safari/604.1"}
    if origin:
        headers["origin"] = origin
    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers=headers) as client:
        yield client


async def member() -> str:
    email = f"p-{uuid.uuid4().hex[:8]}@example.com"
    assert await bootstrap(email, "Pat") == 0
    return email


async def link_token(email: str, capsys: pytest.CaptureFixture[str], *, reset: bool = False) -> str:
    capsys.readouterr()
    assert await enrol_link(email, reset=reset) == 0
    found = re.search(rf"{ORIGIN}/enrol#(\S+)", capsys.readouterr().out)
    assert found
    return found[1]


async def enrol(
    client: httpx.AsyncClient, token: str, device: Authenticator | None = None
) -> Authenticator:
    device = device or Authenticator()
    started = await client.post("/api/auth/enrol/options", json={"token": token})
    assert started.status_code == 200, started.text
    ceremony = started.json()
    done = await client.post(
        "/api/auth/enrol/verify",
        json={
            "token": token,
            "challenge_id": ceremony["challenge_id"],
            "credential": device.create(ceremony["options"]),
        },
    )
    assert done.status_code == 204, done.text
    return device


async def sign_in(client: httpx.AsyncClient, device: Authenticator) -> httpx.Response:
    ceremony = (await client.post("/api/auth/login/options")).json()
    return await client.post(
        "/api/auth/login/verify",
        json={
            "challenge_id": ceremony["challenge_id"],
            "credential": device.get(ceremony["options"]),
        },
    )


async def age_sessions(email: str, **values: timedelta) -> None:
    """Move a member's sessions into the past."""
    async with get_sessionmaker()() as session, session.begin():
        user_id = select(User.id).where(User.email == email).scalar_subquery()
        await session.execute(
            update(LoginSession)
            .where(LoginSession.user_id == user_id)
            .values({name: datetime.now(UTC) - ago for name, ago in values.items()})
        )


DOCS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def api_routes() -> list[tuple[str, str]]:
    """Every (method, path) the app serves, but the API's docs pages (off in production)."""
    return [
        (method, context.path or "")
        for context in iter_route_contexts(app.routes)
        for method in context.methods or {"GET"}
        if context.path not in DOCS
    ]


def test_the_docs_pages_are_off_outside_development() -> None:
    code = "from hubnisio.main import app; print(app.docs_url, app.redoc_url, app.openapi_url)"
    for environment, expected in (
        ("production", "None None None"),
        ("development", "/docs /redoc /openapi.json"),
    ):
        result = subprocess.run(  # noqa: S603  # our own interpreter and code
            [sys.executable, "-c", code],
            env={**os.environ, "HUBNISIO_ENVIRONMENT": environment},
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stdout.strip() == expected


def test_everything_served_is_under_api() -> None:
    """The walk below covers what the app serves; a route outside /api would slip past it."""
    assert all(path.startswith("/api/") for _, path in api_routes())


@pytest.mark.anyio
async def test_every_route_but_login_and_health_needs_a_session(
    clean: None, production: None
) -> None:
    routes = api_routes()
    assert len(routes) > 60
    assert set(routes) >= PUBLIC
    async with browser() as client:
        for method, path in routes:
            if (method, path) in PUBLIC:
                continue
            url = re.sub(r"\{\w+\}", str(uuid.uuid4()), path)
            for cookie in ({}, {"cookie": f"{sessions.COOKIE}=not-a-session"}):
                response = await client.request(method, url, headers=cookie)
                assert response.status_code == 401, f"{method} {path}: {response.status_code}"


@pytest.mark.anyio
async def test_enrol_sign_out_and_sign_in_again(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    token = await link_token(email, capsys)
    async with browser() as client:
        device = await enrol(client, token)
        me = await client.get("/api/auth/me")
        assert me.json() == {"name": "Pat", "email": email, "signed_in": True, "is_admin": True}
        cookie = client.cookies[sessions.COOKIE]

        assert (await client.post("/api/auth/logout")).status_code == 204
        client.cookies.set(sessions.COOKIE, cookie, domain="hub.test")
        assert (await client.get("/api/auth/me")).status_code == 401

        signed = await sign_in(client, device)
        assert signed.status_code == 204, signed.text
        attributes = signed.headers["set-cookie"].lower()
        for part in ("__host-", "httponly", "secure", "samesite=lax", "path=/"):
            assert part in attributes
        assert client.cookies[sessions.COOKIE] != cookie
        assert (await client.get("/api/auth/me")).status_code == 200

    async with get_sessionmaker()() as session:
        events = set(await session.scalars(select(AuditEvent.event)))
        hashes = list(await session.scalars(select(LoginSession.token_hash)))
    assert {"enrolment_link", "passkey_added", "logout", "login"} <= events
    assert cookie.encode() not in hashes


@pytest.mark.anyio
async def test_an_enrolment_link_works_once_and_not_after_it_expires(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    token = await link_token(email, capsys)
    async with browser() as client:
        await enrol(client, token)
        again = await client.post("/api/auth/enrol/options", json={"token": token})
        assert again.status_code == 404

        replaced = await link_token(email, capsys)
        token = await link_token(email, capsys)
        assert (
            await client.post("/api/auth/enrol/options", json={"token": replaced})
        ).status_code == 404
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(update(EnrolmentLink).values(expires_at=datetime.now(UTC)))
        expired = await client.post("/api/auth/enrol/options", json={"token": token})
        assert expired.status_code == 404


@pytest.mark.anyio
async def test_reset_removes_the_lost_device(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    async with browser() as lost, browser() as new:
        old = await enrol(lost, await link_token(email, capsys))
        await enrol(new, await link_token(email, capsys, reset=True))
        assert (await lost.get("/api/auth/me")).status_code == 401
        assert (await sign_in(lost, old)).status_code == 400
        assert len((await new.get("/api/auth/passkeys")).json()) == 1


@pytest.mark.anyio
async def test_replayed_wrong_origin_and_unverified_answers_are_refused(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    async with browser() as client:
        device = await enrol(client, await link_token(email, capsys))
        client.cookies.clear()
        ceremony = (await client.post("/api/auth/login/options")).json()
        assert ceremony["options"]["userVerification"] == "required"
        answer = {
            "challenge_id": ceremony["challenge_id"],
            "credential": device.get(ceremony["options"]),
        }
        assert (await client.post("/api/auth/login/verify", json=answer)).status_code == 204
        client.cookies.clear()
        assert (await client.post("/api/auth/login/verify", json=answer)).status_code == 400

        phishing = Authenticator("https://evil.test")
        phishing.key, phishing.credential_id = device.key, device.credential_id
        assert (await sign_in(client, phishing)).status_code == 400

        device.verifies = False
        assert (await sign_in(client, device)).status_code == 400
        assert sessions.COOKIE not in client.cookies


@pytest.mark.anyio
async def test_failed_attempts_are_rate_limited(clean: None, production: None) -> None:
    async with browser() as client:
        for _ in range(sessions.FAILURES_PER_CLIENT):
            refused = await client.post("/api/auth/enrol/options", json={"token": "guess"})
            assert refused.status_code == 404
        assert (
            await client.post("/api/auth/enrol/options", json={"token": "guess"})
        ).status_code == 429
        assert (await client.post("/api/auth/login/options")).status_code == 429


@pytest.mark.anyio
async def test_a_stranger_locks_out_nobody_else(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    token = await link_token(await member(), capsys)
    async with browser(address="203.0.113.9") as phone, browser(address="198.51.100.7") as other:
        device = await enrol(phone, token)
        # Failures from everywhere, more than any limit, and from the phone's own address too.
        async with get_sessionmaker()() as session, session.begin():
            for number in range(300):
                await sessions.record(session, sessions.FAILED, client=f"192.0.2.{number % 250}")
            for _ in range(sessions.FAILURES_PER_CLIENT):
                await sessions.record(session, sessions.FAILED, client="203.0.113.9")
        # Another visitor still signs in.
        assert (await sign_in(other, device)).status_code == 204
        # The signed-in phone still confirms it's them.
        ceremony = await phone.post("/api/auth/reauth/options")
        assert ceremony.status_code == 200
        started = ceremony.json()
        answer = {
            "challenge_id": started["challenge_id"],
            "credential": device.get(started["options"]),
        }
        assert (await phone.post("/api/auth/reauth/verify", json=answer)).status_code == 204


@pytest.mark.anyio
async def test_somebody_signed_in_is_limited_by_their_own_failures(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    token = await link_token(await member(), capsys)
    async with browser(address="203.0.113.9") as phone, browser(address="203.0.113.9") as visitor:
        device = await enrol(phone, token)
        wrong = {"challenge_id": str(uuid.uuid4()), "credential": {}}
        for _ in range(sessions.FAILURES_PER_CLIENT):
            assert (await phone.post("/api/auth/reauth/verify", json=wrong)).status_code == 400
        assert (await phone.post("/api/auth/reauth/verify", json=wrong)).status_code == 429
        assert (await phone.post("/api/auth/reauth/options")).status_code == 429
        assert (await sign_in(visitor, device)).status_code == 204


@pytest.mark.anyio
async def test_a_flood_of_sign_ins_pushes_out_the_oldest(
    clean: None,
    production: None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sessions, "SIGN_INS_KEPT", 20)
    token = await link_token(await member(), capsys)
    async with browser(address="203.0.113.9") as phone:
        device = await enrol(phone, token)
        confirming = (await phone.post("/api/auth/reauth/options")).json()
        for number in range(40):
            async with browser(address=f"192.0.2.{number}") as stranger:
                assert (await stranger.post("/api/auth/login/options")).status_code == 200
        async with get_sessionmaker()() as session:
            waiting = await session.scalar(
                select(func.count())
                .select_from(AuthChallenge)
                .where(AuthChallenge.purpose == "login")
            )
        assert waiting == 20
        assert (await sign_in(phone, device)).status_code == 204
        # A member's own ceremony is never pushed out.
        async with get_sessionmaker()() as session:
            assert await session.get(AuthChallenge, uuid.UUID(confirming["challenge_id"]))


@pytest.mark.parametrize(
    ("address", "counted_as"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("::ffff:81.2.69.142", "81.2.69.142"),
        ("2a02:8084:1:2:aaaa::1", "2a02:8084:1:2::/64"),
        ("2a02:8084:1:2:bbbb::9", "2a02:8084:1:2::/64"),
        ("fd7a:115c:a1e0::5", "fd7a:115c:a1e0::5"),
        ("testclient", "testclient"),
    ],
)
def test_how_limits_tell_visitors_apart(address: str, counted_as: str) -> None:
    request = Request({"type": "http", "client": (address, 1), "headers": []})
    assert sessions.client_of(request) == counted_as


@pytest.mark.anyio
async def test_challenges_are_capped(clean: None, production: None) -> None:
    async with browser() as client:
        for _ in range(sessions.CHALLENGES_PER_CLIENT):
            assert (await client.post("/api/auth/login/options")).status_code == 200
        assert (await client.post("/api/auth/login/options")).status_code == 429


@pytest.mark.anyio
async def test_writes_must_come_from_the_hubs_own_page(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    async with browser() as client:
        device = await enrol(client, await link_token(email, capsys))
        for origin in ("https://evil.test", "null", None):
            headers = {"origin": origin} if origin else {}
            client.headers.pop("origin", None)
            refused = await client.post("/api/auth/logout", headers=headers)
            assert refused.status_code == 403, origin
        client.headers["origin"] = ORIGIN
        assert (await client.get("/api/auth/me")).status_code == 200
        assert device


@pytest.mark.anyio
async def test_sessions_end_unused_and_at_their_maximum(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    async with browser() as client:
        device = await enrol(client, await link_token(email, capsys))
        await age_sessions(email, last_seen_at=timedelta(days=6))
        assert (await client.get("/api/auth/me")).status_code == 200
        await age_sessions(email, last_seen_at=timedelta(days=8))
        assert (await client.get("/api/auth/me")).status_code == 401

        assert (await sign_in(client, device)).status_code == 204
        await age_sessions(email, expires_at=timedelta(seconds=1))
        assert (await client.get("/api/auth/me")).status_code == 401


@pytest.mark.anyio
async def test_sensitive_actions_ask_for_the_passkey_again(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()
    async with browser() as client:
        device = await enrol(client, await link_token(email, capsys))
        await age_sessions(email, verified_at=timedelta(minutes=6))
        (passkey,) = (await client.get("/api/auth/passkeys")).json()
        for method, url in (
            ("POST", "/api/auth/passkeys/options"),
            ("DELETE", f"/api/auth/passkeys/{passkey['id']}"),
            ("DELETE", f"/api/auth/sessions/{uuid.uuid4()}"),
            ("POST", "/api/finance/connections"),
            ("DELETE", f"/api/finance/accounts/{uuid.uuid4()}"),
        ):
            asked = await client.request(method, url)
            assert asked.status_code == 403, url
            assert asked.headers[sessions.REAUTH_HEADER] == "required"

        ceremony = (await client.post("/api/auth/reauth/options")).json()
        confirmed = await client.post(
            "/api/auth/reauth/verify",
            json={
                "challenge_id": ceremony["challenge_id"],
                "credential": device.get(ceremony["options"]),
            },
        )
        assert confirmed.status_code == 204, confirmed.text
        assert (await client.post("/api/auth/passkeys/options")).status_code == 200


@pytest.mark.anyio
async def test_members_manage_only_their_own_passkeys_and_devices(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = await member(), await member()
    async with browser() as ana, browser() as rui:
        phone = await enrol(ana, await link_token(first, capsys))
        await enrol(rui, await link_token(second, capsys))
        (ana_key,) = (await ana.get("/api/auth/passkeys")).json()
        (ana_device,) = (await ana.get("/api/auth/sessions")).json()
        assert ana_device["device"] == "Safari on iPhone" and ana_device["current"]
        assert (await rui.delete(f"/api/auth/passkeys/{ana_key['id']}")).status_code == 404
        assert (await rui.delete(f"/api/auth/sessions/{ana_device['id']}")).status_code == 404
        # Another member's passkey doesn't confirm it's you.
        ceremony = (await rui.post("/api/auth/reauth/options")).json()
        stolen = await rui.post(
            "/api/auth/reauth/verify",
            json={
                "challenge_id": ceremony["challenge_id"],
                "credential": phone.get(ceremony["options"]),
            },
        )
        assert stolen.status_code == 400

        # The only passkey stays; with a second, removing the first signs its devices out.
        assert (await ana.delete(f"/api/auth/passkeys/{ana_key['id']}")).status_code == 409
        ceremony = (await ana.post("/api/auth/passkeys/options")).json()
        laptop = Authenticator()
        added = await ana.post(
            "/api/auth/passkeys",
            json={
                "challenge_id": ceremony["challenge_id"],
                "credential": laptop.create(ceremony["options"]),
            },
        )
        assert added.status_code == 204, added.text
        assert (await ana.delete(f"/api/auth/passkeys/{ana_key['id']}")).status_code == 204
        assert (await ana.get("/api/auth/me")).status_code == 401
        assert (await sign_in(ana, laptop)).status_code == 204

    async with get_sessionmaker()() as session:
        assert (await session.scalar(select(func.count()).select_from(Passkey)) or 0) >= 2


async def subscriptions(email: str) -> int:
    async with get_sessionmaker()() as session:
        query = select(func.count()).select_from(PushSubscription).join(User)
        return await session.scalar(query.where(User.email == email)) or 0


@pytest.mark.anyio
async def test_a_removed_device_gets_no_more_alerts(
    clean: None, production: None, capsys: pytest.CaptureFixture[str]
) -> None:
    email = await member()

    def subscription(name: str) -> dict[str, object]:
        return {
            "endpoint": f"https://web.push.apple.com/{name}-{uuid.uuid4()}",
            "keys": {"p256dh": "p", "auth": "a"},
        }

    async with browser() as phone, browser() as laptop:
        device = await enrol(phone, await link_token(email, capsys))
        assert (await sign_in(laptop, device)).status_code == 204
        for client, name in ((phone, "phone"), (laptop, "laptop")):
            put = await client.put("/api/push/subscriptions", json=subscription(name))
            assert put.status_code == 204, put.text
        # Signing in again on the same device keeps its alerts.
        assert (await sign_in(phone, device)).status_code == 204
        assert await subscriptions(email) == 2

        devices = (await laptop.get("/api/auth/sessions")).json()
        (lost,) = [item for item in devices if not item["current"]]
        assert (await laptop.delete(f"/api/auth/sessions/{lost['id']}")).status_code == 204
        assert await subscriptions(email) == 1
        assert (await laptop.post("/api/auth/logout")).status_code == 204
        assert await subscriptions(email) == 0


@pytest.mark.anyio
async def test_development_user_works_without_a_session(
    clean: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = await member()
    monkeypatch.setenv("HUBNISIO_DEV_USER_EMAIL", email.upper())
    get_settings.cache_clear()
    async with get_sessionmaker()() as session:
        principal = await get_principal(session, None)
    assert principal.is_admin
    async with browser(origin=None) as client:
        assert (await client.get("/api/auth/me")).json()["signed_in"] is False
    get_settings.cache_clear()


@pytest.mark.anyio
async def test_missing_dev_user_is_a_clear_error(
    migrated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HUBNISIO_DEV_USER_EMAIL", "nobody@example.com")
    get_settings.cache_clear()
    async with get_sessionmaker()() as session:
        with pytest.raises(HTTPException) as raised:
            await get_principal(session, None)
    get_settings.cache_clear()
    assert raised.value.status_code == 503
    assert "bootstrap" in raised.value.detail


def test_the_dev_user_is_refused_outside_development() -> None:
    def config(**values: str | None) -> Settings:
        base: dict[str, str | None] = {
            "database_url": "postgresql://unused",
            "environment": "production",
            "public_origin": ORIGIN,
            "dev_user_email": None,
        }
        return Settings(**(base | values))  # pyright: ignore[reportArgumentType]

    check_auth_config(config())
    check_auth_config(config(public_origin="http://localhost:8080"))
    check_auth_config(config(environment="development", dev_user_email="a@example.com"))
    with pytest.raises(RuntimeError, match="only works with"):
        check_auth_config(config(dev_user_email="a@example.com"))
    with pytest.raises(RuntimeError, match="https"):
        check_auth_config(config(public_origin="http://hub.example.ts.net"))
    with pytest.raises(RuntimeError, match="no path"):
        check_auth_config(config(public_origin="https://hub.test/"))


def test_what_asks_for_the_passkey_again() -> None:
    """A device left signed in isn't enough for these (M5 S6)."""

    def asks(dependant: Dependant) -> bool:
        return dependant.call is require_recent_passkey or any(
            asks(inner) for inner in dependant.dependencies
        )

    found = {
        route.operation_id
        for router in ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute) and asks(route.dependant)
    }
    assert found == {
        "getPasskeyOptions",
        "addPasskey",
        "removePasskey",
        "removeDevice",
        "addPerson",
        "makePersonLink",
        "removePerson",
        "startConnection",
        "deleteConnection",
        "deleteAccount",
        "agreeJointRequest",
        "joinAccount",
        "saveBankApp",
        "linkTrading212",
        "linkGarmin",
    }

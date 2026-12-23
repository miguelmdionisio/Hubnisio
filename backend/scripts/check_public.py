"""What a stranger on the internet gets from the hub's public door (M10 U7).

Speaks to the web server's public port as Tailscale Funnel does, putting invented visitors'
addresses in the PROXY protocol, so it runs while the hub is still private. It fails sign-ins on
purpose: run it on a stack with made-up data, not on the live one.

    uv run python scripts/check_public.py [--port 8081]
"""

import argparse
import http.client
import ipaddress
import json
import re
import socket
import struct
import sys
from pathlib import Path

# As `sessions.FAILURES_PER_CLIENT`.
FAILURES = 10
# Answered without signing in; everything else is 401.
PUBLIC = {
    "/api/health",
    "/api/auth/login/options",
    "/api/auth/login/verify",
    "/api/auth/enrol/options",
    "/api/auth/enrol/verify",
}
GUESS = b'{"token": "guess"}'
JSON = {"Content-Type": "application/json"}

failed = 0


def check(name: str, passed: bool, seen: object = "") -> None:
    global failed
    failed += not passed
    print(f"{'ok  ' if passed else 'FAIL'} {name}{'' if passed else f': {seen}'}")


def proxy_header(source: str) -> bytes:
    """PROXY protocol v2: a TCP connection from `source`."""
    address = ipaddress.ip_address(source)
    ours = ipaddress.ip_address("127.0.0.1" if address.version == 4 else "::1")
    body = address.packed + ours.packed + struct.pack("!HH", 40000, 443)
    family = 0x11 if address.version == 4 else 0x21
    return b"\r\n\r\n\x00\r\nQUIT\n" + struct.pack("!BBH", 0x21, family, len(body)) + body


class Door:
    def __init__(self, port: int, origin: str) -> None:
        self.port = port
        self.origin = origin

    def ask(
        self,
        source: str | None,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], str]:
        """The status, headers and body; status 0 when the connection was dropped."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            if source is not None:
                connection.sock.sendall(proxy_header(source))
            connection.request(method, path, body, {"Origin": self.origin, **(headers or {})})
            response = connection.getresponse()
            text = response.read().decode(errors="replace")
            return response.status, {k.lower(): v for k, v in response.getheaders()}, text
        except OSError, http.client.HTTPException:
            return 0, {}, ""
        finally:
            connection.close()


def check_pages(door: Door) -> None:
    check("no answer without the visitor's address", door.ask(None, "GET", "/")[0] == 0)
    status, headers, _ = door.ask("198.51.100.1", "GET", "/login")
    check("the sign-in page answers", status == 200, status)
    check("search engines are told to stay away", "noindex" in headers.get("x-robots-tag", ""))
    check("scripts only from the hub", "script-src 'self';" in headers["content-security-policy"])
    check("no server name", "server" not in headers and "via" not in headers, headers)
    robots = door.ask("198.51.100.1", "GET", "/robots.txt")[2]
    check("robots.txt refuses everything", "Disallow: /" in robots, robots[:80])
    for path in ("/api/docs", "/api/openapi.json", "/docs", "/openapi.json"):
        status, _, text = door.ask("198.51.100.1", "GET", path)
        described = "swagger" in text.lower() or '"openapi"' in text
        check(f"{path} describes nothing", not described, status)
    status = door.ask("198.51.100.1", "GET", "/", headers={"X-Long": "x" * 100_000})[0]
    check("an oversized header is refused", status in (0, 431), status)
    status = door.ask("198.51.100.1", "POST", "/api/auth/enrol/options", b"x" * 2_000_000, JSON)[0]
    check("an oversized body is refused", status in (0, 413), status)


def check_routes(door: Door, spec: Path) -> None:
    routes = json.loads(spec.read_text(encoding="utf-8"))["paths"]
    open_to_all: list[str] = []
    asked = 0
    for path, methods in routes.items():
        if path in PUBLIC:
            continue
        filled = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
        for method in methods:
            body = None if method == "get" else b"{}"
            status, headers, _ = door.ask("198.51.100.2", method.upper(), filled, body, JSON)
            asked += 1
            if status != 401 or headers.get("cache-control") != "no-store":
                open_to_all.append(f"{method} {path} {status}")
    check(f"all {asked} other API calls need a session", not open_to_all, open_to_all[:5])


def check_limits(door: Door) -> None:
    def guess(source: str, claimed: str | None = None) -> int:
        headers = JSON if claimed is None else JSON | {"X-Forwarded-For": claimed}
        return door.ask(source, "POST", "/api/auth/enrol/options", GUESS, headers)[0]

    # Each attempt claims to be somebody else.
    first = [guess("203.0.113.9", f"192.0.2.{n}") for n in range(FAILURES)]
    check("wrong links are refused", first == [404] * FAILURES, first)
    check("then that visitor is, whoever they claim to be", guess("203.0.113.9", "8.8.8.8") == 429)
    check("signing in too", door.ask("203.0.113.9", "POST", "/api/auth/login/options")[0] == 429)
    check("another visitor isn't", guess("203.0.113.10") == 404)
    check("nor is the address they claimed to be", guess("192.0.2.1") == 404)
    # A home or a phone has a whole /64 of IPv6 addresses.
    sixth = [guess(f"2a02:8084:1:2::{n + 1:x}") for n in range(FAILURES + 1)]
    check("one IPv6 network is one visitor", sixth[-2:] == [404, 429], sixth)
    check("the next network isn't", guess("2a02:8084:1:3::1") == 404)
    for n in range(12):
        for _ in range(FAILURES):
            guess(f"198.18.0.{n + 1}")
    status = door.ask("203.0.113.11", "POST", "/api/auth/login/options")[0]
    check("120 more failures elsewhere lock nobody out", status == 200, status)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--origin", default="https://hub.test", help="HUBNISIO_PUBLIC_ORIGIN")
    args = parser.parse_args()
    door = Door(args.port, args.origin)
    check_pages(door)
    check_routes(door, Path(__file__).parents[1] / "openapi.json")
    check_limits(door)
    print("All good." if not failed else f"{failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

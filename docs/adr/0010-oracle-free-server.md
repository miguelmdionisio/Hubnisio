# ADR-0010: Host on an Oracle Cloud free server

**Status:** Accepted; "only over Tailscale" replaced by [ADR-0011](0011-independent-users.md)
**Date:** 2026-12-22
**Deciders:** Miguel Dionísio

Replaces "Where it runs" in [ADR-0004](0004-hosting-and-security.md). The rest of ADR-0004 stands.

## Context

- ADR-0004 chose a machine at home, with a rented server as the fallback. There is still no such machine, so syncs and alerts only run while the PC is on.
- The user wants the hub live, away from home hardware, at no cost.
- The worker must run all the time, next to Postgres and the API.

## Decision

- Production runs on one **Oracle Cloud Always Free ARM server** in an EU region, with the same Compose services.
- It is reachable **only over Tailscale**: no public ports, no public DNS records.
- **Passkey login, separate Postgres roles and tested backups come before any real data.**
- Backups go **outside Oracle**, encrypted before upload.
- Data and secrets sit on **our own encrypted volume, unlocked by hand** after each reboot; the key is never on the server.
- **A penetration test with made-up data must pass before the move**, with a re-test after it.

## Options Considered

| Option | Why (not) |
|---|---|
| **Oracle Always Free (chosen)** | Runs the whole stack all day for free: up to 2 cores, 12 GB of RAM, 200 GB of disk |
| Google Cloud e2-micro | Too little memory for the stack; US regions only |
| Render, Koyeb, Railway, Fly.io | No free always-on worker |
| Small paid server | Simple and dependable, but costs money. The fallback |
| Machine at home | Most private, but there isn't one |

## Consequences

- **Easier:** syncs, alerts and the iPhone app work with the PC off.
- **Harder:** after a reboot the hub is down until the user unlocks it.
- **Harder:** the household's bank and health data sits on Oracle's disks, and Oracle could technically read a running server.
- **Risk:** Oracle can reclaim idle free servers, and halved the free size in June 2026. A tested restore makes this an inconvenience, not a loss.
- **Revisit:** if the server is reclaimed, or the free limits shrink below what the hub needs. Moving to a paid server is a restore, not a rebuild.

Plan: [M5](../design/m5-server.md).

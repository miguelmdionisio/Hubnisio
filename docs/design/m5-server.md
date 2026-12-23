# M5: The hub on its own server (plan)

Drafted on 2026-12-22, after the user chose Oracle Cloud's free tier. The same day the user asked for maximum safety and a penetration test at the end. Approved by the user on 2026-12-22. The hosting decision is [ADR-0010](../adr/0010-oracle-free-server.md).

Move Hubnisio from the user's PC to a free, always-on Oracle Cloud server, so syncs, alerts and the iPhone app work with the PC off. It asks for a passkey, and until its penetration test passes only the user's own devices can reach it, over Tailscale.

Updated on 2026-12-23 for [M10](m10-independent-users.md): people are independent, provider keys are in the database, and the hub gets a public address once S6 passes.

## Constraints

- **Safety first.** Where safety and convenience conflict, safety wins.
- **No cost.** Stay on a free-only Oracle account and inside the Always Free limits.
- **One public door.** No open ports on the server once Tailscale works. The hub's own pages go public through Tailscale Funnel, but not before S6 passes; SSH and everything else stay on Tailscale for good.
- **Login before the move.** The API has no login today and refuses to start outside `development` (`core/auth.py`). No real data goes on the server until passkeys and backups work and the penetration test (S6) has no serious finding open.
- **The server can disappear.** Oracle may reclaim or shut down free servers, so it must be possible to rebuild it from the repo, the secrets and a backup.

## What Oracle gives (its docs, read 2026-12-22)

| | Always Free |
|---|---|
| ARM server (A1) | 2 cores and 12 GB of RAM in total, halved in June 2026 |
| Disk | 200 GB in total, about 50 GB minimum per server, 5 volume backups |
| Outbound data | 10 TB a month |
| Where | The account's home region only |

- **Idle rule:** a server may be reclaimed when, over 7 days, CPU (95th percentile), network **and** memory are all under 20%. Hubnisio will be under on CPU and network, so memory decides.
- **Not in the docs:** whether paid accounts are exempt from the idle rule, how much notice a reclaim gives, and whether the home region can be changed later.

## Slices

One fresh session each, committed and pushed to `main` once its checks pass. S1 to S4 need no server. S1 to S3 each end with a security review of their changes.

### S1: Passkey login

- py_webauthn (ADR-0004); one migration for passkeys and sessions in `core`.
- Login, logout, and a page listing the member's passkeys and signed-in devices, with remove.
- The first passkey is enrolled through a one-time, short-lived link from a CLI command, which is also the way back in after losing a device.
- Sessions in Postgres, only a hash of the token stored; cookie `HttpOnly`, `Secure`, `SameSite=Lax`; requests that change data are checked against the hub's own origin (CSRF).
- Passkeys must verify the person (Face ID, fingerprint or PIN), not only the device. No password and no email fallback.
- Sessions end after a time unused and after a fixed maximum. Managing passkeys, linking a bank and deleting accounts ask for the passkey again.
- Login attempts are rate limited; logins, failures and passkey changes go in the audit log, and a new passkey or device sends an iPhone alert.
- `get_principal` reads the session. The development user keeps working in `development` only; any other environment refuses to start if it is set.
- Passkeys belong to one hostname, so those made on `localhost` don't carry over: the user enrols again on the server.
- **Done when:** every `/api` route except login and health checks answers 401 without a session (a test walks all routes), and login works in WebKit.

### S2: Production stack

- `compose.prod.yaml`: Postgres, migrate, API and worker without reload or source mounts, and Caddy serving the built frontend and passing `/api` on. Only Caddy has a port, on `127.0.0.1`; `tailscale serve` adds HTTPS in front.
- Containers run as non-root with read-only filesystems, no extra privileges and memory limits. Postgres sits on an internal network without internet access.
- A strict content security policy; the API's docs pages are off in production.
- Images pinned by digest; CI scans dependencies and images for known vulnerabilities and fails on serious ones.
- Restart policies, log size limits, security headers, and the hostname and bank redirect address from the environment.
- CI builds the images for ARM.
- **Done when:** the production stack runs on the PC with an empty database, beside the development one.

### S3: Postgres roles

- An owner for migrations and an app role that can change data but not tables (ADR-0004), including the job queue's tables. The AI logins stay as they are.
- `cli ai-login` creates roles, so it runs as the owner.
- **Done when:** API and worker run as the app role, and a test shows it can't create or drop a table.

### S4: Backups and restore

- Nightly `pg_dump`, encrypted by restic before upload, to storage **outside Oracle**, so losing the account doesn't lose the backups. Kept 7 daily, 4 weekly, 12 monthly.
- The server's backup key can add backups but not permanently delete them, so someone who breaks in can't destroy the history. Old ones are pruned from the PC.
- Database roles aren't in `pg_dump`: the restore recreates them.
- An iPhone alert when the last good backup is over 48 hours old.
- A restore runbook. The user keeps the restic password and encryption keys in a password manager; the provider keys are inside the backup, encrypted.
- **Done when:** a backup restores into an empty stack with matching row counts, and provider secrets decrypt.

### S5: The server

- The user creates the Oracle account and server; a script in the repo sets up the rest: Ubuntu LTS, Docker, Tailscale, automatic security updates.
- Start at 2 cores and 4 GB of RAM: enough for two people, and real use should stay above the 20% memory line. Measured after a week, then resized if needed.
- SSH opens to the user's IP for setup only; then every inbound rule is removed and SSH goes over Tailscale. Tailscale key expiry is off for the server.
- Set up privately: `tailscale serve` to Caddy's port 8080, no Funnel yet.
- Tailscale rules: the user's devices reach only HTTPS, and only the PC reaches SSH, which asks to sign in again. New devices need approval.
- Database, secrets and Docker's data live on a separate encrypted (LUKS) volume. The key is never stored on the server, so the user unlocks it over SSH after each reboot. Security updates install by themselves; reboots are done by hand.
- **Done when:** the empty production stack answers on its Tailscale name from the iPhone on 4G, a port scan of the public IP finds nothing, and after a reboot the data stays locked until the user unlocks it.

**As built (2026-12-23).** `deploy/server-setup.sh` has a stage for each step (`base`, `volume`, `close-ssh`, `hub`) and `deploy/tailnet-policy.hujson` the tailnet's rules; README, "The server". Oracle gave 2 cores and 4 GB, with Ubuntu 26.04.

- Checked: no TCP port answers on the public IP (all 65,535, from outside); from the tailnet only 443 and, for the PC, 22; the hub opens on the iPhone; after a reboot the data stays locked and Docker off until `sudo hub-unlock`.
- Docker's images live in containerd, so its folder is on the encrypted disk too.
- Tailscale's firewall accepts everything bound for the tailnet before Docker's `DOCKER-USER` chain runs, so a container could reach the PC. The containers' rules are in the mangle table instead. Containers reach the internet (API, worker, backup) but not the tailnet, Oracle's metadata service or the server itself; web and database reach nothing outside.
- Left: backups have no repository yet (Backblaze B2), and memory is measured after a week (about 1.2 GB of 3.8 used when empty).
- For S6: UDP and IPv6 scans; Oracle's cloud agent, which stays installed, and what it lets the Oracle account do.

### S6: Penetration test

On the real server with made-up data, before anything real is on it: two independent users, a joint account they share, one account each of their own, and an invite nobody has used. Only the user's own server and app are tested, without load or denial-of-service tests, and after checking Oracle's rules for testing one's own server.

- **From the internet:** port scan of the public IP, over IPv4 and IPv6. Funnel is on only for this test, with made-up data: `scripts/check_public.py`, then the same through the real Funnel address, to see that it sends each visitor's own address and that a tailnet device gets the same treatment.
- **From the tailnet:** what a device can reach beyond HTTPS, and what a device outside the rules can reach.
- **Login:** passkey replay and wrong origin, reused enrolment links, session theft, fixation and expiry, CSRF, rate limits.
- **Access:** every route without a session; one user reading or changing the other's accounts, categories, keys and health data by guessing ids; what each sees of a joint account; joining or keeping an account without the other's agreement.
- **Invites and people:** a used, expired, replaced or guessed link; the People page and its API as somebody who isn't the administrator; what's left after removing a person.
- **Input:** SQL injection, stored script in notes, tags and merchant names, requests the server can be tricked into making, oversized and malformed input.
- **After a break-in:** what a taken-over API container reaches: the database, secrets, backups, Oracle's metadata service, the host.
- **AI access:** the MCP login can't see another member's rows or write beyond category suggestions.
- **Supply chain:** secrets in git history and images, known vulnerabilities, who can push to `main`.
- **Report:** each finding with severity, how to reproduce it and its fix, kept out of git until fixed. Fixes get a regression test and are tested again.
- **Done when:** no critical, high or medium finding is open, and the user has accepted any low ones in writing.

**First part done (2026-12-23), on a copy.** Oracle wants notice before tests on its servers, so everything about the app itself was tested on the same production stack on the PC, with made-up people and no real data. Found, fixed and tested again, each with a regression test:

| Severity | Finding | Fix |
|---|---|---|
| Medium | A signed-in person could give any `https://` address for their notifications, and the hub would post to it, following redirects | Only the browsers' own push services, and no redirects (`is_push_service`) |
| Medium | An address that couldn't be reached stopped the whole run of alerts, everybody's after it included | One device's failure never stops the others |
| Low | Disconnecting a bank didn't ask for the passkey | It does; `test_what_asks_for_the_passkey_again` lists every action that must |
| Low | NUL characters, huge numbers and dates at the ends of the calendar gave error pages, and could break the next visitor's request | Refused with 422 (`tests/test_hostile_input.py`) |
| Low | CI ran its actions by tag, which their owners can move | Pinned to commits |

- Held: passkey replay, wrong origin and site, stolen or planted cookies, expiry, CSRF, used and guessed links, a link used eight times at once, one person's IDs asked for by another, joint accounts without agreement, the People page as somebody else, SQL injection, oversized and nested bodies, the public door (`check_public.py`), database rights from a taken-over API container, the AI login, removing a person, secrets in git history, known vulnerabilities.
- To accept, low: 80 guesses at the same instant let 18 through instead of 10, against a 256-bit link.
- What a taken-over API container still gets: the database's rows and the key that opens the provider keys. It needs both to work.
- Open: `main` on GitHub isn't protected, and secret scanning is off there (the user's settings).
- Left, on the server, after notice to Oracle: UDP and IPv6 scans, the tailnet's edges, Funnel with made-up data, the containers' limits as Linux enforces them, the metadata service, Oracle's cloud agent. S5's scan of the public IP ran before this rule was known.

### S7: The move

1. Add the new callback address in Enable Banking's Control Panel (user), and check the Trading 212 key isn't limited to the home IP. Anyone else with their own Enable Banking application does the same.
2. Stop the PC's worker and API, so two workers never sync at once: the banks allow 4 unattended fetches a day per account.
3. Back up, copy `encryption-keys` and the other secrets over Tailscale, restore, and compare counts. The provider keys come with the database; `cli check-secrets` shows they open.
4. Enrol the user's passkeys and start the server's worker.
5. Reinstall the iPhone app from the new address and switch notifications on there.
6. Point Claude's MCP server at the hub over Tailscale SSH, and create the AI login again.
7. A deploy command: pull, build, migrate, restart, health check; back up first.

8. Test again with real data in place: public ports, routes without a session, tailnet rules, and that logs hold no personal data. Read-only.
9. Switch Funnel on for good (README, "A public address"), only once that is clean. Then invite others.

**Done when:** the re-test is clean, and bank, Trading 212 and Garmin syncs and a push alert all arrive with the PC off for a day. The PC's database is kept until the user says to delete it; development then uses made-up data.

**Moved (2026-12-23), ahead of the second part of S6, as the user chose.** So the hub stays on the tailnet: no Funnel until that part passes, and its tests on the server then run beside real data, read-only where they can.

- The PC's `worker`, `api` and `phone` are stopped; its database is kept as it was, with a dump in `secrets/backups/`. All 62 tables matched in row counts, every provider secret opens and a Garmin sync from the server worked.
- Left: the user's passkey, the iPhone app and notifications at the new address; the callback address at Enable Banking (needed only to link a bank again); Claude's MCP server and AI login; **backups, which have no repository yet: until then the PC's copy is the only other one**.

## What the user does

1. **Now:** create the Oracle account. It asks for a card to verify. Stay on the free plan.
   - Home region: **Germany Central (Frankfurt)**. It has three data centres to try when free servers run out; Madrid is closer but has one.
2. **Before S4:** create a free Backblaze B2 account, or name another place for backups.
3. **Before S5:** two-factor login on Oracle, GitHub, Backblaze and the account used for Tailscale. Any of them could lead to the hub.
4. **In S5 and S7:** create the server, join it to Tailscale, unlock the disk, enrol passkeys, change the bank callback, reinstall the iPhone app.

## Defaults to approve

- **Free-only account.** If Frankfurt has no free servers for days, moving to pay-as-you-go helps, but it can be billed for anything over the limits. That stays the user's call.
- **Our own disk encryption, unlocked by hand.** After any reboot, planned or not, the hub stays down until the user unlocks it. In return, a copied or reused disk is unreadable.
- **Backups in Backblaze B2**, if its free allowance covers their size (checked in S4).

## What stays a risk

- **Oracle runs the machine.** While the hub is running, its operator could in principle read its memory. Only hardware the user owns removes that.
- **The user's own devices.** An unlocked, taken-over phone or PC that is signed in can see what the user sees.
- **The test is Claude's, not an independent firm's.** It finds many problems, not provably all of them.

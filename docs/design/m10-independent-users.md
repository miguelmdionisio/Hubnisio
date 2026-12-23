# M10: Independent users (plan)

Drafted on 2026-12-23, and revised the same day after the user ruled out Tailscale for guests and asked for real joint accounts. Approved by the user on 2026-12-23. The decision is [ADR-0011](../adr/0011-independent-users.md).

Households go. Each person signs in to their own hub, sees only their own data plus any joint account they co-own, and connects their own banks, Trading 212 and Garmin from the app, with a guide for each. The administrator only adds people by email.

It runs before M5's S5–S7, so the penetration test covers the new model and only one migration touches real data on the PC.

## Decisions

| | Decision | From |
|---|---|---|
| Data | Everything belongs to one user, except a joint account's bank data, which belongs to its owners. No household | The user |
| Sign-in | Passkeys (Face ID on the iPhone), if they work in the installed web app. Otherwise a password | The user |
| Adding people | The administrator enters an email and sends the one-time link; the person sets up their own sign-in | The user |
| Reaching the hub | A normal web address, nothing to install. Tailscale Funnel provides it; managing the server stays private | The user |
| Banks | Each person registers their own free Enable Banking application | Approved with the plan |
| Joint accounts | Stored once and seen by both owners, after both agree | The user |
| Joint account in the totals | Each owner chooses for themselves. By default, what they put in counts as their spending (today's shared pot) | Approved with the plan |

## What changes for the existing data

- The user becomes the owner of everything in their household. No transaction, category, rule, budget or note is lost.
- Totals stay as today's Mine view shows them. The Household view, its toggle and the `view` parameter go.
- The migration refuses to run if a household has more than one member, instead of guessing who owns what. The project's notes say there is one; the database was stopped while planning, so U2 checks.

## Joint accounts

The case: the user and their girlfriend each link Revolut, and the same joint account arrives from both.

- **Stored once.** Its transactions and balance exist once, whoever's connection fetched them. Either connection keeps it up to date, so it survives one consent expiring, and the hub fetches it from one connection at a time.
- **Both agree first.** When a second person links an account the hub already has (same IBAN), it waits: the first owner is asked to confirm, and the newcomer sees only that it is waiting. Until then no data is shared. If the first owner says no, the newcomer gets a separate copy.
  - A matching IBAN alone isn't proof: a person could sign in with a test application that returns made-up accounts.
- **What both see:** the account, its balance and its whole history.
- **What stays each person's own:** categories, merchants, notes, tags, rules and budgets, on joint transactions too. Neither sees the other's other accounts, not even where a deposit came from beyond what the bank's own text says.
- **In the totals,** each owner picks one, for themselves only:
  - *What I put in* (default): money moved in is spending, in a category they choose; the account's balance and purchases stay out.
  - *In full:* its balance and purchases all count. Moving money in is a transfer.
- **The account's own page** shows its full spending by category and what each owner put in, whichever they pick.
- **Leaving:** an owner who unlinks it or is removed loses access; the account and its history stay with the other.
- **Not now:** splitting each purchase by a percentage.

Bank data is therefore reached through the account's owners, and everything a person decides about it carries their `user_id`.

## Slices

One at a time, each committed once its checks pass. U2 to U5 end with a security review.

### U1: Face ID on the real iPhone

- Serve the current build with the `.ts.net` address as `HUBNISIO_PUBLIC_ORIGIN`, make an `enrol-link`, and use it on the iPhone: enrol in Safari, then sign in inside the installed app, then sign out and in again.
- The installed app keeps its own cookies, so a person signs in once in Safari and once in the app. The passkey is expected to reach both through iCloud Keychain.
- **If it fails:** U4 adds a password with an authenticator-app code, and this plan is updated first. On a public address the second step isn't optional.
- **Done when:** the user has signed in with Face ID in the installed app.
- **Done** on 2026-12-23: enrolled in Safari, signed in with Face ID inside the installed app. Passkeys stay the only sign-in; no password.

### U2: Users instead of households

- Migration: bank data (accounts, transactions, balances, investments) loses `household_id` and is reached through `account_owners`, which stays. Categories, merchants, rules, budgets, annotations, category assignments, transfers and recurring payments get `user_id`; those about a transaction become one per transaction **and user**. `households`, `household_members` and account visibility are dropped. `core.users` gains `is_admin`, set for today's owner.
- Hidden, net worth, pot and pot category settings move from the account to the owner's row.
- Syncs run categorization, transfers and recurring detection once per owner.
- `Principal` holds the user and `is_admin`. `finance/scoping.py` shrinks to the accounts the user owns, listed or hidden, and pots.
- The `analytics` views are rebuilt to match; the MCP tools lose `view`. Grants are given again.
- Pages lose Mine / Household and the account visibility setting.
- CLI: `bootstrap` creates the administrator; `--household` options become `--email`.
- **Done when:** a test walks every route and AI view with two users and neither gets anything of the other's, and on a restored copy of the live database row counts and Mine totals match before and after.
- **Built** on 2026-12-23 (migration 0025): the live database did hold one household of one member, and on a copy of it every page, AI view and row count came out the same.
  - Until U3, an account two people both link stays apart: each has their own copy, matched only among their own accounts.
  - Deleting an account that has another owner only leaves it: that person's decisions and ownership go, the bank data stays.
  - Money moved into a pot counts as before; choosing the pot in Spending's account filter shows its own spending, which the Household view used to.

### U3: Joint accounts

- Matching across users on linking, the confirm-or-refuse step on both sides, the choice of how it counts, the account page with what each put in, and leaving.
- **Done when:** with two made-up users linking the same account, transactions appear once, each keeps their own categories and totals, a refused or unanswered request shows nothing, and no route, alert or AI view reveals the other's private accounts.
- **Built** on 2026-12-23 (migration 0026, `finance/joint.py`), with these differences:
  - The newcomer gets their own copy at once, not only after a no: a bank gives its full history only right after linking, so waiting for an answer could lose it. Joining moves the copy into the first owner's account, matching transactions by reference, then text, then day and amount.
  - Both confirm with their passkey, in turn: the first owner is told who asks; the newcomer learns who the other owner is only once they agreed, then joins or keeps their copy.
  - A push alert, "A joint account to confirm", goes to whoever's turn it is.
  - An account has two owners at most; somebody else linking it keeps their own copy.
  - One connection fetches a joint account; another takes over when it ends, is hidden, or hasn't succeeded for 36 hours.
  - The account's own page is Spending with that account picked, which adds what each owner put in. That uses each owner's transfer pairs: how much, never from where.
  - Not checked against a real bank yet: whether Revolut gives both holders the same references. The hub copes either way.

### U4: Adding people

- **People** page, for the administrator: add a name and email, copy the link, see who has signed in, send a new link, remove someone. The link is copied and sent by hand; the hub sends no email.
- An invite works once and lasts 24 hours. A new link for someone who lost their device keeps today's 15 minutes. Adding, resetting and removing ask for the passkey again and go in the audit log.
- Removing a person deletes all their data, after a confirmation that says so. Backups keep it until they expire.
- The administrator sees names, emails and last sign-in, never anyone's data.
- New people start with the default categories and rules.
- **Done when:** a second, made-up person enrols from a link and lands in an empty hub.
- **Built** on 2026-12-23 (migration 0027, `hubnisio/people.py`), with these details:
  - A link lasts 24 hours only for somebody who has never signed in, whose hub is empty; any other lasts 15 minutes. Making one tells that person's devices.
  - The administrator can't reset or remove themselves here; `cli enrol-link` stays their way back in.
  - Removing somebody also ends their consents at the banks, as far as the bank answers. Accounts they shared stay whole with the other owner; the connection they came through stays as nobody's, revoked and emptied, because those accounts are rebuilt from its raw replies.
  - Their AI login shows nothing from that moment; in production its Postgres role goes at the next start (`cli app-login`).
  - Trading 212 and Garmin key files placed by hand stay in `secrets/` until U5 moves keys into the database.

### U5: Keys entered in the app

- Enable Banking keys, Trading 212 keys and Garmin keys are stored encrypted in the database (AES-GCM, `core/crypto.py`, bound to their row) instead of files the administrator places. They are write-only: no page or API returns one, and none is logged.
- Each user's requests to Enable Banking are signed with their own application. The app ID is read from the key file's name.
- A command moves today's key files into the database. The files are deleted only when the user says so.
- Every key is tested against the provider before it is saved. Saving or replacing one asks for the passkey again.
- **Done when:** today's three connections sync with keys from the database.
- **Built** on 2026-12-23 (migration 0028), with these details:
  - An Enable Banking key belongs to a person (`finance.bank_apps`), a Trading 212 or Garmin key to its connection. Each is encrypted with its row's identity, so one copied onto another row, person or column doesn't open.
  - Saving another Enable Banking application marks that person's banks as needing to be linked again: a consent belongs to the application that asked for it.
  - The API's replies to invalid requests no longer repeat what was sent, which could hold a key.
  - `cli keys-import --email` moves the key files in and leaves them. `t212-link` and `garmin-link` are gone. The files' settings, mounts and `key_file` columns go in U8, once the files are deleted.

### U6: Guided setup

- **First sign-in:** a short setup with three cards, Banks, Trading 212 and Garmin. Each can be skipped and picked up later from its page.
- **Banks:** register at Enable Banking, create the application with the redirect address (shown with a copy button), upload the key file, add your accounts in its Control Panel, then choose a bank and approve in its app. Any country Enable Banking covers, not only Portugal and Lithuania.
- **Garmin:** make a key on connect.garmin.com, paste it, give its expiry date. The first sync reads the past two years instead of the fixed February 2025; the existing user keeps theirs.
- **Trading 212:** make a read-only key and paste it.
- Each step says what to do on the other site, checks the result and explains the likely error: an account not listed in the Control Panel, a rejected key, a consent that expired. The provider steps are written from the real sites during the slice.
- The first sync shows progress, and renewing a consent or key reuses the same steps.
- **Done when:** the user goes through all three guides on the iPhone and the desktop without the README.

- **Built** on 2026-12-23 (migration 0029), with these details:
  - `/setup` (three cards) and `/setup/banks`, `/setup/trading212`, `/setup/garmin`. A first sign-in with nothing linked opens `/setup`; the Overview, Bank connections and Garmin pages lead to the guides. They replace U5's pop-up forms, so a new key or application takes the same steps.
  - The user chose the providers' public guides over signing in to the real sites. Enable Banking's come from its Control Panel and linked-accounts docs, Trading 212's from its help centre, Garmin's from its FAQ and a third-party guide. **Not confirmed on the real sites:** the exact labels of Enable Banking's form and what it accepts for the privacy and terms addresses, Trading 212's permission names, and Garmin's menu.
  - Saving an Enable Banking key asks `GET /application`: a sandbox application, one that doesn't allow the hub's address and one that isn't active are refused, each with what to do. Its `countries` fill the bank list (`GET /api/finance/bank-countries`).
  - An account not added in the Control Panel arrives as an empty list, not an error: a bank that sends no accounts says so and points to that step.
  - `health.connections.backfill_from` holds where each person's Garmin history starts: two years before linking, February 2025 for the first user. The first sync shows a percentage.
  - Signing in now returns to the whole address. Before, a bank's one-time code was lost when it came back to a browser that wasn't signed in, as on an iPhone.

### U7: Ready for a public address

- **Sign-in limits per visitor.** Today too many failures from anyone block sign-in for everyone, so a stranger could lock you both out. The limit becomes per visitor, and a signed-in device is never affected.
- **The visitor's real address** must reach the app through Funnel. Its docs only describe this through the PROXY protocol, so Caddy is set up for it and tested. Without it, every visitor would look the same to the limits.
- Without a session, nothing answers except the sign-in and invite pages and their API. Errors never say whether an email exists. Search engines are told to stay away.
- **Done when:** the production stack on the PC passes these tests, still private.

- **Built** on 2026-12-23 (no migration), with these details:
  - Caddy has two doors: `:8080` for `tailscale serve`, and `:8081` for Funnel, which requires the PROXY protocol and trusts no forwarding header.
  - Limits have no total for the whole hub any more, neither for failures nor for waiting challenges: either let a stranger lock everybody out. Somebody signed in is counted by member (`confirm_failed` in the audit log). An IPv6 visitor is their /64 network. Past 5,000 waiting sign-ins the oldest go.
  - Every page says `noindex`, `robots.txt` refuses everything, and API replies are `no-store`. The app's own files (its code, no data) still load without a session: the sign-in page is part of them.
  - `backend/scripts/check_public.py` plays Funnel and strangers. It passed on a throwaway production stack on the PC, and failed as it should with the protection taken out.
  - **Not tested:** Funnel itself, which would have made the hub public. S6 checks that the real one sends each visitor's address.

### U8: Close

- Update the README, CLAUDE.md, the ADR statuses, and M5:
  - S5: the server is set up privately; SSH stays on Tailscale for good.
  - S6: the penetration test adds two independent users, a joint account, invites, and attacks from the open internet. Funnel is on only while testing made-up data.
  - S7: encrypted keys move instead of files. Funnel goes on for good only after the test is clean.
- Apply to the live database: backup first, then migrate, compare counts and totals, move the keys, sync.
- **Built** on 2026-12-23 (migration 0030): `key_file` is gone from both `connections` tables, with the settings, Compose mounts and `keys-import` command that served the files. Nothing reads or needs `secrets/enable-banking.pem`, `secrets/trading212/` or `secrets/garmin/` any more; the user deletes them.

## Risks

- **Enable Banking's rules.** Its docs describe free use as linking "own accounts" for "individual non-commercial use". One application per person fits that wording best. Its terms page couldn't be read, so check it before inviting anyone.
- **Anyone on the internet can see the sign-in page.** Passkeys can't be guessed or phished, but a flaw in the app itself is now reachable by strangers. This gives up part of M5's maximum safety for ease of use.
- **Funnel** was marked beta in its docs (January 2026), has bandwidth limits it doesn't publish, and only offers a `….ts.net` address. The fallback is our own domain with a port open on the server; passkeys would then have to be set up again.
- **The bank setup is real work for a guest:** an Enable Banking application of their own. U6 can guide it, not remove it.
- **The administrator runs the server.** The app hides other people's data from them, but whoever controls the server and its keys could technically read it. Tell people this before they join.
- **One transaction, two connections.** The hub assumes Revolut gives a joint transaction the same reference to both owners. If it doesn't, one connection stays the source and the other is only the spare. Checked with real data when she links.

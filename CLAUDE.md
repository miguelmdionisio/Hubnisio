# Hubnisio: notes for Claude

A private, self-hosted personal hub, one app per domain; finance first. Decisions live in [docs/adr](docs/adr/README.md): read the index, and [ADR-0007](docs/adr/0007-finance-domain-model.md) for the finance model and what the banks actually send. Running it: [README](README.md).

## Where things stand

- **Done:**
  - M1: Enable Banking link and sync (BPI and Revolut).
  - M2: categories, merchants, rules, transfer pairs, notes and tags, and their pages.
  - M3: daily FX rates into EUR; spending, cash flow and net worth, computed on read; budgets with rollover and overspend; detected recurring payments the user confirms; the Budgets, Recurring and overview pages (Recharts).
  - Gaps G1–G6: an overall budget, hiding and deleting accounts, Revolut brand rules, the spending donut, shared pots with the Mine / Household view, repayments that lower their category.
  - M4 AI (ADR-0006): the `analytics` views and per-member logins (A1, `5cc86b6`); the MCP server with read tools (A2, `b3fb32c`); AI category suggestions (A3, `210d80e`); `net_worth_history` and net worth's inputs in the views (A4). Live since 2026-10-23: the user's AI login exists, `HUBNISIO_AI_ENABLED` is on, and the read tools work from Claude Code. The first categorization pass suggested categories, which the user approves on the Transactions page (one click each, or "Approve the N shown"). IBANs in descriptions reach the AI masked as `[IBAN]`.
  - M6 T1 (ADR-0008): Trading 212 as a provider (`finance/providers/trading212`). The sync turns the summary into a `TVAL` balance and cash movements and dividends into transactions (bank codes `T212_<type>`); seeded Dividends category and bank-code rules; the account shows on Accounts and Connections, outside net worth. Linked live on 2026-10-24; its first sync reconciled to the cent (ADR-0008, "As built in T2").
  - M6 T2 (ADR-0008, migration 0016): trades and holdings. The sync also reads positions, the order history and the instrument list (trimmed to what's held or traded) into `instruments` (global), `fills` (never transactions) and `portfolio_snapshots` with their `holding_snapshots`; renormalize rebuilds them. `GET /api/finance/investments` and the Investments page: value, cash, cost, result, holdings with weights, dividends and interest by month.
  - M6 T3 (ADR-0008, migration 0017): prices and value over time. `finance.instrument_prices` (global) holds a close per instrument and day from Yahoo Finance (`finance/prices`; daily task `fetch_prices`, `cli prices-backfill`, `cli prices-symbol`), else the broker's own prices from syncs and fills. `insights/portfolio.py` rebuilds an investment account's cash and holdings from its latest snapshot and trades; net worth counts it at that value, and the Investments page checks it against Trading 212's total. The `analytics` views gained `portfolios`, `holdings`, `fills`, `instruments` and `instrument_prices`. Live since 2026-10-24: every instrument traded has a symbol and their closes, and the check against Trading 212 is exact.
  - M6 T4 (ADR-0008, no migration): returns. `insights/returns.py` splits an investment account's result over a period, the change in value less net deposits, into realised and unrealised price movements (average cost), dividends, interest, and fees and taxes, to the cent; the time-weighted return chained daily; the money-weighted one as an XIRR; and the value against net deposits. `GET /api/finance/investments/returns`, a Returns card on the Investments page, and the `investments` MCP tool, loaded from T3's views. Live since 2026-10-28. M6 is done.
- **M7 done** (2026-10-29), the frontend rework ([plan](docs/design/m7-frontend-rework.md), [navigation](docs/design/navigation.md), [DESIGN.md](DESIGN.md)), slices F1–F6.
  - F1 done: the "Calm" tokens in `frontend/src/index.css` (dark by default; light and system in `lib/theme.tsx`, kept per browser), Figtree, the B1 sidebar and phone tab bar from the per-domain config in `components/domains.ts`, the More page, search on Ctrl K, and `PageHeader` (title, sync freshness, Mine / Household, actions). The pages inside are unchanged until F3–F6. Spending joins the sidebar and the tabs in F3.
  - F2 done: `GET /api/finance/insights/spending/month` (`insights/spending_month.py`, pure `month_spending` over `DayRow`s from `daily_rows`, which shares `_grouped_rows` with `monthly_sums`): per day, per category and merchant, the month before; no frontend yet.
  - F3 done: the Spending page (`routes/finance/spending/`): `/finance/spending` with account, month, Category / Merchant and chart pills (bars per day, running total, donut; month, account, group, chart and day live in the URL), the ranked list, and the category and merchant pages (`…/category/$id`, `…/merchant/$id`) with their budget bar, merchants and transactions by day. Category icons and colours live in one place, `components/category-chip.tsx` (seeded names, then the group, then a hue from the name); pills in `components/pills.tsx`.
  - F4 done: the transaction sheet (`transaction-sheet.tsx`; a side panel on desktop, a bottom sheet on the phone): chip, merchant and amount, date, account and who set the category, a category grid that sets it in one click (or approves an AI suggestion), "All from <merchant>", then kind, merchant, note, tags and the bank's fields. Rows grouped by day (`transaction-rows.tsx`) on Transactions and Spending; Transactions has search and category, account and kind pills, and All / Review in the header.
  - F5 done (its layout since replaced, see "Overview opens on the balance"): the shorter Overview (`routes/home.tsx`): sync status, four figures that open their pages (spent this month against the month before, left to spend, due in 7 days, net worth), budgets with a pace tick, coming up, spent per day, and a review pill in the header. The spending, donut, cash-flow and net-worth cards left it; `overview/net-worth-card.tsx` waits for Accounts in F6.
  - F6 done: the shadcn primitives restyled (pill buttons, soft cards, inputs and tabs), no sentences under page titles (`PageHeader` lost `description`), Merchants and Accounts as rows with chips, net worth's chart on Accounts (`finance/net-worth.tsx`), raw colours replaced by `good` / `destructive`; an impeccable critique pass at desktop and 375px (P1s fixed: tables scrolling sideways on the phone, explanatory sentences).
- **M8 Health done** (2026-11-11; [plan](docs/design/m8-health.md), [ADR-0009](docs/adr/0009-health-garmin.md), mock in `docs/design/m8-mock/`): the hub's second domain, from the user's Garmin watch through Garmin's Connect Personal API. Health rows belong to one member: no household view anywhere.
  - Source: `health/providers/garmin` (each person's key, exchanged for a 24-hour token returned as plain text; send no `Accept` header, Garmin answers 406). `cli garmin-sync`, `garmin-backfill [--kind …]`, `garmin-renormalize`; daily task `health:schedule_syncs`. Linked live on 2026-11-10; the key lapses on 2027-11-10 and the Garmin page warns from 14 days before.
  - Data (migrations 0018–0019): daily summaries, sleep, HRV, overnight samples, zones, weight, fitness age; activities with their original files parsed by `garmin-fit-sdk` into streams, laps and lengths, and `activity_derived` (our heart-rate load, zones, curves, best efforts, graded pace, EF and decoupling, estimated VO2max, climbs). Raw replies and files are kept, so renormalize rebuilds everything.
  - Pages (`routes/health/`, APIs `health/*_api.py`, pure functions in `health/insights/`): Today (`/health`), Activities and the activity page, Training (fitness 42-day, fatigue 7-day, form), Performance (run power and pace curves, critical power and speed, VO2max trend, race predictions with marathon shape, bike heart-rate curve and climbs, records), Recovery (HRV against a 60-day band, Signals today), Sleep, Body, Garmin. The shell follows the domain: `data-domain` on `<html>` switches the accent (Health: orange).
  - AI (migration 0020): 11 `analytics.health_*` views and the tools `health_training`, `health_sleep`, `health_recovery`, `health_performance`, `health_body`, `health_activities`. Streams, GPS, overnight samples, raw replies and files stay out of the views.
  - What Garmin doesn't send: a sleep stage timeline (only seconds per stage), its own VO2max, Training Readiness and Status. The user's rides have no power; runs do. Open-water stroke distance arrives in centimetres.
  - H10 critique done (2026-11-26, 26/40, `.impeccable/critique/`): Today says when Garmin is stale, linking to the Garmin page (`StaleNotice`); a signal without data says so once. Since fixed: the Activities filter is one sport menu, and splits and laps are two-line rows on the phone. Left (P2/P3): range pill sets that differ between pages.
- **M9 iPhone done** (2026-11-17; [plan](docs/design/m9-iphone.md)): the hub as an installed web app on the user's iPhone, over Tailscale while the PC runs. README, "On the iPhone".
  - Reach (P1): the `phone` Compose service serves a production build with `vite preview` on `127.0.0.1:4173` (plain HTTP; `tailscale serve --bg http://127.0.0.1:4173` adds the certificate; never Funnel). It builds on start: `docker compose restart phone` after frontend changes. Vite answers to `HUBNISIO_PHONE_HOST` (the PC's `.ts.net` name) from `.env`.
  - Installed (P2): manifest and Apple tags in `vite.config.ts` and `index.html` (vite-plugin-pwa, injectManifest); icons from one SVG, `public/app-icon.svg`, by `corepack pnpm icons`. The service worker (`frontend/sw/sw.ts`, its own tsconfig) keeps the build's files only, never `/api`; a new build shows "New version" with Reload. With the hub unreachable the shell opens and says so (`lib/reachability.ts`). `lib/standalone.ts` knows when the app is installed.
  - Touch (P3): the `tap-area` utility widens a control's tap area to 44px on touch screens without changing its look (`--tap-x`, `--tap-y`); inputs are 16px on the phone; pressed dim on `:active`; search in the phone header.
  - Gestures (P4, own code; vaul is unmaintained): bottom sheets drag down to close (`lib/drag-to-close.ts`, a handle in `ui/sheet.tsx`), pull to refresh refetches the page's queries, edge swipe back in the installed app only (`SWIPE_BACK` in `edge-swipe-back.tsx`). Tests fire touches with `touch` from `test/render.tsx`.
  - Motion (P5): detail pages (category, merchant, activity) slide in and out by view-transition types (`lib/transitions.ts`, CSS in `index.css`); scroll restoration on; Overview's skeletons hold the room their content takes.
  - Push (P6, migration 0021): `core/push.py` (VAPID key in `secrets/push`, `cli push-keys`, never printed; `cli push-test --email`), `core/push_api.py` (`/api/push`), alert rules in `finance/alerts.py` and `health/alerts.py`, sent by each domain's `send_alerts` every 30 minutes, once per key, 08:00–22:00 in `HUBNISIO_ALERTS_TIME_ZONE`. The page is More → Notifications (`/settings/notifications`). Live since 2026-11-17: the key exists; no device subscribed yet.
  - Checked in WebKit at iPhone 15 size (playwright-cli; WebKit installed): no target under 44px, no input under 16px, no sideways overflow, no layout shift on the main pages, both themes. Use the 4173 build for checks: the dev server is too slow in WebKit. The P7 leftovers are fixed: the light Finance blue is `#2766cf` and the light good green `#187a50` (both pass on white and on soft), and the phone search button sits last in the header's top row.
  - Checked on the device by the user (2026-11-26): Tailscale, install, notifications and gestures all work.
- **In progress (approved 2026-12-22):** M5 server ([plan](docs/design/m5-server.md), [ADR-0010](docs/adr/0010-oracle-free-server.md)): an Oracle Cloud Always Free server, chosen by the user on 2026-12-22, reached over Tailscale only. The user wants maximum safety. Slices S1–S7: passkey login, production stack, Postgres roles, backups, the server, a penetration test on made-up data, the move with a re-test.
  - S1 done (migration 0022): passkey login with py_webauthn. `core/auth.py` (`get_principal` reads the session; the development user only without one, in `development`), `core/sessions.py` (hashed tokens, 7 days idle / 30 at most, rate limits, `require_recent_passkey`), `core/auth_api.py`, `core/security.py` (Origin check on writes, `HUBNISIO_PUBLIC_ORIGIN`), `cli enrol-link [--reset]`, pages `/login`, `/enrol`, `/settings/security`. New API routers need no auth of their own: `main.py` requires a session for everything but `PUBLIC_ROUTERS`, and `test_auth.py` walks every route. Push subscriptions remember their session, so removing a device stops its alerts.
  - S2 done: `compose.prod.yaml` (project `hubnisio-prod`, settings in `.env.prod`; README, "Production stack"): hardened containers, Caddy (`frontend/Caddyfile`, built from `frontend/caddy/` with patched Go) with a strict CSP (no inline scripts: the theme script is `public/theme.js`), API docs off outside development. CI audits dependencies and builds and scans the ARM images (grype, high with a fix fails; weekly too). Images are pinned by digest. Left for the server (S6): check the web container really has no way out (Docker Desktop ignores the setting).
  - S3 done (migration 0023): the API and worker log in as `hubnisio_app` (group `hub_app`), which changes rows but not tables; `core.audit_log` is add-only to it and `core.ai_logins` / `ai_calls` read-only. The `migrate` service runs as the owner: migrations, then `cli app-login` (`HUBNISIO_APP_DB_PASSWORD`). `cli ai-login` makes roles, so it runs there too. A new schema needs its own grants to `hub_app`.
  - S4 done (migration 0024; README, "Backups"): the production stack's `backup` service (`backup/`, restic built from source with patched Go) sends a nightly encrypted `pg_dump` to `HUBNISIO_BACKUP_REPOSITORY`, records it in `core.backups`, and owners get an alert after 48 hours without one (`core/backups.py`, `HUBNISIO_BACKUPS_EXPECTED`). Restore tested against a local repository on made-up data; Backblaze B2 itself is untested. `backup restore` creates the group roles (`hub_ai`, `hub_app`, `hub_backup`): a new one must be added there.
  - S5 done (2026-12-23; README, "The server"): the server runs the empty production stack, on the tailnet only: `deploy/server-setup.sh` (stages), `deploy/tailnet-policy.hujson`. Reach it with `ssh ubuntu@hubnisio` from the PC (Windows' own `ssh`; Tailscale asks to sign in again every 12 hours). After a reboot the user runs `sudo hub-unlock`. No real data or users on it yet. S6's first part is done (2026-12-23), on a copy of the stack on the PC: findings fixed, listed in the plan. **Next is the rest of S6, on the server, only after the user has given Oracle notice** (their testing policy).
  - S7 under way (2026-12-23): **the live hub is on the server**, moved before the rest of S6 at the user's choice, so Funnel stays off. The PC's `api`, `worker` and `phone` are stopped and its database is the fallback: **don't start the PC's `worker`**, or the banks are synced twice. Admin commands: `ssh ubuntu@hubnisio "sudo hub-cli …"`; deploy: `sudo ./server-setup.sh hub`. Left: see the plan, backups first.
- **M10 independent users done** (2026-12-23) ([plan](docs/design/m10-independent-users.md), [ADR-0011](docs/adr/0011-independent-users.md)), slices U1–U8: no households, joint accounts stored once and shared by their owners, people added by email, provider keys entered in the app, guided setup, a public address through Tailscale Funnel after the penetration test.
  - U1 done: Face ID works in the installed app; passkeys only, no passwords.
  - U2 done (migration 0025): no households. Bank data is reached through `finance.account_owners`, which also holds each owner's settings (hidden, net worth, pot). What a user decides (categories, merchants, rules, budgets, annotations, assignments, transfers, recurring) carries `user_id`. `users.is_admin` marks the administrator. No Mine / Household view: totals leave out pots. `tests/test_isolation.py` walks every route and AI view with two users; a new route must be added there.
  - U3 done (migration 0026): joint accounts (`finance/joint.py`, `finance.joint_requests`). Linking an account somebody else has gives a copy and asks; once the first owner agrees and the newcomer joins (both with a passkey), the copy moves into the first owner's account. Two owners at most. The sync fetches it through one connection at a time (`syncs_elsewhere`), and `store.py` recognises transactions the other's bank link names differently. Accounts shows the requests, who it's shared with and what counts; Spending for that account shows what each put in.
  - U4 done (migration 0027): the People page (`/settings/people`, `hubnisio/people.py`, administrator only): add by name and email, new link, reset, remove. Links in `core/enrolment.py`: 24 hours for somebody who never signed in, else 15 minutes. `finance/leaving.py` deletes a person's bank data and leaves shared accounts whole, so `connections.user_id` can be null (a removed person's, revoked). Everything else goes by cascade from `core.users`: a new table with a person's data needs that, and `tests/test_people.py` checks every table. People can only reach the hub over Tailscale until U7.
  - U5 done (migration 0028): provider keys are entered in the app and encrypted in the database (`core/crypto.py`): each person's Enable Banking application in `finance.bank_apps` (`finance/keys.py`, `keys_api.py`), Trading 212 and Garmin keys in their connection's `key_encrypted` (`health/linking.py`). Tried at the provider before saving, passkey asked, never returned. There are no key files any more (U8, migration 0030).
  - U6 done (migration 0029): guided setup, `/setup` with a guide each for banks, Trading 212 and Garmin (`frontend/src/routes/setup/`), the only place keys are entered. Written from public guides, not the real sites (the plan lists what's unconfirmed). Saving a bank key checks the application at Enable Banking (`_unusable` in `keys_api.py`). Garmin's history starts at `health.connections.backfill_from`: two years back for new links.
  - U7 done (no migration): ready for a public address, still private. Sign-in limits per visitor, or per member once signed in, never hub-wide (`core/sessions.py`). Caddy's `:8081` is for Tailscale Funnel and requires the PROXY protocol; `:8080` is for `tailscale serve`. `scripts/check_public.py` tests the public door on a stack with made-up data; run it after changing the Caddyfile, sign-in or the public routes. Funnel stays off until M5's S6 passes.
  - U8 done (migration 0030): key files, their settings, mounts and commands removed; M5's S5–S7 rewritten for independent users and a public address. M5's S5 followed.
- **Overview opens on the balance** (migration 0031; asked for on 2026-12-23, outside the milestones): "how much money is in this account" comes first.
  - `routes/overview/account-pager.tsx`: on the phone each account's balance is a swipe (CSS scroll snap), "All accounts" with net worth last; on the desktop they sit side by side. Latest and Spent this month follow the account shown; Left to spend and Coming up are for everything. Investments aren't swiped to: they're in net worth.
  - The order is each owner's (`account_owners.position`, `PUT /api/finance/accounts/order`, "Make main" / "Move up" on Accounts); the first is the main account.
  - `POST /api/finance/sync` runs when Overview opens and on pull to refresh in Finance. `refreshable_connection_ids` keeps to the banks' 4 unattended fetches a day: the schedule takes 3, so over Tailscale (a private address, so no PSU headers) only one is spare. With a public address it syncs whenever the last one is over 5 minutes old.
- **Finance pages in Overview's style** (asked for on 2026-12-23, outside the milestones; no backend change): one figure on top, a chart, then rows that open a sheet. No tables, divider lines or controls on rows.
  - Shared: `components/headline.tsx` (the figure; Overview's pager and Spending's `Total` use it too: centred on the phone, left on the desktop), `components/detail-sheet.tsx` (`DetailSheet`, `Facts`, `useSheetSide`: bottom sheet on the phone, side panel on the desktop) and `routes/finance/money-row.tsx`. `nameStyle` / `hueAt` in `category-chip.tsx` colour what has no category.
  - Budgets: left this month (of the cap on all spending, else of the budgets together), one bar by category, swipe or arrows to change month, then what no budget covers. Recurring: still due this month (from `/recurring/upcoming`), the month by day, one suggestion at a time, each confirmed payment in one section; no tabs. Investments: value and result over 1M / 3M / YTD / 1Y / All, holdings, then returns, the check and income. Accounts: net worth, then Banks and Investments; an account's settings, order and hiding are in its sheet.
  - Categories, Merchants, Rules and Bank connections still have their old layout.
- **M11 splits in progress** (approved 2026-12-25; [plan](docs/design/m11-splits.md), [ADR-0012](docs/adr/0012-splits.md), mock in `docs/design/m11-mock/`): splitting payments with other people, and a one-tap switch between Finance and Health; slices S1–S5.
  - S1 done: the domain switch, a round button beside the phone's tab bar and a two-part control in the sidebar. `lib/last-page.ts` keeps each domain's last page; `domainForPath` gives none for settings and setup, which keep the domain they were opened from.
  - S2 done (migration 0032), live since 2026-12-25. Until the backups to Backblaze work (M5 S7), a migration on the server comes after a dump into `/srv/hubnisio/manual-backups` (on the same disk, so not a real backup) that was restored as a test. `finance/splits.py` (dividing, balances, `others_amounts`), `splits_api.py`, pages in `routes/finance/splits/`, the editor inside the transaction sheet. Of a split payment only the own part is spending: every sum over transactions adds `others_amounts`, and write-offs (`settlements`) are spending with no transaction. The editor divides with `splits/divide.ts`, the twin of `divide` in `splits.py`.
  - S3 done (migration 0033), live since 2026-12-25: bank payments that settle debts (`settlements.transaction_id`, `transaction_amount`), refunds of split payments (`splits.refund_of`), suggestions (`finance/splits_match.py`, `splits/money-back.tsx`). A payment that settles in full is neither spending nor income: use `kinds.is_transfer(user_id)`, not `IS_TRANSFER`, wherever sums or filters leave transfers out. `sole_account_ids` in scoping: whose payments can settle.
  - S4 done (migration 0034): what somebody else paid (`splits.paid_by`: no transaction, `total` is the user's part, entered by hand with a category), saved groups (`split_groups`, only a shortcut in the editor), "Copy summary" (`splits/summary.ts`). `other_spending` in `finance/splits.py` is all spending with no bank transaction, with `analytics.other_spending` as its twin; category and Spending pages list it under "Through others", for all accounts only.
  - Next: S5, automatic splits and alerts.
- **Waiting on the user:**
  - trying the three setup guides against the real sites, on the iPhone and the desktop, and correcting their wording;
  - deleting the old key files, which nothing reads any more (`secrets/enable-banking.pem`, `secrets/trading212/`, `secrets/garmin/`), once syncs have run for a few days with the keys in the database;
  - before S5: a Backblaze B2 account, bucket and keys (README, "Backups"); two-factor login on Oracle, GitHub, Backblaze and the Tailscale account; the restic password and keys in a password manager;
  - the app icon: replace the placeholder `frontend/public/app-icon.svg`, run `corepack pnpm icons`;
  - switching on "Include in net worth" for the Trading 212 account on the Accounts page (ADR-0008, action item 3);
  - reviewing the AI category suggestions;
  - hiding or deleting their unused Revolut accounts on the Accounts page;
  - deciding on a BPI `pagserv` → Utilities rule and an Uber rule (Uber Eats is a separate merchant).
- **Ideas, not planned:**
  - Hub-wide:
    - iPhone alerts (bills due, overspending, a weekly AI summary); needs the server;
    - a vault for papers and renewals (insurance, ID cards, contracts, warranties);
    - a home area shared with the partner (utilities, maintenance);
    - a car area (fuel per km, inspection, IUC road tax).
  - Finance:
    - IRS / e-Fatura deductions;
    - savings goals;
    - trips;
    - supermarket receipt line items;
    - linking repayments to the payment they cover: now part of M11.
- **How work runs:**
  - Plan a milestone with the user. Then build one slice per fresh session; each slice session starts the next itself.
  - Within an approved plan, each finished slice is committed and pushed to `main` once its checks pass. Outside a plan, ask before pushing.
  - Live steps are approved standing (the user, 2026-10-24): once a slice is pushed and CI is green, apply its migrations to the live database, restart the worker, run its backfills and seed what existing users lack. Check each, report counts only, and list what's left for the user. Ask first before anything that deletes or overwrites real data outside those steps. Never open key files.

## Layout and rules of the code

- `backend/`: FastAPI, SQLAlchemy 2.1 async, Alembic, Procrastinate; managed with uv. `frontend/`: Vite, React, TanStack Query/Router, shadcn/ui; pnpm via corepack. `compose.yaml` runs it all.
- **Import layers** (import-linter): `main | worker | cli | ai` > `people` > `jobs` > `finance | health` > `core`; `finance` and `health` never import each other.
- **Scoping:** every finance query goes through `finance/scoping.py` (the accounts the user owns). Another user's accounts never show, not even by name.
  - A joint account's other owner has rows of their own about the same transactions, so **every join from a transaction to the user layer also matches `user_id`**: use scoping's `own_annotation`, `own_assignment` and `own_transfer`.
- **Bank facts vs user layer:** only the sync writes `transactions` and `balance_snapshots`. Everything decided about a transaction lives in the user-layer tables. Precedence: manual > rule > counterparty default > ai.
- **Migrations:** autogenerate against a throwaway Postgres container, then finish by hand: named constraints, enum types created once, downgrade drops them. `tests/test_migrations.py` checks models and migrations agree.
- **Analytics views** (ADR-0006): the AI reads only the `analytics` schema, as a per-member login in the `hub_ai` group; the views filter on `session_user`. They're the SQL twins of `finance/scoping.py`, `finance/kinds.py`, `monthly_sums`, net worth's `load_inputs` with `load_portfolios` and `PriceTable.load`, and investments' `load_investments` and `load_returns`; and Health's `health/scoping.py` (the member's own rows only) with the loaders `load_activity_rows`, `load_recovery_facts`, `load_activity_facts`, `load_run_zone3_floor`, `load_weight`, `load_body_facts` and sleep's `load_nights`, `load_night_days` and `load_hrv_nights`: a change there needs the same change in the views and `ai/views.py`.
  - A view changes only by a new migration. `CREATE OR REPLACE VIEW` keeps its grants but can only add columns at the end. A new view needs `GRANT SELECT … TO hub_ai`.
  - The agreement and security tests in `tests/test_analytics.py` must pass.
  - The MCP server (`hubnisio/ai`, run as `python -m hubnisio.ai`) loads the views into the app's dataclasses and calls its pure functions; `tests/test_ai.py` checks each tool against the app. A shape the API returns comes from a pure function both can call.
  - The AI's one write is `analytics.suggest_category` (an `ai` category, never over a higher source), called only by the `suggest_categories` tool in a read-write transaction; every other tool runs read-only.
- **Tests:**
  - Backend tests use a real Postgres via testcontainers (Docker must be running). Finance API tests share the `home` fixture (`tests/people.py`): two users, each with the seeded categories, and three accounts (two joint, one the owner's alone). The database isn't reset between tests, so `fx_rates`, being global, needs test-only currency codes such as `XTS`.
  - Frontend tests render the whole app with `src/test/render.tsx` (`renderAt`, `mockApi`) and `src/test/fixtures.ts`.
- **Display:** one locale, `en-GB`, in `frontend/src/lib/format.ts`.

## Before every commit

Run with `set -o pipefail`. Never pipe a check into `tail`/`grep` without it: a failure gets swallowed.

```bash
cd backend && uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run lint-imports && REQUIRE_DOCKER=1 uv run pytest
cd frontend && corepack pnpm check:ci && corepack pnpm typecheck && corepack pnpm test && corepack pnpm build
uvx pre-commit run --all-files
```

After changing the API, regenerate the client (CI fails on drift):

```bash
cd backend && uv run python scripts/export_openapi.py && cd ../frontend && corepack pnpm generate:api
```

The user commits to `main` and approves pushes. Check CI with `gh run list` afterwards.

## Dependencies

- Pin new dependencies to releases at least 14 days old.
- pnpm only works as `corepack pnpm` here.
- **shadcn CLI:** pinned to `shadcn@4.21.4`. It calls `pnpm` directly, so it needs a `pnpm` shim on PATH. After adding components:
  - point imports from the `cn` package at `@/lib/utils`;
  - remove `cn` and `next-themes`;
  - decline overwriting existing components.

## Data, privacy, cost

- **Real data:** the live database holds real bank and health data. Report counts and aggregates, not transaction details or health values.
- **Secrets:** they live in `secrets/` (gitignored). Never open or print key files.
- **Cost:** the user watches usage. Work inline, use subagents only when clearly worth it, keep tool output small, and prefer page text over screenshots.

## Gotchas

- **Prices** (ADR-0008): Yahoo Finance is keyless but unofficial, and answers httpx's default User-Agent with 429. An instrument without a symbol needs `cli prices-symbol`.
- **Enable Banking:**
  - at most 4 unattended fetches per account per day;
  - full history only in about the first hour after linking, and BPI gives about 90 days even then;
  - neither bank sends pending transactions or MCCs;
  - Revolut merchant names are per branch, so use brand rules (`bank_counterparty starts_with`).
- **Running services:**
  - The Compose worker doesn't reload code: after backend changes, run `docker compose restart worker`. The API reloads itself. After a migration, run `docker compose up -d api worker` instead: it recreates the `migrate` container from the new image, and an old one fails the next `start` ("Can't locate revision").
  - Schedules fire only while the machine and worker run, and Procrastinate doesn't replay missed ones. `catch_up_syncs` (both domains, every 30 minutes) syncs any active connection with no attempt in 20 hours, so switching the machine on catches up.
  - The frontend dev server is HTTPS with a self-signed certificate: `https://localhost:5173`. Claude's built-in browser pane can't open it. Check pages with `playwright-cli` (installed globally, `%APPDATA%\npm\playwright-cli.cmd` when it isn't on PATH), run from the repo root so it picks up `.playwright/cli.config.json`, which ignores the certificate. Prefer `snapshot` and `find` over screenshots. Its output lands in `.playwright-cli/` (gitignored, since it holds real data).
  - The frontend container keeps its own `node_modules` and runs `pnpm install` only on start: after adding a frontend dependency, run `docker compose restart frontend`, or Vite can't resolve the import.
  - On Windows outside Docker, start uvicorn with `--reload`: psycopg async can't use the default Proactor event loop.
  - Admin commands run in the API container: `docker compose exec api python -m hubnisio.cli --help` (`recategorize`, `detect-recurring`, `fx-backfill`, `ai-login`, …). New migrations: `docker compose run --rm migrate`.

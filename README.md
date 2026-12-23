# Hubnisio

A personal hub with one app per domain: finance first, fitness later. Self-hosted and private.

- Architecture and decisions: [docs/adr](docs/adr/README.md)
- Research notes: [docs/research](docs/research/oss-finance-analysis.md)

## Layout

```
backend/    Python: FastAPI API + Procrastinate worker, SQLAlchemy, Alembic (uv project)
frontend/   React + TypeScript SPA, Vite, TanStack Query/Router, Tailwind (pnpm project)
compose.yaml  Development stack: Postgres, migrations, API, worker, frontend
compose.prod.yaml  Production stack (the server's)
```

## Run it

Needs Docker Desktop, plus uv for the one-time key generation.

First time only:

1. `cp .env.example .env`, then set a real `POSTGRES_PASSWORD` and `HUBNISIO_APP_DB_PASSWORD` (the role the API and worker log in as) and your email as `HUBNISIO_DEV_USER_EMAIL`.
2. Generate the key that encrypts provider secrets. Keep a copy in your password manager; backups are useless without it.
   ```bash
   cd backend && uv run python scripts/generate_encryption_key.py ../secrets/encryption-keys
   ```
3. Start the stack. The first start builds the images and creates the database tables.
   ```bash
   docker compose up --build
   ```
4. In another terminal, create your user, the hub's administrator. In development the API acts as this user when nobody is signed in.
   ```bash
   docker compose run --rm api python -m hubnisio.cli bootstrap --email you@example.com --name "Your Name"
   ```

After that, `docker compose up` starts everything.

The app's **Set up** page (`/setup`) walks each person through linking their banks, Trading 212 and Garmin with their own keys, which are kept encrypted in the database.

- App: https://localhost:5173. It uses a self-signed certificate (Enable Banking only redirects
  to https URLs), so the browser warns the first time: accept it once, before linking a bank.
- API docs: http://localhost:8000/docs

## Signing in

The hub signs you in with a passkey (Face ID, fingerprint or PIN): there is no password. In development nothing changes, since a request without a session still acts as `HUBNISIO_DEV_USER_EMAIL`; any other environment refuses to start with it set, and asks for the passkey.

The administrator adds other people on the **People** page (More, or the sidebar) and sends each their link: it works once, for 24 hours. The same page makes a new link for somebody who lost a device (15 minutes), and removes a person with all their data.

The administrator's own first passkey, and way back in after losing a device, is a one-time link that lasts 15 minutes:

```bash
docker compose exec api python -m hubnisio.cli enrol-link --email you@example.com
```

Add `--reset` for a lost device: it removes all your passkeys, signs every device out and stops their notifications before making the link.

- Passkeys belong to one hostname, the one in `HUBNISIO_PUBLIC_ORIGIN` (default `https://localhost:5173`): those made on `localhost` don't work on another name, so enrol again there.
- A device is signed out after 7 days unused, and after 30 days in any case.
- The **Security** page lists your passkeys and signed-in devices. Changing them, linking a bank and deleting an account ask for the passkey again.
- A new sign-in, passkey or link sends a notification to your devices, and sign-ins, people added and removed, failures and passkey changes are kept in `core.audit_log`.

## Production stack

`compose.prod.yaml` is what the server runs ([ADR-0010](docs/adr/0010-oracle-free-server.md)); it also runs on the PC beside the development one, with its own database. Only the web server (Caddy) has a port, on `127.0.0.1:8080`; put `tailscale serve --bg http://127.0.0.1:8080` in front for HTTPS. There is no development user: sign in with a passkey.

1. Copy `.env.prod.example` to `.env.prod` and fill it in.
2. Put the secrets in `secrets/` (or the folder `HUBNISIO_SECRETS_DIR` names): `encryption-keys`, and the folders `ai`, `push`, `backup` ([Backups](#backups)). On Linux the containers run as user 10001, which must be able to read them, and write `ai` and `push`.
3. Start it:
   ```bash
   docker compose --env-file .env.prod -f compose.prod.yaml up -d --build
   ```
4. Create the user (`bootstrap`, as above, in the `api` service) and an `enrol-link`.

The API and worker log in to Postgres as `hubnisio_app`, which can change rows but not tables; migrations, and `ai-login` (which makes roles), run as the owner in the `migrate` service.

The containers run as non-root with read-only filesystems, no capabilities and memory limits; Postgres has no way out to the internet. Safari sends the session cookie only over HTTPS, so try it locally in Chrome or Edge. CI builds the images for ARM and fails on a known high or critical vulnerability that has a fix, in them or in the locked dependencies.

### The server

The hub's own server is an Oracle Cloud Always Free ARM machine with Ubuntu, set up by [deploy/server-setup.sh](deploy/server-setup.sh). To build it again:

1. In Oracle: a server (`deploy/oracle-retry.sh` keeps asking until there is one) and an empty 50 GB block volume, attached as paravirtualized.
2. Copy the script over and run `sudo ./server-setup.sh base`, then reboot.
3. Join the tailnet: `sudo tailscale up --ssh --accept-dns=false --hostname=hubnisio`.
4. `sudo ./server-setup.sh volume`, which asks for the disk's passphrase. Keep it in a password manager: without it the data is gone.
5. Once SSH works over Tailscale, `sudo ./server-setup.sh close-ssh`.
6. `sudo ./server-setup.sh hub` clones `main` to the encrypted disk, makes the passwords and the encryption key there, builds and starts the hub. Run again, it updates to the latest `main`.
7. Put [deploy/tailnet-policy.hujson](deploy/tailnet-policy.hujson) in Tailscale's access controls and tag the server `server`.

After every reboot the data stays locked and the hub off until you unlock it:

```bash
ssh -t ubuntu@hubnisio "sudo hub-unlock"
```

Admin commands run through `hub-cli`, such as a sign-in link (`ai-login` and `app-login` make roles, so they run in the `migrate` service instead):

```bash
ssh -t ubuntu@hubnisio "sudo hub-cli enrol-link --email you@example.com"
```

### A public address

Not switched on until the penetration test has passed (M5, S6). [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) gives the hub a normal web address with nothing to install, through a second port (`HUBNISIO_PUBLIC_PORT`, 8081) that answers only when Funnel says who the visitor is:

```bash
tailscale funnel --bg --proxy-protocol=2 --tls-terminated-tcp=443 tcp://127.0.0.1:8081
```

Never point Funnel at port 8080. That one is for `tailscale serve`, and trusts what it's told about the visitor.

Sign-in limits count each visitor apart: ten failures in 15 minutes and that address waits, nobody else. To see what a stranger gets, run this against a stack with made-up data (it fails sign-ins on purpose):

```bash
cd backend && uv run python scripts/check_public.py --port 8081 --origin <HUBNISIO_PUBLIC_ORIGIN>
```

## Backups

The production stack's `backup` service takes a `pg_dump` every night at 02:00 UTC (or when the machine is next on), and [restic](https://restic.net) encrypts it before it leaves. The hub alerts your devices when the last good backup is over 48 hours old. It keeps 7 daily, 4 weekly and 12 monthly backups.

Keep these in a password manager; without them a backup is useless or incomplete: the restic password, `secrets/encryption-keys` (it opens the bank, Trading 212 and Garmin keys in the database), `.env.prod`, and the two storage keys below. Trading 212 and Garmin keys can be made again, and `ai-login` and passkeys are redone or restored.

### Set up (Backblaze B2, free up to 10 GB, no card)

1. Make a **private** bucket. Under its lifecycle settings, keep prior versions for **90 days** (`daysFromHidingToDeleting = 90`). Don't choose "keep only the last version": it would let someone who broke in destroy the history within a day.
2. Make two application keys, both limited to that bucket:
   - for the server: `listBuckets`, `listFiles`, `readFiles`, `writeFiles`, and **not** `deleteFiles`, so it can hide files but never delete them;
   - for the PC: read and write, which may delete. It never goes to the server.

   The web page only offers "Read and Write", which includes deleting; make the server's key with the [b2 command-line tool](https://www.backblaze.com/docs/cloud-storage-command-line-tools): `b2 key create --bucket <bucket> hubnisio-server listBuckets,listFiles,readFiles,writeFiles`.
3. Put `restic-password` (long and random) and `s3-credentials` (the server's key) in `secrets/backup/`:
   ```ini
   [default]
   aws_access_key_id = <keyID>
   aws_secret_access_key = <applicationKey>
   ```
4. Set `HUBNISIO_BACKUP_REPOSITORY=s3:https://<the bucket's endpoint>/<bucket>` in `.env.prod`, bring the stack up, and then create the repository and take the first backup:
   ```bash
   docker compose --env-file .env.prod -f compose.prod.yaml run --rm --no-deps backup init
   docker compose --env-file .env.prod -f compose.prod.yaml run --rm backup now
   ```

To try it without an account, set `HUBNISIO_BACKUP_REPOSITORY=/repo`, which keeps the repository in a volume on the same machine.

### Prune, from the PC

About once a month, with the PC's key in a folder of its own (with `restic-password` beside it):

```bash
docker compose --env-file .env.prod -f compose.prod.yaml run --rm --no-deps -v /path/to/prune-secrets:/run/secrets/backup:ro backup prune
```

Look at what `… backup restic snapshots` lists first: a snapshot you didn't expect means someone else has been writing. Removed files stay recoverable in B2 for 90 days. Now and then, `… backup restic check --read-data-subset=10%` reads part of the repository back.

### Restore into an empty stack

On a machine with this repository, `.env.prod` (the same `POSTGRES_USER`) and `secrets/` back in place:

```bash
docker compose --env-file .env.prod -f compose.prod.yaml up -d db
docker compose --env-file .env.prod -f compose.prod.yaml run --rm --no-deps -e PGUSER=<POSTGRES_USER> -e PGPASSWORD=<POSTGRES_PASSWORD> backup restore
docker compose --env-file .env.prod -f compose.prod.yaml run --rm --no-deps -e PGUSER=<POSTGRES_USER> -e PGPASSWORD=<POSTGRES_PASSWORD> backup counts
docker compose --env-file .env.prod -f compose.prod.yaml up -d --build
docker compose --env-file .env.prod -f compose.prod.yaml exec api python -m hubnisio.cli check-secrets
```

`restore` takes the latest backup, or a snapshot ID after it, and refuses a database that isn't empty. `counts` prints rows per table, to compare with the source (`core.backups` is one short: a backup is recorded after its dump is taken). `up` then recreates the database logins, and `check-secrets` decrypts every stored provider secret. Run `ai-login` again for members who use the AI.

## On the iPhone

The hub opens on the phone as an installed web app (M9, [plan](docs/design/m9-iphone.md)), through [Tailscale](https://tailscale.com), only while the PC and the stack run. Nothing is public: the tailnet holds only your own devices, and nobody else may join it while the development stack logs everyone in as the dev user.

First time only:

1. Install Tailscale on the PC and on the iPhone (App Store), and sign in to the same tailnet on both.
2. In the [admin console](https://login.tailscale.com/admin/dns), turn on MagicDNS and, under it, HTTPS Certificates.
3. Find the PC's name: `tailscale status --json` shows it as `Self.DNSName`, such as `my-pc.tail1234.ts.net` (without the trailing dot). Put it in `.env` as `HUBNISIO_PHONE_HOST`, then recreate the containers: `docker compose up -d`.
4. Put the phone's build on the tailnet, once (it stays across restarts):
   ```bash
   tailscale serve --bg http://127.0.0.1:4173
   ```
   Never use `tailscale funnel`: that would put the hub on the internet.
5. On the iPhone, open `https://<that name>` in Safari, then Share → Add to Home Screen.

The `phone` service serves a production build on port 4173 (the dev server on 5173 keeps hot reload). It builds when it starts, so after frontend changes:

```bash
docker compose restart phone
```

The app's icon is drawn from one square SVG, `frontend/public/app-icon.svg` (a placeholder for now). Draw it full-bleed with its subject inside the middle 80%, then regenerate the PNGs and commit them:

```bash
cd frontend && corepack pnpm icons
```

The app keeps only its own files on the phone (a service worker in `frontend/sw/sw.ts`), never the hub's data: with the PC off it opens and says the hub can't be reached. A new build shows "New version" with a Reload button.

### Notifications

The hub can send alerts to the installed app (iOS 16.4 or later): a bill due tomorrow, a budget overspent, a sync failing for a day, the Garmin key lapsing. They come from the PC's worker, so only while it runs, between 08:00 and 22:00 (`HUBNISIO_ALERTS_TIME_ZONE`, default Europe/Lisbon), and each once; a PC that was off sends what it missed when it's back.

1. Make the hub's push key, once. It lands in `secrets/push/` and is never printed; keep it, since a new key would silently cut off every phone.
   ```bash
   docker compose exec api python -m hubnisio.cli push-keys
   ```
2. In the installed app on the iPhone: More → Notifications → Turn on, and allow notifications. Send a test from there, or from the PC:
   ```bash
   docker compose exec api python -m hubnisio.cli push-test --email you@example.com
   ```

Each alert can be switched off on that page. If Apple refuses the pushes, set `HUBNISIO_PUSH_SUBJECT` in `.env` to a `mailto:` address of yours (it goes to Apple with each push) and `docker compose up -d`.

Link banks on the PC: Enable Banking redirects back to `localhost`. `tailscale serve status` shows what's served, `tailscale serve reset` stops it.

## Using the hub from Claude

Claude Code and Claude Desktop can read your data through the hub's MCP server ([ADR-0006](docs/adr/0006-ai-access.md)). It runs in the api container and connects as your own Postgres login, which can only read the `analytics` views and suggest categories. So it sees what you see in the app, and the only thing it can change is a category suggestion. Every tool call is recorded in `core.ai_calls`, without the data it returned.

1. Turn it on: set `HUBNISIO_AI_ENABLED=true` in `.env`, then rebuild and recreate the containers. The stack must be running whenever Claude uses the server.
   ```bash
   docker compose up -d
   ```
2. Create your login. The command prints its role name (`hub_ai_…`) and writes its connection string to `secrets/ai/<role>`.
   ```bash
   docker compose run --rm migrate python -m hubnisio.cli ai-login --email you@example.com
   ```
3. Register the server in Claude Code. Replace `/path/to/Hubnisio` with the folder you cloned into (on Windows, for example `C:/Users/you/projects/Hubnisio`) and `<role>` with your role name. Add `--scope user` to use it from any folder. In Git Bash, put `MSYS_NO_PATHCONV=1` in front, or it turns `/run/secrets/…` into a Windows path.
   ```bash
   claude mcp add hubnisio -- docker compose -f /path/to/Hubnisio/compose.yaml exec -T -e HUBNISIO_AI_DSN_FILE=/run/secrets/ai/<role> api python -m hubnisio.ai
   ```
   `claude mcp list` should then show it as connected; "Failed to connect" usually means a wrong path or a stopped stack. The tools show up in Claude Code sessions started after that.
   For Claude Desktop, add the same command to `claude_desktop_config.json` (Settings → Developer → Edit Config):
   ```json
   {
     "mcpServers": {
       "hubnisio": {
         "command": "docker",
         "args": ["compose", "-f", "/path/to/Hubnisio/compose.yaml", "exec", "-T",
                  "-e", "HUBNISIO_AI_DSN_FILE=/run/secrets/ai/<role>",
                  "api", "python", "-m", "hubnisio.ai"]
       }
     }
   }
   ```

The tools: `list_accounts`, `list_categories`, `search_transactions`, `spending_summary`, `cashflow`, `budget_status`, `recurring_payments`, `balances`, `net_worth_history`, `investments`, `uncategorized_overview`, and `query_sql` for anything else (one read-only query over the views, at most 500 rows, 5 seconds).

To categorize with Claude, run the server's `categorize_uncategorized` prompt (in Claude Code: `/mcp__hubnisio__categorize_uncategorized`). Claude goes through what has no category, merchant by merchant, and saves its picks with `suggest_categories`. A suggestion counts at once but has the lowest precedence: it never replaces a category you, a rule or a merchant's default set, and a rule or default that applies later replaces it. The Transactions page marks each one "AI" and filters them under "Suggested by AI"; the overview counts them. Approve one with the ✓ next to it, or every one listed with "Approve the N shown", and it becomes yours, as if you'd picked it. Picking another category replaces it.

To turn it off, set `HUBNISIO_AI_ENABLED=false` and run `docker compose up -d` again. To cut off one member, add `--revoke` to the `ai-login` command. Each member who wants it gets their own login and registers it in their own Claude.

## Linking Trading 212

The hub reads a Trading 212 Invest account through Trading 212's own API, with a read-only key ([ADR-0008](docs/adr/0008-investments.md)). The key is kept encrypted in the database and never shown again.

1. In the Trading 212 app, go to Settings → API (Beta) and generate a key on the live account. Tick only **Account data**, **History**, **Portfolio** and **Metadata**: no orders and no pies, so the key can't trade. Metadata gives the holdings' types (ETF, stock); without it the hub syncs anyway and leaves them blank. If your public IP address doesn't change, limit the key to it. Copy the key and the secret; the secret is shown only once.
2. On Bank connections, choose **Link Trading 212**, which has these steps too, and paste both. The hub checks the key against the account summary before saving it, then fetches the whole history.

The account then shows on the Accounts page with its value (cash plus holdings at market value), and on Bank connections with "Sync now"; the scheduled syncs include it. The Investments page shows its cash, cost and result, each holding, and the dividends and interest it paid per month. It starts outside net worth: switch on "Include in net worth" on the Accounts page to count it, at its cash plus its holdings at each day's price, rebuilt from its trades. The Investments page checks that rebuild against Trading 212's own value, and shows the returns over a period: the result broken down into price movements, dividends, interest and fees, the time- and money-weighted returns, and the value against net deposits. Deposits and withdrawals pair with the bank's side as transfers, and dividends, interest and fees get their categories from rules. If Trading 212 later rejects the key (deleted, or your IP address changed), the connection shows "Needs linking again": choose **New key** there and paste a new one. The account keeps its history. Each member links their own key.

Daily prices come from Yahoo Finance, fetched by the worker every afternoon. To fetch every day missing since each holding was bought (after linking, say), and the exchange rates of the instruments' currencies:

```bash
docker compose exec api python -m hubnisio.cli prices-backfill
docker compose exec api python -m hubnisio.cli fx-backfill
```

If an instrument has no symbol found ("no symbol found" in the output), look it up on Yahoo Finance and set it by hand, e.g. `prices-symbol --ticker VUSAl_EQ --symbol VUSA.L`; `--auto` forgets it again.

## Linking Garmin

Health reads a member's Garmin data through Garmin's Connect Personal API, with a personal key ([ADR-0009](docs/adr/0009-health-garmin.md)). Only that member ever sees it. The key is kept encrypted in the database and never shown again.

1. On connect.garmin.com, make a personal API key and note the date it expires (a year at most).
2. On Health's Garmin page, choose **Link Garmin**, paste the key and give that date. The hub tries the key, reads your time zone, and queues the first sync, which reads the past two years (it takes a while: Garmin is asked politely, a day at a time for the night's detail).

The worker syncs every morning; `garmin-sync` syncs now, `garmin-backfill --since YYYY-MM-DD` reads days again, and `garmin-renormalize` rebuilds the health tables from the stored replies. Each prints counts only. When the key lapses or Garmin rejects it, make a new one and choose **New key** on that page.

## Work on it without Docker

Needs [uv](https://docs.astral.sh/uv/) and Node 24 (pnpm comes through corepack). The database still runs in Compose: `docker compose up db migrate`.

```bash
cd backend && uv sync && uv run uvicorn hubnisio.main:app --reload
cd frontend && corepack pnpm install && corepack pnpm dev
```

## Checks

These are the same checks CI runs.

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run lint-imports && uv run pytest
cd frontend && corepack pnpm check && corepack pnpm typecheck && corepack pnpm test && corepack pnpm build
```

The database tests start a throwaway Postgres in Docker. They're skipped locally if Docker isn't running.

After changing the API, regenerate the typed client (CI fails if you forget):

```bash
cd backend && uv run python scripts/export_openapi.py && cd ../frontend && corepack pnpm generate:api
```

Git hooks (ruff, Biome, gitleaks): `uv tool install pre-commit && pre-commit install`.

# Storydump

Storydump helps you reuse eligible media from your own Instagram feed posts
as Stories. Connect a supported professional account, choose your posting
schedule and sources, then review waiting Stories in the web Queue. If past
posts are off or unavailable, use a Google Drive folder with eligible media.
Telegram review cards are optional.

With direct publishing enabled, approval requests publishing through the
Instagram API. For a manual Story, a teammate posts it in Instagram and then
chooses *Posted myself*.

**Storydump is in early access.** To try it,
[join the waitlist at storydump.app](https://storydump.app/#waitlist). Already
have an account? [Sign in](https://storydump.app/login).

The rest of this page is for developers working on the service itself: a
hosted, multi-tenant Instagram Story scheduling service with Telegram-based team
collaboration. It runs as one deployment that we operate, so nobody installs it
to use Storydump.

## Features

- **Instagram past posts**: reuse eligible media from a connected professional account's own feed posts as Stories. The [past-posts guide](documentation/operations/instagram-past-posts-review.md) covers account access, setup and limits.
- **Google Drive as another source**: optionally connect Drive and choose folders for media you want to share, whether or not it has appeared on Instagram before.
- **Your posting mix**: turn sources on or off and choose how often each source appears in an account's rotation, combining Instagram past posts and Drive folders (`src/services/target/category_mix.py`).
- **Scheduling per workspace**: posts per day, a posting-hours window and a timezone (`workspaces.posts_per_day`, `posting_hours_start`/`_end`, `tz`); an account may override them. The worker's clock mints one slot per account as it falls due.
- **Approval on Telegram and on the web**: a Story awaiting a decision appears in the web Queue and can also be delivered as a card to bound Telegram chats. Available actions depend on current publishing settings. A slot with no eligible media can notify bound chats at most once a day per account (`src/services/target/scheduler.py`).
- **Manual or API publishing, per workspace**: with `api_publishing_enabled` off a person posts and taps *Posted myself*; with it on, *Post now* runs the publish pipeline (selected source → Cloudinary → the Instagram Graph API). Dry run and pause are workspace settings too.
- **Locks**: a posted item is locked for that account for the repost TTL (30 days by default), a skipped one for the skip TTL (45 days by default), a rejected one until someone allows it again in the Library, and one with a Not before date until that day (`post_locks`).
- **Audit trail**: every state change of a story writes an `audit_events` row by trigger, naming who acted and through which channel; `storydump story <intent_id>` reads the timeline.
- **Tenancy**: workspaces with members and roles (owner, admin, member). Tenant tables carry row-level-security policies keyed on the workspace (`07_row_security.sql`); whether the deployed login is subject to them is what `storydump posture` reports.
- **A console**: the `storydump` CLI reads the ledger and writes through the same command port the card and the web use.

## How it works

1. A person signs in with Google on the web. Invited members can choose their workspace and review waiting Stories in Queue. An owner or admin setting up a workspace starts the Instagram connection from Settings. If Storydump offers the past-posts choice, it starts On for a new connection. They make that choice before selecting Continue to Instagram and reviewing account access and content publishing permissions.
2. The worker indexes past feed posts when enabled and syncs any connected Drive folders into `media_items`. The posting mix controls which sources are on and their shares of the account's rotation.
3. The elected clock ticks in the database (`fn_clock_tick`): for each account whose next slot is due it mints a `plan_slot` job and advances the slot cursor. The job picks a media item and inserts a `post_intents` row in `scheduled`.
4. The prompt sweep checks suitability and can advance the Story to `awaiting_approval`. A configured rule can approve it automatically. Review cards for bound chats go through `channel_outbox`.
5. A member acts — on the card, in the web Queue, or with a `storydump` write verb. All three hand the same command to the command port (`src/services/target/commands.py`).
6. An approval in an API-publishing workspace enqueues the `publish_pipeline` job: a checkpointed ladder (transit upload, container, poll, publish) in which no database transaction spans a provider call.

There is one tier, `src/services/target/`.

Where it runs: the worker and the API are two Railway services from this repository with start commands matching `Procfile`, the database is Neon PostgreSQL, and the web front end in `landing/` deploys to Vercel — `documentation/guides/cloud-deployment.md`. Python 3.12 or newer (`setup.py`; CI runs 3.12).

Operators: see the [retention policy](documentation/operations/retention-policy.md) for the periodic cleanup boundary and data classes that accumulate.

## Local Development Setup

These steps stand up a development environment for working on storydump. They
are not a deployment guide — the service runs as one hosted deployment we
operate, and tenants are provisioned on it rather than installing their own.

**Never point a local process at production.** The worker posts to Instagram for
whatever database it is pointed at.

### 1. Installation

```bash
# Clone repository
git clone https://github.com/chrisrogers37/storydump.git
cd storydump

# Create the virtual environment (.venv/, where the Makefile's test targets look first)
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Install the package and the `storydump` CLI (the `cli` extra)
pip install -e '.[cli]'
```

`make install` runs the two `pip` lines.

### 2. Configuration

```bash
cp .env.example .env    # or: make env-example
```

`.env.example` lists every variable the code reads, with what each one does.
No variable is required to load settings; a process needs what it reads:

- `TARGET_DATABASE_URL`: each process's runtime connection string: `svc_ingress` for the API and `svc_worker` for the worker. The worker exits 2 without it; the API answers 503 on every data route.
- `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`: what `make create-db`, `make init-db` and the test harness connect with. No deployed process reads them.
- `DATABASE_URL`: the database-owner login the migration runner applies the schema with. Locally `make init-db` builds it from the `DB_*` components.
- `ENCRYPTION_KEY`: a Fernet key for the stored credentials, the same one on the API and the worker; neither starts without a valid one (the test suite needs one too).
- `TARGET_TELEGRAM_BOT_TOKEN` and `TARGET_TELEGRAM_BOT_USERNAME`: the bot the worker sends with. Without them the worker runs with its Telegram channel parked.
- `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`: all three, or the publish kind parks by name.
- `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`: the OAuth client a Drive grant is minted and refreshed with.

The code loads only the `Settings` fields from `.env`. The run-time reads —
`TARGET_DATABASE_URL`, the bot token, the worker's knobs — come from the process
environment: `make run` exports `.env` for you, a bare `python -m src.main` or
`uvicorn` does not.

### 3. Database Setup

```bash
# Create the database, then build the schema on it
make create-db init-db      # the same as: make setup-db
```

`make init-db` builds an empty database from the SQLAlchemy models and the SQL
files in `src/models/target/ddl/`, then runs `runner adopt` and `runner apply`.
`DB_USER` owns the database and needs `CREATEROLE` for the cluster-wide service
roles. The builder creates the schema in one transaction and refuses an
existing schema it does not recognize. `make reset-db` drops and rebuilds the
local database.

The builder creates `svc_ingress` and `svc_worker` without passwords. As the
local database owner, set a password for each in `psql` (replace the owner and
database placeholders with the `DB_USER` and `DB_NAME` you configured):

```text
psql 'postgresql://<owner>@localhost:5432/<database>'
\password svc_ingress
\password svc_worker
\q
```

Use `svc_ingress` in `.env`'s `TARGET_DATABASE_URL` for the API, and give the
worker its `svc_worker` URL when starting it below. Percent-encode reserved
characters in URL passwords; the owner login stays in the `DB_*` settings.

`scripts/migrations/000_initial.sql` is an empty base marker. Adoption records
it without executing it; later migrations apply on top of that base. The
runner refuses to execute an unrecorded `000`.

On a database built from schema code, such as production's,
adoption records `000`, `001` and `002`, so automatic `runner apply`, including
the deployment pre-step, has nothing owed. The
[cutover runbook](documentation/operations/schema-cutover.md) records the
production cutover as performed.

`make validate-env` loads the settings and builds the key ring, as both services do at startup, and
`make check-health` asks the deployed API.

On Linux with FFmpeg installed, run tests without a database by leaving the
`DB_*` variables unset and supplying a fresh local encryption key:

```bash
ENCRYPTION_KEY=$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())') pytest tests/ -q
```

Database-backed tests skip without PostgreSQL. The
[testing guide](documentation/guides/testing-guide.md#giving-the-gates-a-server)
shows the required-database run and a Linux Docker recipe for macOS, where
media resource-limit isolation requires a Linux test environment.

### 4. Run the API and the worker

The `Procfile` names the two processes.

```bash
# The API (the Procfile's `web` line): GET /health, /api/v1 (and /openapi.json under API_DOCS=1, never in production)
export TARGET_DATABASE_URL='postgresql://svc_ingress:<password>@localhost:5432/<database>'
uvicorn src.api.app:app --port 8000

# The worker (the Procfile's `worker` line), in the foreground. `make run`
# exports `.env` into the process; a bare `python -m src.main` does not read it
# and refuses to boot without TARGET_DATABASE_URL in its environment.
# A make command-line variable overrides the API URL loaded from .env.
make run TARGET_DATABASE_URL='postgresql://svc_worker:<password>@localhost:5432/<database>'
```

The web front end is `npm --prefix landing run dev` (http://localhost:3000); it
calls the API at `TARGET_API_URL` (`BACKEND_URL` is the fallback when that is
unset; `landing/.env.local.example`).

### 5. Connect media and set the schedule on the web

If you joined a workspace as a member, open Queue to review waiting Stories.
Ask a workspace owner or admin to connect Instagram or change the posting
schedule.

For workspace setup, choose **Connect Instagram** under Settings › Connections
for a supported professional account. If Storydump offers **Use my past posts
as a content source**, it starts On for a new connection. Make your choice
before selecting **Continue to Instagram**. On Instagram's screen, review
the account access and content publishing permissions. Reconnecting keeps
your saved past-posts setting.

Use **Posting mix** in Settings to turn past posts on or off and set their
share of the rotation. To include other media, connect Google Drive under
Settings › Connections and add folders to the mix.

Set the schedule on the Posting Schedule card under Settings › Publishing. The
worker checks enabled sources for eligible media as slots fall due. Open the
web Queue for Stories waiting for review. Telegram cards are optional. The
current publishing and approval settings determine who acts. The [past-posts guide](documentation/operations/instagram-past-posts-review.md)
explains the account requirements and source controls.

## The `storydump` CLI

Install the CLI with `pip install -e '.[cli]'`. For the standard commands
below, mint a token under Settings › API tokens.

```bash
storydump login                        # the token from the prompt or stdin
storydump whoami
storydump floating --watch             # approved stories waiting to post
storydump story <intent_id>            # one story's whole timeline
storydump burst --since 3h             # what the last burst did
storydump skip <story> --workspace <ws>
storydump health
storydump deploys --watch
storydump doctor
```

`storydump --help` lists every verb by section (auth, reads, writes,
environment).
Everything goes over HTTP — the storydump API, and for `deploys`, `doctor` and
`webhook` your own Railway login and Telegram's Bot API; the CLI never opens a
database.

### Connect one workspace to the CLI or Codex

`storydump owner --help` works offline. If you’re eligible for the workspace,
run `storydump owner connect --alias studio` and approve read-only access in
Settings › Connections. Then run these reads.

```sh
storydump owner list --workspace studio --json
storydump owner workspace_status --workspace studio --json
storydump owner planned_stories --workspace studio --limit 1 --offset 0 --json
```

Only the member can start or approve a connection. Codex requires its own
approval. After the CLI connection expires, reconnect with a fresh alias. An
API token cannot stand in for this permission. Discovery lists the permitted
operations. Only a successful product read updates the last verified read time.
See [CLI and Codex setup](documentation/operations/owner-read-canary.md#client-setup)
and [planning examples and limits](documentation/guides/owner-planning.md).
Existing connections keep their approved reads. Planning includes the UTC
calendar and Stories awaiting approval on eligible connections. Owners can
add account and source readiness with a separate approval for each client.
Use a fresh CLI alias with `storydump owner connect --alias studio-ready --access planning-and-readiness`
or the separate Codex entry in Settings. Check the seven tool names before
approving. Installing the CLI leaves consent unchanged.

Under **Settings → Connections → How to connect**, owners can also choose
**Workspace settings only**, **Story history only**, **Forecast, content supply and activity**,
**Private Settings guidance** or **All reads**. Start a fresh CLI alias with
`--access settings`, `--access history`, `--access insights`, `--access controls`
or `--access all-reads`. The last option includes thirteen reads.
Use `storydump owner profiles` to find your local aliases offline. For Codex, use the matching separate entry shown
in Settings. [Learn how to interpret posting evidence](documentation/guides/owner-planning.md#check-settings-and-recent-outcomes).
History gives you signed-in review links without media or captions. All these choices are read-only.
To [request a posted Story preview](documentation/guides/owner-planning.md#request-a-posted-story-preview),
select **Allow posted Story previews in chat** for a new connection with history.
That client may keep a copy after you withdraw access.

For [reviewed changes](documentation/guides/owner-planning.md#review-a-change),
choose permissions for each client in Settings. A new management connection
can propose settings, workspace names, scheduled Stories and repeat rules,
queue decisions, library edits, Drive syncs, approval rules and posting weights.
[Match an item or source and check the result](documentation/guides/owner-planning.md#plan-and-manage-stories).
You confirm in Settings by default. You can separately trust a client to
relay your explicit reply in chat. Changes that could start or accelerate
automatic posting need additional permission. Always read the impact first.

With separate destination permission you can add a handle without connecting
Instagram. Leave it unscheduled or review the first slot and inherited pace.
Starting the schedule also requires publishing controls.

A separate [Team permission](documentation/guides/owner-planning.md#manage-team-access)
allows an exact email lookup and reviewed member invitations, withdrawals
and removals. The address can stay in chat or shell history. Role changes,
ownership and credentials stay private.

To [review and queue a Story](documentation/guides/owner-planning.md#review-and-queue-a-story),
allow publication for a new connection. Confirm the exact Drive photo and
destination in Settings. For a conversation-only review, also allow proposed
photos and trusted chat confirmation. A queued Story still needs a provider
outcome. Check the signed-in link before deciding what to do next.

Revoke one connection to end its access. **Stop all my connections** covers
your active and pending connections across all workspaces and leaves teammates
alone. If the reply is lost, check the original receipt in Settings before
deciding whether to try again. An empty list alone cannot confirm the stop.

## Telegram

The product runs one bot. It is an adapter of the API, not a command console:

- **`/start` links.** The web mints the deep links, and the payload's prefix
  decides what `/start` does: `link-…` links your Telegram identity to your
  account, `bind-…` (opened through "add to group") binds that group to a
  workspace. Those two are the registered lanes
  (`src/services/target/telegram_dispatch.py::build_router`); any other prefix
  is refused — named in the log, unanswered in the chat — and a bare `/start`
  in a DM is greeted. An invitation is accepted on the web (`/join/<token>`),
  not in the chat.
- **The approval card.** Each story awaiting approval gets a card in every bound
  chat with **Post now**, **Posted myself**, **Skip**, **Reject**,
  **Open Instagram** and **Configure**. **Post now** checks direct publishing
  when tapped. If it’s off, the alert explains how to turn it on and the story
  stays open. An item with a link to add is posted by hand, so its card shows the
  link and has no **Post now**. An accepted decision updates the card. A story parked for
  review gets its own card: *It posted*, *Not there
  — post again*, *Give up* (`src/services/target/prompts.py`).
  One that was never posted says why, and offers *I posted it myself*, *Post
  again* and *Give up*.
- **Group membership.** A person with a linked Telegram identity who writes in
  a bound group becomes a member of that group's workspace;
  leaving the group removes nothing (`src/services/target/membership_sync.py`).

Typed commands are not served: a `/pause` or an "approve" typed in a chat is not
dispatched. Pause, resume, the schedule and the queue live on the web and
in the `storydump` verbs.

Telegram delivers to the API's webhook (`POST /webhooks/telegram`); the worker
only sends.

## Development

### Running Tests

The suite runs against a local PostgreSQL. Without one, database-backed tests
in the root suite and under `tests/scripts/` skip. CI sets
`REQUIRE_TEST_DATABASE=1` so a database that fails to come up is a failure;
[`documentation/guides/testing-guide.md`](documentation/guides/testing-guide.md#giving-the-gates-a-server)
has the throwaway-server recipe.

```bash
# Everything (pytest.ini turns coverage on)
pytest

# One area
pytest tests/src/services/

# Without coverage (faster)
pytest --no-cov

# The tests marked `unit` / `integration` — marked subsets, not the whole of either kind
pytest -m unit
pytest -m integration
```

### Project Structure

```
storydump/
├── src/                    # The API and the worker
│   ├── api/               # FastAPI: app.py, principal.py, the OAuth clients, routes/ (auth, v1, tokens, ops, webhooks, meta, retired)
│   ├── channels/          # Telegram transport and webhook registration
│   ├── config/            # settings.py (no variable is required), constants, defaults
│   ├── exceptions/        # Typed errors: base, identity, telegram, tenancy
│ ├── models/target/ # Declarative schema and SQL DDL, built together
│   ├── services/target/   # The tier: the command port, the ledger, jobs, the clock, the publish pipeline, the outbox, the provider adapters, the read views
│   ├── utils/             # datetime_utils, encryption, logger
│   ├── worker.py          # The worker's composition root
│   └── main.py            # The worker entrypoint (dispatches to worker.py)
├── storydump_cli/         # The `storydump` console (an HTTP client of the API)
├── landing/               # The Next.js site and dashboard (deployed on Vercel)
├── scripts/ # migration_runner.py, migrations/, schema checks
├── tests/                 # src/, scripts/ (the DB gates), storydump_cli/
├── documentation/         # Guides
├── Procfile               # worker: python -m src.main · web: uvicorn src.api.app:app
├── nixpacks.toml          # FFmpeg package source for both Railway services
└── Makefile               # install, create-db, init-db, run, test, …
```

## Documentation

📚 **[Complete Documentation Index](documentation/README.md)**

Key resources:
- **[Quick Start Guide](documentation/guides/quickstart.md)** - Start here: using, developing, or operating Storydump
- **[Deployment Guide](documentation/guides/deployment.md)** - Production deployment checklist
- **[Testing Guide](documentation/guides/testing-guide.md)** - How to run and write tests

## License

MIT — see [`LICENSE`](LICENSE).

## Support

For issues and questions, please open a GitHub issue.

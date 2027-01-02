# Workspace connections

## Eligibility

An eligible current member can connect the installed CLI and Codex separately
to one workspace, at any time. Each requires its own explicit approval in
Settings › Connections. Read access covers pause and dry-run flags and bounded
planned Story times and states. A separately approved owner connection can
also read aggregate account and source readiness, workspace defaults or recent Story outcomes. History includes signed-in review links. An owner can
separately allow a particular client to request posted Story previews.
These reads cannot send captions, schedule, approve or publish. A fresh owner management grant can propose
settings, scheduling, library, source and queue actions. Publication needs
a separate permission and a decision about the exact photo. Changes can enable automatic publishing. Other people and workspaces remain ineligible.
Revocation and personal stop remain available when enrollment is off.

## Private release selection

Before activation, verify the approved deployment, production role, trusted
edge and [API command](../guides/cloud-deployment.md#required-dashboard-start-commands).
Verify the Settings relay and redaction, secure storage, [capacity and
retention](owner-read-issuer.md#retention-and-rollout-gates) and withdrawal.
Obtain owner authorization for the exact pair. Never record identifiers,
selection material, authorization links, credentials or results in a repository,
shell history, analytics, logs or public evidence.

1. Use the ordinary production API command. Leave `OWNER_READ_SELECTION` absent
   for management only. Never set it on the worker, frontend, previews or
   shared environments. No custom launcher, storage volume or migration is needed.
2. Use the reviewed contract version for this selection. Keep `sd2` for the
   existing two reads. Use `sd3` only for a separately authorized four-read
   selection after the replacement procedure below. On a trusted device,
   construct the ASCII context by joining that version, the Railway environment
   and API service IDs and a ten-digit generation with colons. Use lowercase
   canonical UUIDv4s throughout. The generation is the
   earliest permitted consent creation time in UTC Unix seconds. Append the
   member and workspace IDs in that order with colon separators, then take
   SHA-256 over the resulting bytes with no newline. Set the **sealed** API
   variable to the context, a colon and the lowercase hex digest. Never send
   the two raw subject IDs. Check the staged change affects only this service.
3. After deploy, verify revision, health and drain. Check discovery and the
   signed-in Connections panel in the chosen workspace. Metadata alone cannot
   prove the member matches. Missing or invalid configuration, deployment
   mismatch or contract drift leaves management only. A well-formed unmatched
   digest offers no clients to the member. Never broaden eligibility to debug.
4. Preserve the selection across compatible releases. The contract fingerprint
   covers the sorted-key JSON of that catalog's tools for `ws_selected`.
   On an sd3 seat, owners can authorize separate sd4, sd5 and sd6 registrations.
   Settings or history selects sd5. Readiness without either selects sd4.
   Preserve the existing selection and generation. Never set an sd4, sd5 or sd6
   selection. No release expands an existing grant. Serve compatible Settings
   first and verify that all API instances understand the new registrations
   before starting fresh approvals. An extension pin mismatch disables that
   version. A shared definition change can affect multiple pins. Verify existing
   planning reads and management before proceeding. The original session
   and credential deadlines still apply.

### Disable or replace

Keep API and dashboard builds that understand every reviewed version, including
sd4, sd5 and sd6, even when enrollment is closed. A pending, expired or revoked row can
prevent older builds from showing the entire page of connections.
If an older build is unavoidable, keep reads closed and restore a compatible
management build before relying on individual revoke controls. Personal stop
and receipt lookup remain available independently of that list. Stop affects
all of the member's connections and requires their explicit decision.

For an authorized eligibility replacement or shutdown only, remove the variable,
deploy and drain **all** older API instances. Verify
discovery and both resources are unavailable and authenticated management
still works. A running instance retains its original selection. Obtain
confirmed withdrawal of previous connections before reactivation. A removed
setting alone does not revoke stored approvals. Never restore an enabled
snapshot or reuse a retired selection. Only after verified drain and withdrawal
use a fresh generation strictly later than drain. Verify the new deployment,
then have the member start separate CLI and Codex approvals. Check that
each consent screen lists exactly the tools expected for its scopes.
Stop on any mismatch. A restored old configuration
cannot detect its own retirement. Keep access closed on uncertainty.

## Local rehearsal

Use a clean checkout with the project's test and CLI dependencies, PostgreSQL
server tools on PATH and no service configuration, credentials or providers.
Run from the repository root. Keep the worker off.

```sh
python -m tests.owner_reads.demo proof
REQUIRE_TEST_DATABASE=1 python -m pytest --noconftest -o addopts= \
  tests/owner_reads/postgres.py tests/owner_reads/actions_postgres.py \
  tests/owner_reads/test_owner_proposals.py tests/owner_reads/test_owner_oauth_http.py \
  tests/owner_reads/test_owner_release.py tests/owner_reads/test_owner_reads.py \
  tests/owner_reads/test_owner_readiness.py tests/owner_reads/test_owner_inspection.py tests/test_agent_docs.py
```

The demo compares fixture adapters. The PostgreSQL suite creates its own
socket-only cluster. Its composed-app test runs the CLI parser and MCP requests
through FastAPI with separate credentials, including the sealed contract
versions using fictional identities. Browser consent and keychain storage
are simulated. Exercise overlapping generations locally to prove earlier
approvals, codes and credentials cannot cross versions. Require no skips. Check the installed CLI
package separately and run the Settings tests with
`npm --prefix landing test -- owner-connections`. Verify the panel at phone
and desktop widths, including reload after a lost stop response.

Compare **each** client with the fixed fixture values below before comparing
clients. Both workspaces have `dry_run=true`. For `planned_stories` use
`limit=1` with offsets 0 and 1. All four pages have `truncated=false`.

| Fixture | `paused` | Offset 0 · next offset | Offset 1 · next offset |
| --- | --- | --- | --- |
| studio | false | scheduled at 2026-12-27T12:00:00Z · 1 | awaiting_approval at 2026-12-27T13:00:00Z · null |
| gallery | true | empty · null | empty · null |

An empty page is a success with `stories=[]`. Denial or unavailability must
never look empty. Keep fault injection local. Exercise two members, pending
consent, restricted discovery, expiry, rotation, membership loss, sign-out,
concurrent stop and withheld delivery on audit failure. Verify the private
cluster shut down and was removed. Record local results separately.

## Client setup

Start each connection yourself on a trusted device. Check the callback,
resource and requested scopes in Settings before approving. The API origin is
`https://api.storydump.app`. The dashboard origin is `https://storydump.app`.
Claude remains a synthetic compatibility case.

| Client | Public ID | Resource path | Callback |
| --- | --- | --- | --- |
| Installed CLI | `storydump-workspace-cli` | `/owner` | `http://127.0.0.1:<port>/callback` |
| Codex | `storydump-codex` | `/mcp` | `http://127.0.0.1:<port>/callback` |

For the CLI, install the approved build with the CLI dependencies. Verify
`storydump owner --help` offline. The member starts
`storydump owner connect --alias <alias>` in a local terminal with a browser and
supported OS keychain. An ordinary CLI API token cannot fill this role.

Use a new CLI alias after expiry or an uncertain exchange. Never retry a
lost rotation. Check Settings and revoke any unused connection first.

For Codex, check secure OS credential storage. Add the following server once
in `~/.codex/config.toml`. Preserve existing settings. The member runs
`codex mcp login storydump` and opens a new Codex session after consent.

```toml
[mcp_servers.storydump]
url = "https://api.storydump.app/mcp"
scopes = ["stories:planned", "workspace:status"]
enabled_tools = ["workspace_status", "planned_stories"]

[mcp_servers.storydump.oauth]
client_id = "storydump-codex"
callback_url = "http://127.0.0.1/callback"
resource = "https://api.storydump.app/mcp"
```

The example keeps the sd2 allowlist. Only for a newly authorized sd3 setup,
use the Settings snippet with this line in place of the previous allowlist.
Keep the same scopes, client ID and callback. Start a new session after login.

```toml
enabled_tools = ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews"]
```

### Separate readiness approval on an eligible sd3 seat

For the CLI, use a fresh alias such as `studio-ready` and append
`--access planning-and-readiness` to the connect command. For Codex,
keep the current entry and use the distinct block offered by Settings.

```toml
[mcp_servers.storydump_ready]
url = "https://api.storydump.app/mcp"
scopes = ["stories:planned", "workspace:readiness", "workspace:status"]
enabled_tools = ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews", "account_summary", "source_summary", "workspace_readiness"]

[mcp_servers.storydump_ready.oauth]
client_id = "storydump-codex"
callback_url = "http://127.0.0.1/callback"
resource = "https://api.storydump.app/mcp"
```

The owner starts `codex mcp login storydump_ready`, checks the new request
and opens a new session after approval. Verify the new server by name.
Leave the other connection alone. A fresh alias or entry does not revoke
a previous grant. Only withdraw a previous grant by explicit owner choice.

### Separately approve settings or Story history

Use **How to connect** and select **Workspace settings only**, **Story history
only** or **All reads**. The CLI choices are `--access settings`, `--access
history` and `--access all-reads` respectively. Start a fresh CLI alias or a
new Codex entry using the exact scopes and tools shown in Settings. Each
client needs a separate review. Only the owner initiates and approves.
Check that discovery lists one, one or thirteen reads respectively.
`--access insights` grants three reads for local forecasts, content supply
and activity. `--access controls` grants only `workspace_controls`. See the
[examples and outcome limits](../guides/owner-planning.md#check-settings-and-recent-outcomes).

### Approve reviewed changes separately

On an eligible seat the owner chooses each client's permissions independently. Read the [confirmation choices and
recovery steps](../guides/owner-planning.md#review-a-change). Verify CLI
and MCP discovery against the exact permissions. Settings, Story moves and chat decisions give fifteen tools.
Publication adds `preview_publish` and optionally `review_image`.
Only a client separately approved for posted previews also gets
`story_preview`. With every permission enabled, discovery contains 31 tools.
For Team alone plus chat confirmation, check fourteen tools including
`team_status` and `preview_team`. Use only fictional addresses with the
in-process fake mail sender. Check invitation creation, dispatch, acceptance
and removal separately. No test may send a real invitation.
Check that a mix-only grant without publishing controls offers inspection
only and that publication without photo access requires browser confirmation.
With fictional fixtures verify that a revoked or narrowed
grant cannot return a picture. Never request a real picture for this test. Confirmations in the browser remain available
without granting chat confirmation. Verify actual changes and withdrawal
with the fictional fixture only. A deployment or approval alone grants no
permission to test a live write.

### Check the client registration

For each approved MCP client, use the API origin plus `/mcp` and the client's
preassigned ID. Verify the installed version supports a pre-registered public
client, S256, the exact callback and the bound resource at authorization and
exchange. A loopback port must be 1024 through 65535. Keep clients blocked if
they require dynamic registration, a client secret or a different callback,
or omit resource binding. Keep bearers out of connector settings. Verify MCP
authorization and the negotiated protocol before claiming support.
[Codex setup](https://developers.openai.com/codex/mcp/),
[Claude setup](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp),
[MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization).

Confirm login, refresh, tool calls and withdrawal through successful native
checks. An authorization request or a refused local exchange is partial evidence.

## Member verification

After verifying eligibility, run the following independently with each approved
client. Record unsupported versions as blocked. Never relax server checks for a host.

1. Check expected flags, UTC slots, states and page boundaries privately
   against the fixture or the member’s current dashboard. Confirm the client profile and exact
   redirect. The local MCP profile uses Streamable HTTP with `2025-11-25`.
2. As a current member, explicitly select one workspace in Settings. Check the
   client, audience, workspace and fields before consenting. Check
   `workspace:status` for pause and dry-run flags and `stories:planned` for
   state, UTC time and pagination. Under sd3, sd4 and sd5 the latter also includes UTC day
   counts and planned slots awaiting approval. For sd4 or sd5, check any request for
   `workspace:readiness` for aggregate setup and coverage. For sd5 check
   `workspace:settings` for workspace defaults and `stories:history` for recent
   Story states and evidence. Approve only the requested subset. Start unverified. Never substitute an API
   token or share a credential between clients.
3. Discover with `storydump owner list --workspace <alias> --json` or MCP
   `tools/list`. Expect exactly the allowed subset of `workspace_status` and
   `planned_stories` for sd2. For sd3, sd4 and sd5, also expect `planning_calendar` and
   `planned_reviews` when granted `stories:planned`. With `workspace:readiness`
   expect `account_summary`, `source_summary` and `workspace_readiness`. For each
   additional permission expect only its corresponding `workspace_settings`
   or `story_history` tool. Check the
   [partial count and unknown total rules](../guides/owner-planning.md).
   Discovery alone must leave the last read unset.
4. Run each permitted read with the same explicit CLI selection and JSON output
   or MCP `tools/call`. Check the result visible to the client against the
   expected values, including pagination. Refresh Settings and verify the last
   read advanced for that connection. Record both observations.
5. Compare equivalent reads across clients. The CLI JSON, MCP
   `structuredContent` and decoded JSON text must agree on `v=1`, operation
   `kind`, `data` and `error=null`. Workspace references differ per connection.
   Keep raw results private and discard them after comparison.
6. After access expiry, verify another read through each client and refreshed
   history without new consent. Report each client separately. When the
   original session or connection expires, fresh consent is required.

## Stop and recover

- With separate permission, revoke one connection in Settings. Confirm
  its next read is denied and another authorized connection can still read.
- **Stop all my connections** covers that person's pending and active CLI and
  MCP connections across every workspace. Use it only with a dedicated identity
  and explicit permission for the full reach. Otherwise mark the hosted check
  untested. Teammates and publishing settings are unaffected.
- After a lost response, use the [original stop receipt](owner-read-issuer.md#stop-all-my-connections)
  through `stop-status`. Confirm the committed withdrawal and denial on each
  formerly active client. An unavailable or missing receipt leaves the stop
  unconfirmed. Refresh current connections and obtain a new decision before
  another stop. Later consents can survive the original stop.
- An empty page or client uninstall cannot confirm server withdrawal. Use
  synthetic grants for destructive checks unless expressly authorized.

Stop immediately on unexpected data, a missing audit, a wrong audience, an
unapproved tool or unavailable withdrawal. The authorized operator closes
delegated reads and issuance, keeps management available, invalidates affected
connections and confirms denial. Keep access closed while containment is
uncertain. Record the incident privately. Preserve shared schema and require
fresh owner approval and new consent to resume.

## Evidence

Copy this blank record privately for each environment and client. Mark each
check passed, failed, blocked or untested. Local results leave hosted checks
untested. Omit identifiers, payloads, callback URLs, credentials and logs.

| Observation | Result |
| --- | --- |
| Environment, revision, client and version, selection version | |
| Eligibility, supported protocol and scope names | |
| Discovery count and unverified state | |
| Known flags, states, slots, empty result and page boundaries | |
| Client-visible envelope equality and verified-read change | |
| Denial after individual withdrawal and unaffected peer | |
| Personal stop receipt, recovery and denial per client | |
| Later read after credential renewal without another approval | |
| Digest of sanitized evidence | |

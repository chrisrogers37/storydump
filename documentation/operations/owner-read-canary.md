# Workspace read trial

**Hosted enrollment remains closed.** The local rehearsal exercises both
the fixture issuer and the hosted constructors with synthetic clients. The
ordinary release has no issuer or product routes for these clients. Its CLI
has no selected client. No environment variable turns this on.

## Eligibility

Before a hosted trial, the owner must approve a specific environment, revision,
workspace, participants, client versions, scopes, UTC window, cost limit, data
handling, rollback owner and permitted revocations. Prefer a dedicated synthetic
workspace and an isolated member with no unrelated connections.

Require evidence for every item below. A missing prerequisite blocks the trial.

- Separately approve and verify the private deployment selection, client
  registration and deployment. Check the issuer, resource, audience, redirect and protocol for
  each version against its approved profile. Keep unsupported hosts disabled.
- Verify schema parity, the restricted runtime role (#94), sign-out behavior
  (#90), origin binding and secret redaction including access logs (#258).
  Confirm secure credential storage and rehearse rollback. Resolve all High and
  Critical findings.
- Approve [retention and cleanup](owner-read-issuer.md#retention-and-rollout-gates).
  Measure permanent digest and index growth under expected issuance and rotation.
  Confirm alerts and a hard issuance cutoff that keeps withdrawal available.
- Check that enrollment can close at the deadline, reads can be contained
  independently and the operator can still reach connection management.

## Private release selection

The ordinary API starts with `owner_trial.RELEASE` unset. An approved
private API launch must supply its immutable selection **before importing
the app**. Only the operator controlling that deployment can do this.
Use the same reviewed source, startup checks, proxy policy and single
process as the ordinary API. Do not change the worker, write a file on the
server, edit a checkout, or store a participant list in configuration.
Environment variables alone cannot select a trial in the ordinary app.

1. Prepare the selection privately on the operator's machine. Verify both
   IDs are canonical random UUIDv4s. Form the ASCII context
   `sd1:<git-sha>:<environment>:<service>:<opens>` with the 40-character
   lowercase Git revision, Railway environment and API service UUIDv4s
   and a ten-digit UTC Unix second. Append a colon and the lowercase
   SHA-256 hex digest of `<context>:<member>:<workspace>` without a newline.
   Only this opaque record goes to the private launch. It can confirm a
   guessed pair, so protect it as private data. Never print it or include
   it in source, command lines, images, tickets or build logs.
2. Use only the approved API service and revision. Verify the actual
   deployment metadata and client profiles before opening. A missing
   private input must select `management`. That value, malformed records,
   deployment mismatch and incompatible operation catalogs retain
   withdrawal without OAuth or product routes. A well-formed but incorrect
   digest matches no intended pair. Check eligibility in Settings.
3. The first version permits only the installed CLI and Codex. The
   database clock closes issuance and refresh at 20 minutes and all reads
   by 30 minutes. The digest is checked against the authenticated member
   and selected workspace. Consent, current membership, client audience,
   scope and final delivery checks still apply.
4. Build the private CLI from a clean export of the approved source with
   only `_RELEASE` in `storydump_cli/owner_client.py` set to
   `HostedOwnerProfile()`. Compare unpacked wheels against the ordinary
   build using identical dependencies. Only this file and its row in
   `RECORD` may differ. Keep both hashes and restrict distribution.
5. For early closure, switch to management only and drain every old
   instance. Changing the input cannot stop a running process. Confirm
   denial and withdrawal before reverting to ordinary startup. Remove the
   private launch and input and retire the client build. Never roll back
   to an active selection. Record the cutoff privately. Even after early
   closure, start the next window strictly after all prior read deadlines.
   A single process cannot enforce non-overlap across deployments.

## Local rehearsal

Use a clean checkout with the project's test and CLI dependencies, PostgreSQL
server tools on PATH and no service configuration, credentials or providers.
Run from the repository root. Keep the worker off.

```sh
python -m tests.owner_reads.demo proof
REQUIRE_TEST_DATABASE=1 python -m pytest --noconftest -o addopts= \
  tests/owner_reads/postgres.py tests/owner_reads/test_owner_oauth_http.py \
  tests/owner_reads/test_owner_release.py tests/owner_reads/test_owner_reads.py \
  tests/test_agent_docs.py
```

The demo compares fixture adapters. The PostgreSQL suite creates its own
socket-only cluster. Its composed-app test runs the CLI parser and MCP requests
through the injected FastAPI app with separate credentials. Browser consent
and keychain storage are simulated. Require no skips. Check the installed CLI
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

## Candidate client profiles

These are compatibility targets. The first private release excludes
Claude. Its hosted profile remains available to synthetic tests. Native
acceptance and hosted registration require separate evidence. A different origin,
callback, client ID or protocol requires fresh approval. Discovery uses the
API origin `https://api.storydump.app`. Settings uses `https://storydump.app`.

| Client | Public ID | Resource path | Callback |
| --- | --- | --- | --- |
| Installed CLI | `storydump-workspace-cli` | `/owner` | `http://127.0.0.1:<port>/callback` |
| Claude | `storydump-claude` | `/mcp` | `https://claude.ai/api/mcp/auth_callback` |
| Codex | `storydump-codex` | `/mcp` | `http://127.0.0.1:<port>/callback` |

For the CLI, install the approved build with the CLI dependencies. Verify
`storydump owner --help` offline. The member starts
`storydump owner connect --alias <alias>` in a local terminal with a browser and
supported OS keychain. An ordinary CLI API token cannot fill this role.

For Codex, verify the installed version supports a [pre-registered public
client](https://developers.openai.com/codex/mcp/), the exact resource and
the per-server loopback callback. Check the client's request includes the
bound resource at both authorization and exchange. An authorization request
or an intentionally refused local exchange alone does not prove a successful
login, refresh, tool call or withdrawal.

For [Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)
and [Codex](https://developers.openai.com/codex/mcp/), use each approved host's
remote MCP setup with the API origin plus `/mcp` and its own preassigned ID.
Confirm it supports a public client, S256, resource indicators and the exact
callback. A loopback port must be 1024 through 65535. A client requiring
dynamic registration, a client secret, a different callback or missing
resource binding stays blocked. Do not paste a bearer into connector settings.
Verify [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
and the negotiated protocol with each actual version before claiming support.

## Owner trial

Only after eligibility is met, run the following with each approved client
independently. Treat the installed CLI, Claude and Codex as separate clients.
Record unsupported versions as blocked. Never relax server checks for a host.

1. Check expected flags, UTC slots, states and page boundaries privately
   against the fixture or the member’s current dashboard. Confirm the client profile and exact
   redirect. The local MCP profile uses Streamable HTTP with `2025-11-25`.
2. As a current member, explicitly select one workspace in Settings. Check the
   client, audience, workspace and fields before consenting. Allow only
   `workspace:status` for pause and dry-run flags and `stories:planned` for
   state, UTC time and pagination. Start unverified. Never substitute an API
   token or share a credential between clients.
3. Discover with `storydump owner list --workspace <alias> --json` or MCP
   `tools/list`. Expect exactly the allowed subset of `workspace_status` and
   `planned_stories`. Discovery alone must leave the last read unset.
4. Run each permitted read with the same explicit CLI selection and JSON output
   or MCP `tools/call`. Check the result visible to the client against the
   expected values, including pagination. Refresh Settings and verify the last
   read advanced for that connection. Record both observations.
5. Compare equivalent reads across clients. The CLI JSON, MCP
   `structuredContent` and decoded JSON text must agree on `v=1`, operation
   `kind`, `data` and `error=null`. Workspace references differ per connection.
   Keep raw results private and discard them after comparison.

## Stop and recover

- Within the approved window, revoke one trial connection in Settings. Confirm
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
- Close enrollment by the deadline. Withdraw remaining trial access as agreed
  and confirm denial. An empty page or client uninstall proves nothing about
  server access.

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
| Environment, revision, client and version, UTC window | |
| Eligibility, supported protocol and scope names | |
| Discovery count and unverified state | |
| Known flags, states, slots, empty result and page boundaries | |
| Client-visible envelope equality and verified-read change | |
| Denial after individual withdrawal and unaffected peer | |
| Personal stop receipt, recovery and denial per client | |
| Enrollment closed, final withdrawal and containment | |
| Digest of sanitized evidence | |

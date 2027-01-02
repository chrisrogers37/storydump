# Workspace connection authorization

The CLI and MCP share one authorization service and one catalog per approved connection. The installed CLI uses a fixed public client. Production mounts authenticated management and rejects injected test profiles. A [sealed API selection](owner-read-canary.md#private-release-selection) enables authorization and read routes for the selected pair. There is no dynamic client registration or outbound callback request.

## Session withdrawal

`POST /auth/signout?everywhere=true` revokes live sessions and personal API tokens, retires pending account links and advances that member's connection epoch in one transaction. Failure rolls the transaction back. A dead session reports zero. The separate `revoked` and `revoked_tokens` counts exclude teammates and workspace service identities. The session sweep also retires expired records, but only counts sessions live at the withdrawal decision. Signing out of one browser retires only that session and its connections. Personal mint rechecks the session under lock. Operator mint also requires a sign-in less than ten minutes old. Session refresh does not reset that clock.

Deploy the API guard first. Verify all serving revisions before relying on the stronger guarantee. The sign-out button takes its counts from the same-origin POST response. An in-memory receipt can be displayed once for up to 30 seconds. Reloading the login page shows no result. During a mixed rollout the previous API confirms the session count alone. A missing token count is unknown. A malformed response or lost reply cannot confirm the operation. If the response is lost, sign in again and check sessions and personal tokens. Revoke residual access only with permission. A rollback cannot restore a retired credential. Obtain fresh consent or mint a replacement when appropriate.

## Release selection

`owner_access.Enrollment` binds one private pair to one API service and environment. The database clock and the immutable connection creation time enforce the generation. No end date applies to eligibility. The original session, connection and individual credentials retain their deadlines. Membership, consent, the client and the catalog are rechecked independently. See [disable or replace](owner-read-canary.md#disable-or-replace) before any rollback.

The original sd2 catalog exposes workspace status and planned Stories. The sd3 catalog adds UTC day counts and pending review times under the same planned Story scope. New sd3 approvals use a distinct immutable registration key in the existing client ID column. The public OAuth IDs, resource paths, callbacks and scopes stay the same. Pending review, code exchange, refresh, access and final delivery must match the selected contract even when generation dates overlap. Cross-version connections remain visible for withdrawal.

On an eligible sd3 seat, the server chooses an immutable registration at review. Planning alone selects sd3. Adding `workspace:readiness` selects sd4. Requesting `workspace:settings`, `stories:history`, `workspace:insights` or `workspace:controls` selects sd5, with optional planning and readiness. Both extensions require the owner at approval. An sd5 connection remains owner-only even after narrowing. The original sd2 wire format stays unchanged.

When sd5 or sd6 is available the profile lists the exact available contracts. Settings checks the requested scopes, client and registration before approval. Each extension has its own pin covering every included tool and an implementation check. If only sd4 fails, an owner can still request sd5 with an inspection scope. If only sd5 fails, sd4 remains available. An unreachable contract remains manageable for withdrawal.

An exchange or renewal must resolve to exactly one matching stored registration for the public client and resource. Scopes may narrow. A narrowed sd4 registration stays sd4 even when no readiness scope remains. A missing scope at refresh keeps the current grant. Readiness requires an owner at review, decision, exchange, resolution and final delivery for as long as the connection carries that permission. Readiness and history use restricted read-only repeatable-read transactions. History requires active row security on both intents and audit events. It queries the latest recorded state movement only for API posts in the selected page. A separate locked check withholds delivery after authority changes. Discovery allows 128 KiB. Each structured result stays within 4 KiB. An explicit `story_preview` request needs both `stories:history` and `stories:media`. It has an eight-second preparation budget. Within sd5 only this operation can add a JPEG attachment (up to 2 MiB before base64 encoding). The owner, source, receipt and deletion checks run again under the final delivery locks. Neither the provider address nor the original metadata travels with the image. Each other owner-only read has a five-second budget including pool acquisition. A timeout, inconsistent mix or a set exceeding the limits of 200 listed accounts or 500 connected sources returns `api_unreachable` and leaves the connection’s last verified read unchanged.

The session-only `GET /api/v1/me/owner-connections/profile` returns the pinned issuer and eligible public clients for the selected `workspace_id`. Omitting the workspace or closing enrollment returns no enrollment choices. Personal stop and receipt lookup remain available with just the session, including on Welcome after losing the last workspace. A browser that blocks session storage can still submit a confirmed stop and check its receipt. The current document retains the lookup by issuer and person across dashboard replacement and client-side navigation to account recovery. Keep that tab open until confirmation. A reload or full document navigation can lose the lookup when storage is blocked. Blocked connections retain their historical verification and a revoke control. The issuer independently checks seat, session, membership and scope. A successful read depends on a final check and audit in the delivery transaction.

Before enabling clients, verify the deployed API Start Command matches the [required dashboard command](../guides/cloud-deployment.md#required-dashboard-start-commands), including `--no-proxy-headers`. Only Storydump should interpret the trusted edge headers. Verify the edge replaces incoming forwarding headers and that unauthorized peers cannot change the observed scheme.

The service starts a monotonic timer before sampling the database clock and checks the remaining budget again after commit. A late acknowledgment withholds the response even though an audit, approval or rotation may have committed. The same deadline bounds each server-facing ASGI send for reads, review, approval and token responses. Backpressure can interrupt a reply after headers have left the server. A timed-out send cannot verify a read. Data already handed to the server cannot be recalled. The audit records the server decision before delivery. Only after a successful product response reaches the ASGI server does a second transaction mark the connection verified, using the original audit time. A withheld response never creates that timestamp. A missed verification update may leave the previous timestamp or no timestamp. The server cannot confirm that the client received a response. After an uncertain exchange, inspect Settings, revoke any unused connection and start fresh. Never retry a consumed code or refresh token. The CLI reports an unavailable issuer or an unconfirmed exchange with exit 4. When rotation commits but its acknowledgment arrives after the deadline and before response headers, the issuer withholds all credentials and returns HTTP 500 with `server_error`. The CLI treats that reply and contradictory error payloads as unconfirmed. A recognized authorization refusal returns exit 3. A refresh retires its local copy before sending, even if no reply arrives.

## Reviewed management

An sd6 registration requires the five base read scopes for nine tools,
`changes:review` and at least one of `settings:change`, `stories:reschedule`,
`stories:plan`, `stories:moderate`, `library:change`, `sources:change`,
`mix:change`, `workspace:rename`, `destinations:create`, `team:manage` or `stories:publish`. Insights and private
controls remain optional. `publishing:control` permits changes affecting
automatic posting. Without it, posting weights can only be inspected.
On a versioned mix, changing the enabled set resets enabled sources to
equal weights. Turning on Instagram past posts also requires the existing
past-posts capability. The source transition and mix commit together.
The `requested` status records a sync or cancellation request. Verify its
outcome separately. The `verified` status requires independent readback.
`changes:confirm` allows that client to relay an explicit decision.
The owner chooses permissions at consent. A renewal can only narrow them.
Losing a required permission hides management tools. Every rotation
invalidates pending requests. No earlier registration can gain these scopes.

`owner_changes` stores immutable previews and terminal decisions. Row
security binds the tenant, user and connection. The active session,
membership, scope, generation and reviewed state are rechecked under lock.
The command, audit event, readback and decision share one transaction.
A failed verification rolls back the command. After a lost answer check the
original receipt. A signed-in owner can inspect recent decisions or find
an exact request under its connection even after withdrawal, until removal
of the connection also removes its requests. Discovery and mutations do
not count as verified reads.

## Handle-only destinations

`destinations:create` permits reviewed creation by handle. Starting a
schedule also needs `publishing:control`. Check that an existing account
cannot be overwritten. A successful decision verifies the new row and
its cursor without authorizing or verifying any provider account.

## Member access

`team:manage` adds exact email lookup and reviewed member actions. Team
addresses are retained in the review and may remain in the client. The
command creates the invitation atomically with its receipt. Only the
winning decision can attempt its email, after commit, using the existing
sender and budget. No link, provider reply or token goes to the client.
`team_status` reports first dispatch separately from acceptance. Missing
or ambiguous dispatch evidence stays unknown. Never replay a send.
Check protected memberships and invitation actions in signed-in Settings.

## Confirmed publication

The maximum catalog includes 31 tools. An owner can separately authorize
`stories:publish` and `stories:review-media`. The latter allows a bounded
photo review with a private per-request code. Only a connection with both
and `changes:confirm` can relay a publication decision. Otherwise the
signed-in owner decides in Settings. Never log the code or any picture.
The preview and review operations fetch from Drive outside database
transactions. Source authority, client access and request freshness are
checked around each request and at delivery.

`post_intents.owner_publication` binds the exact bytes, destination,
policy and upload checkpoints to the approved Story. Initial admission
and later retry jobs carry the publication protocol version. Workers
using the older claim signatures leave those jobs unclaimed. When
rolling back, retain both migrations and restore a compatible worker
before expecting those jobs to progress. Withdrawal cannot cancel them.
A changed upload or destination needs review. An unresolved provider
response still takes precedence over another attempt. Terminal Stories
discard the binding.

## Local contract

Exercise this from a clean checkout with the test dependencies, PostgreSQL 17 server tools on PATH and no live environment or credentials. The explicit database proof creates and removes its own socket-only cluster. The HTTP client calls the app in process without startup hooks. It does not open a browser or contact a provider.

```sh
REQUIRE_TEST_DATABASE=1 python -m pytest --noconftest --no-cov \
  tests/owner_reads/postgres.py tests/owner_reads/test_owner_oauth_http.py \
  tests/owner_reads/test_owner_reads.py
```

An eligible current workspace member can review access for **one selected workspace**. CLI and MCP have separate client IDs, audiences, callbacks and credentials. The member may authorize either or both independently. The hosted MCP challenge suggests only the two original planning and status scopes. A client may request less, and the member reviews the requested scope before allowing access. A connection gets an opaque workspace reference. The resource accepts only its own access credential. Never substitute a session, API token or operator credential.

| Actor | Request | Result |
|---|---|---|
| Client | Discover `/.well-known/oauth-protected-resource/owner` or `/mcp` under that prefix and `/.well-known/oauth-authorization-server` | Pinned issuer, exact resource and allowed scopes. Unknown clients cannot register. |
| Client | `GET /oauth/authorize` with response type code, client ID, redirect URI, state, resource, scopes and S256 challenge | Review parameters in a fragment at the pinned Settings origin. Navigation grants nothing. |
| Member | Session-only `POST /api/v1/me/owner-connections/review` with workspace ID and request | A pending selection, client, callback, workspace reference, expiry, resource, audience and scopes. |
| Member | `POST …/decision` with workspace ID, connection reference, original state and allow or deny | A callback URI returned as JSON to the original session. Verify issuer and state before accepting the result. Denial retires the selection. |
| Client | Form `POST /oauth/token` with the authorization code, verifier, client ID, resource and exact redirect URI | A short access credential and rotating refresh credential, granted scopes, lifetime and workspace reference. CLI and Codex have separate loopback registrations. The original port must match. Only synthetic profiles support the Claude HTTPS callback. |
| Client | `POST /owner` or `POST /mcp` with the bearer | `workspace:status` reads paused and dry-run flags. `stories:planned` reads bounded times and states. `workspace:readiness` adds aggregate setup counts and suggested next steps. Owners can also approve `workspace:settings` for workspace defaults or `stories:history` for bounded recent outcomes. |
| Client | Form `POST /oauth/token` with refresh token, client ID, resource and optional narrower scope | Rotation invalidates old access immediately. Reusing a consumed credential with matching proof retires the connection. After a lost exchange or rotation response, obtain fresh consent. |
| Member | Session-only `GET /api/v1/me/owner-connections?workspace_id=…` and optional cursor | Up to 20 personal connections in that workspace. Only a successful product read marks one verified. No results or secrets appear in history. |
| Member | `POST …/revoke` with workspace ID and connection reference | Revoke one connection. Inaccessible and missing targets both return 404. |

The management calls require an authenticated web session. The Settings relay checks the signed-in actor and forwards only the session for authentication. Verify request provenance in the [workspace access runbook](owner-read-canary.md#eligibility). Remove the review fragment before rendering, bind the displayed workspace and details to the decision and require a deliberate action. Never send query strings, fragments, form values, callback URIs or credentials to logging or analytics.

### Stop all my connections

Use `POST /api/v1/me/owner-connections/stop` once with an `operation_id` formed from UTC Unix milliseconds, a dot and a canonical random UUIDv4. A new ID must be within five minutes of database time. The stop retires this person's pending and active connections in every workspace. It leaves teammates, browser sessions, publishing settings and subsequent consents alone.

After a lost response, send the same ID to `POST …/stop-status`. The matching personal receipt returns the original retirement time. Submitting the same stop twice advances once. Missing, foreign and expired receipts all return 404. Treat a missing receipt as unknown. Reconcile current connections and ask for a new decision before another stop. A receipt describes one withdrawal and says nothing about later approvals.

## Installation and rollback

- The issuer migration adds `owner_read_exchanges`, `owner_read_refreshes` and `owner_read_retirements` to the existing connection storage. Unexpected pre-issuer connections stop installation. Investigate their provenance before proceeding. Never fabricate dates, drop selections or edit an installed migration to make the checks pass.
- The API requires the restricted `svc_ingress` login with row security active. Check that role and the existing sign-out path before rollout. Keep issuance closed across mixed releases. A failed migration leaves the previous schema and ledger in place.
- To roll back app behavior after a successful migration, keep the migration files, epoch enforcement and sign-out transaction in the deployed tree. Keep the issuer unavailable. Correct schema issues with a forward migration. Removing recorded files can block the deployment runner.
- The issuer uses ten minutes to review, up to five minutes to redeem a code, up to fifteen minutes per access credential and up to 30 days per family. The original session's sliding and absolute clocks also apply. Reads and refreshes never slide that session. Access expiry alone permits refresh. Keep the maximum session age consistent across processes and reconcile any changes before enabling clients.

## Retention and rollout gates

Session, user, workspace or membership deletion can cascade earlier. Otherwise cleanup starts 720 hours after the earliest applicable expiry, revocation or retirement of the connection's own epoch. Used refresh digests and minimal call records follow the connection. An epoch receipt is eligible only after 720 hours and removal of all its connections. Current epochs and permanent access digest reservations survive pruning. User erasure removes personal epochs.

The [hourly session sweep](retention-policy.md) can remove dependent connections when a session has been revoked or expired for more than 720 hours. There is no separate scheduled connection pruning. Neither runtime login may invoke the maintenance function. In an isolated test database, use a new transaction for each batch, set local statement timeout to 10 seconds and lock timeout to 1 second, then assume `svc_maintenance` with `SET LOCAL ROLE` and call `public.fn_owner_read_prune()`. Commit only a successful batch of at most 100 combined connections and events. Roll back on error. The cap counts parents, not cascading rows.

The service owner monitors storage and cost alerts in the database provider dashboard and investigates unexpected growth in rotations or connections. Two clients rotating every 15 minutes for 30 days would add 5,760 permanent reservations, plus initial issuance. Measure the heap and indexes on a disposable database before activation. Actual growth depends on usage. Under storage pressure [disable access](owner-read-canary.md#disable-or-replace), verify drain and management and have the owner review bounded maintenance. Never prune permanent reservations. Never substitute an older read grant for a reviewed management decision.

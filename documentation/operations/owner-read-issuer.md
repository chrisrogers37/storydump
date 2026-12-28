# Workspace read authorization

The CLI and MCP share one authorization service and two product reads. **There is no live enrollment.** The default app mounts none of these endpoints. The application rejects injected test profiles in production. Both production composition and installed CLI require a separately reviewed release selection. Both ship empty. There is no runtime switch, registration endpoint or outbound callback request.

## Session withdrawal

`POST /auth/signout?everywhere=true` revokes live sessions and personal API tokens, retires pending account links and advances that member's connection epoch in one transaction. Failure rolls the transaction back. A dead session reports zero. The separate `revoked` and `revoked_tokens` counts exclude teammates and workspace service identities. The session sweep also retires expired records, but only counts sessions live at the withdrawal decision. Signing out of one browser retires only that session and its connections. Personal mint rechecks the session under lock. Operator mint also requires a sign-in less than ten minutes old. Session refresh does not reset that clock.

Deploy the API guard first. Verify all serving revisions before relying on the stronger guarantee. The sign-out button takes its counts from the same-origin POST response. An in-memory receipt can be displayed once for up to 30 seconds. Reloading the login page shows no result. During a mixed rollout the previous API confirms the session count alone. A missing token count is unknown. A malformed response or lost reply cannot confirm the operation. If the response is lost, sign in again and check sessions and personal tokens. Revoke residual access only with permission. A rollback cannot restore a retired credential. Obtain fresh consent or mint a replacement when appropriate.

## Release selection

`owner_trial.Trial` takes a private set of exact member, workspace and public client triples and three timezone-aware instants. Never commit participant data. The same person can select multiple workspaces separately. There is no implied access to other memberships. An empty set mounts management only. The database clock controls opening and the exclusive issuance and read deadlines. Closing issuance blocks approval, exchange and refresh. Existing access can last until its own expiry or the read deadline, whichever comes first. A new window excludes grants created before it. Never reopen a retired window. Drain prior instances before claiming a shutdown.

A trial needs a separate implementation and owner approval. The public `RELEASE` constant cannot carry the participant list. The next release should load a versioned, read-only manifest from a private server mount at startup, bind it to the approved revision and time window, and reject missing, mismatched, expired or invalid input before issuance. Keep participant data out of source, build output, CLI packages, logs and the browser. The CLI only needs a reviewed issuer and public client profile. Rehearse closure and rollback with synthetic seats, including a management-only release, before enabling any real seat.

The session-only `GET /api/v1/me/owner-connections/profile` returns the pinned issuer and eligible public clients for the selected `workspace_id`. Omitting the workspace or closing enrollment returns no enrollment choices. Personal stop and receipt lookup remain available with just the session, including on Welcome after losing the last workspace. A browser that blocks session storage can still submit a confirmed stop and check its receipt. The current document retains the lookup by issuer and person across dashboard replacement and client-side navigation to account recovery. Keep that tab open until confirmation. A reload or full document navigation can lose the lookup when storage is blocked. Blocked connections retain their historical verification and a revoke control. When issuance closes the remaining read time is capped by the current bearer. An absent deployment returns 404. The issuer independently checks seat, session, membership and scope. A successful read depends on a final check and audit in the delivery transaction.

Before approving a trial, verify the deployed API Start Command matches the [required dashboard command](../guides/cloud-deployment.md#required-dashboard-start-commands), including `--no-proxy-headers`. Only Storydump should interpret the trusted edge headers. Verify the edge replaces incoming forwarding headers and that unauthorized peers cannot change the observed scheme.

The service starts a monotonic timer before sampling the database clock and checks the remaining budget again after commit. A late acknowledgment withholds the response even though an audit, approval or rotation may have committed. The same deadline bounds each server-facing ASGI send for reads, review, approval and token responses. Backpressure can interrupt a reply after headers have left the server. A timed-out send cannot verify a read. Data already handed to the server cannot be recalled. The audit records the server decision before delivery. Only after a successful product response reaches the ASGI server does a second transaction mark the connection verified, using the original audit time. A withheld response never creates that timestamp. A missed verification update may leave the previous timestamp or no timestamp. The server cannot confirm that the client received a response. After an uncertain exchange, inspect Settings, revoke any unused connection and start fresh. Never retry a consumed code or refresh token. The CLI reports an unavailable issuer or an unconfirmed exchange with exit 4. When rotation commits but its acknowledgment arrives after the deadline and before response headers, the issuer withholds all credentials and returns HTTP 500 with `server_error`. The CLI treats that reply and contradictory error payloads as unconfirmed. A recognized authorization refusal returns exit 3. A refresh retires its local copy before sending, even if no reply arrives.

## Local contract

Exercise this from a clean checkout with the test dependencies, PostgreSQL 17 server tools on PATH and no live environment or credentials. The explicit database proof creates and removes its own socket-only cluster. The HTTP client calls the app in process without startup hooks. It does not open a browser or contact a provider.

```sh
REQUIRE_TEST_DATABASE=1 python -m pytest --noconftest --no-cov \
  tests/owner_reads/postgres.py tests/owner_reads/test_owner_oauth_http.py \
  tests/owner_reads/test_owner_reads.py
```

Any current workspace member can review access for **one selected workspace**. CLI and MCP have separate client IDs, audiences, callbacks and credentials. The member may authorize either or both independently. The hosted MCP challenge suggests both read scopes shared by its registrations. A client may request less, and the member reviews the requested scope before allowing access. A connection gets an opaque workspace reference. The resource accepts only its own access credential. Never substitute a session, API token or operator credential.

| Actor | Request | Result |
|---|---|---|
| Client | Discover `/.well-known/oauth-protected-resource/owner` or `/mcp` under that prefix and `/.well-known/oauth-authorization-server` | Pinned issuer, exact resource and allowed scopes. Unknown clients cannot register. |
| Client | `GET /oauth/authorize` with response type code, client ID, redirect URI, state, resource, scopes and S256 challenge | Review parameters in a fragment at the pinned Settings origin. Navigation grants nothing. |
| Member | Session-only `POST /api/v1/me/owner-connections/review` with workspace ID and request | A pending selection, client, callback, workspace reference, expiry, resource, audience and scopes. |
| Member | `POST …/decision` with workspace ID, connection reference, original state and allow or deny | A callback URI returned as JSON to the original session. Verify issuer and state before accepting the result. Denial retires the selection. |
| Client | Form `POST /oauth/token` with the authorization code, verifier, client ID, resource and exact redirect URI | A short access credential and rotating refresh credential, granted scopes, lifetime and workspace reference. CLI and Codex have separate loopback registrations. The original port must match. Claude uses a fixed HTTPS callback. |
| Client | `POST /owner` or `POST /mcp` with the bearer | `workspace:status` reads paused and dry-run flags. `stories:planned` reads bounded times and states. Both use the same member gate and readers. |
| Client | Form `POST /oauth/token` with refresh token, client ID, resource and optional narrower scope | Rotation invalidates old access immediately. Reusing a consumed credential with matching proof retires the connection. After a lost exchange or rotation response, obtain fresh consent. |
| Member | Session-only `GET /api/v1/me/owner-connections?workspace_id=…` and optional cursor | Up to 20 personal connections in that workspace. Only a successful product read marks one verified. No results or secrets appear in history. |
| Member | `POST …/revoke` with workspace ID and connection reference | Revoke one connection. Inaccessible and missing targets both return 404. |

The management calls require an authenticated web session. The Settings relay checks the signed-in actor and forwards only the session for authentication. Verify request provenance in the [workspace read trial](owner-read-canary.md#eligibility). Remove the review fragment before rendering, bind the displayed workspace and details to the decision and require a deliberate action. Never send query strings, fragments, form values, callback URIs or credentials to logging or analytics. The ordinary release offers no enrollment.

### Stop all my connections

Use `POST /api/v1/me/owner-connections/stop` once with an `operation_id` formed from UTC Unix milliseconds, a dot and a canonical random UUIDv4. A new ID must be within five minutes of database time. The stop retires this person's pending and active connections in every workspace. It leaves teammates, browser sessions, publishing settings and subsequent consents alone.

After a lost response, send the same ID to `POST …/stop-status`. The matching personal receipt returns the original retirement time. Submitting the same stop twice advances once. Missing, foreign and expired receipts all return 404. Treat a missing receipt as unknown. Reconcile current connections and ask for a new decision before another stop. A receipt describes one withdrawal and says nothing about later approvals.

## Installation and rollback

- The issuer migration adds `owner_read_exchanges`, `owner_read_refreshes` and `owner_read_retirements` to the existing connection storage. Unexpected pre-issuer connections stop installation. Investigate their provenance before proceeding. Never fabricate dates, drop selections or edit an installed migration to make the checks pass.
- The API requires the restricted `svc_ingress` login with row security active. Check that role and the existing sign-out path before rollout. Keep issuance closed across mixed releases. A failed migration leaves the previous schema and ledger in place.
- To roll back app behavior after a successful migration, keep the migration files, epoch enforcement and sign-out transaction in the deployed tree. Keep the issuer unavailable. Correct schema issues with a forward migration. Removing recorded files can block the deployment runner.
- The local profile uses ten minutes to review, up to five minutes to redeem a code, up to fifteen minutes per access credential and up to 30 days per family. The original session's sliding and absolute clocks also apply. Reads and refreshes never slide that session. Access expiry alone permits refresh. Keep the maximum session age consistent across processes and reconcile any changes before enabling clients.

## Retention and rollout gates

Session, user, workspace or membership deletion can cascade earlier. Otherwise cleanup starts 720 hours after the earliest applicable expiry, revocation or retirement of the connection's own epoch. Used refresh digests and minimal call records follow the connection. An epoch receipt is eligible only after 720 hours and removal of all its connections. Current epochs and permanent access digest reservations survive pruning. User erasure removes personal epochs.

There is no scheduled pruning. Neither runtime login may invoke the maintenance function. In an isolated test database, use a new transaction for each batch, set local statement timeout to 10 seconds and lock timeout to 1 second, then assume `svc_maintenance` with `SET LOCAL ROLE` and call `public.fn_owner_read_prune()`. Commit only a successful batch of at most 100 combined connections and events. Roll back on error. The cap counts parents, not cascading rows.

Before a live canary, agree on client registrations, callbacks, lifetimes, retention and an owner-operated cleanup procedure. Measure the permanent reservation table and indexes at projected issue and rotation volumes. Set alerts and a hard issuance cutoff that preserves withdrawal. Complete Settings, secure CLI storage and hosted client compatibility tests, including access-log controls and recovery. Require separate activation approval. No write, provider, publishing or scheduling capability is part of this contract.

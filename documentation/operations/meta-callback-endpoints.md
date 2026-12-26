# Meta callback endpoints — deauthorize and data deletion

**This file covers the endpoints themselves**: what they do, what they deliberately
do not, and the bounds they run under. Submitting the app for review is a separate
process.

Both endpoints know about the [Instagram past posts](instagram-past-posts-review.md). The
past-posts source runs wherever `PAST_POSTS_HMAC_KEYS` is configured, so what changes
is limited to what the key ring and the verified identity mappings switch on; each
section below says which.

## The two endpoints

Both live under `/webhooks/meta` and both verify Meta's `signed_request` before
doing anything. **They are different verbs and are deliberately not shared code
paths** — Meta treats deauthorize and deletion as different events, and
conflating them would destroy tenant data on a mere disconnect.

| | Deauthorize | Data deletion |
|---|---|---|
| URL | `POST /webhooks/meta/deauthorize` | `POST /webhooks/meta/data-deletion` |
| Fires when | a person removes the app | a person asks Meta to delete their data |
| Effect | the matching accounts' current in-scope credentials are marked `revoked`, and a past-posts source's current generation is fenced | a **receipt** is recorded |
| Stops local access | for a matched current grant | after owner review of a matched current grant |
| Deletes data | **no** | the worker removes scoped imports and the schema owner minimizes retained records |
| Response | `{"status": "ok"}` | `{"url": ..., "confirmation_code": ...}` |

A third, read-only door backs the returned URL:
`GET /webhooks/meta/data-deletion/status?code=<code>`. It needs no session and never
caches (`Cache-Control: no-store`). It answers `in_progress` or `completed` for a
durable receipt's code, `400` for a code of no known shape and `404` for a
well-formed one nothing issued. A 16-hex code, which a deployment without the key ring
hands out, is answered `received` without touching the database. This response
directs the reader to email support through the privacy page because no
automated cleanup is scheduled for that receipt.

The callback only records a request. [Owner review](meta-deletion-review.md) can remove a matching local grant. Withdrawal at Instagram remains separate.

## Callback checklist

Use this with the [capability checklist](instagram-past-posts-review.md#capability-checklist).
Rehearse with labeled fakes first. Each real action needs separate explicit
owner approval and a controlled, consenting account.

- [ ] **Local removal.** Distinguish disabling a destination's local grant from
  withdrawing permission at Meta. [Check other workspaces](#removing-a-destination-or-offboarding-a-workspace)
  before any remote withdrawal. It can cut off all uses of the same app and
  account. Keep the decision and outcome with the account owner.
- [ ] **Identity.** For each registered callback compare the signed `user_id`
  with the app-scoped `/me.id` read using the same login token. Record privately
  only the signing app type and match result. A 200 can also mean no mapping.
  Stop on an unknown signer, a mismatch or ambiguous timing.
- [ ] **Deauthorization.** Verify the mapped, in-scope credential is revoked
  and history fenced. The workspace and its content remain. Check that a
  delayed callback spares a newer grant.
- [ ] **Deletion.** Use a case with imported content in scope. Observe the
  confirmation code and status URL privately without saving either. Follow the
  durable receipt through worker cleanup. Check it stays `in_progress`
  until [owner review](meta-deletion-review.md) resolves the final scope.
  An exact replay should return a fresh code for the same receipt with no new
  cleanup. An empty scope can complete immediately and proves no removal.
- [ ] **Independent check.** Verify transit copies and derivatives are gone,
  imported records and queued cards are redacted or removed and a newer
  generation and its grant survive. When the current grant itself matches,
  verify its local removal and check the withdrawal obligation separately.
  Compare what remains with the
  [retention allowlist](#what-a-completed-deletion-leaves). Storydump cannot
  recall copies already delivered to browsers or Telegram.
- [ ] **Unresolved cases.** Without a usable API key ring, `received` gives no
  durable progress. Both pending work and a held request show `in_progress`.
  Require a reviewed, tested way to resolve held scopes and privacy approval
  for retention before external reuse. A support ticket alone cannot
  complete deletion. [Record it as a request](meta-deletion-review.md#record-a-request-that-came-by-email)
  first. Rehearse verified inclusion and exclusion, unrecognized apps,
  overlapping receipts, rollback and replay in the owner procedure. Any
  unsupported case needs separate authority, tests and rollback planning.

## Why deletion is deferred-with-receipt

**The shape is Meta's own.** The callback's response contract is a `url` plus a
`confirmation_code` precisely so completion can be asynchronous. Returning a
receipt is what the integration specifies, not a way around it.

Three reasons it must not delete inline, in increasing order of weight:

1. **The subject is not an account.** Meta sends an app-scoped person id.
   `user_identities.provider` is CHECK-constrained to `('telegram','google')`, so no
   table of people holds a Meta person, and `ig_accounts.provider_account_ref` names an
   **account** rather than a person (sometimes a provisional `manual:<handle>` that no
   Meta id will ever equal). The only proof of which account an app-scoped id belongs
   to is the OAuth exchange itself, which reads `/me` with the new token and says both.
   `meta_identity_mappings` (`meta_identity_mappings`) records that proof, bound to the credential and the
   authorization it was verified for. Every new Instagram connection records it. Older
   credentials can acquire a mapping through a verified reconciliation read.
2. **The blast radius is not the requester's to spend.** An Instagram account
   lives inside a workspace that may hold other members' content. Somebody
   disconnecting an integration has no authority to erase it.
3. **The product already has the right door, and it is deliberately not
   automatic.** `offboard_workspace` is owner-only, demands an explicit
   `confirm`, and runs a 30-day grace window before anything is irreversible.
   An unauthenticated external caller must not reach a **stronger** deletion
   than the owner's own confirmed one.

So the receipt is the deliverable. What the worker completes behind it is scoped to
what the past-posts source imported from the authorized account (below); removing a workspace
stays the owner's confirmed act through the existing door.

## What a data-deletion request does

1. **Verify.** The `signed_request` must verify against one of the two app secrets
   ([below](#the-app-secret-is-not-one-setting)). The setting that verified it names
   the app identity.
2. **No key ring** (`PAST_POSTS_HMAC_KEYS` unset or malformed): the plain receipt, kept
   on purpose. The code is 16 hex characters derived from the app
   secret and the subject, returned without storage, and the status page says only that
   the request was received. Nothing else happens.
3. **With the key ring**, the subject must be 1–64 digits (else `400`), and
   `fn_meta_deletion_receive` (Meta deletion receipt functions), a tenant-free SECURITY DEFINER door, takes over:
   - **Fingerprint.** The receipt stores one digest of the signed payload
     segment under the current version. A retry compares candidates under all
     available versions. A match issues a fresh status link without new cleanup.
   - **Scope.** A new request finds every workspace holding a verified mapping for the
     (app identity, subject), and in each, under the sources lock, classifies each
     mapping's authorization against the request's `issued_at` with a 300-second skew.
     It is `in_scope` when the authorization certainly predates the request, `excluded`
     (never frozen) when it certainly follows, and `held` otherwise. Every matching grant
     waits for review if the time is missing or implausibly far in the future.
     A sole remaining grant may follow a previously erased one.
   - **Freeze.** In-scope and held scopes freeze the non-deleted generations of that
     authorization on that origin's past-posts source. A grant made later never joins the
     scope, and a newer authorization is not deleted by an old callback.
   - **State.** The receipt is `pending`, or `completed` at once when nothing is in
     scope, or `needs_review` (below).
4. **The answer** carries a fresh random 128-bit capability. The database keeps only
   its SHA-256 digest, and the status URL is `…/status?code=<capability>`. An exact retry
   after reconnection still refers to the original request.
5. **The cleanup is the worker's.** The clock's `past_posts_lifecycle_sweep` (every 60
   seconds, not gated on the past-posts source's activation, because a deletion closes things)
   marks scopes of removed workspaces `workspace_purged` and mints at most 25
   `meta_deletion_cleanup` jobs, one per receipt and workspace with due work. Each job
   runs four steps, each its own tenant transaction, never one across a provider call:
   - **A. Fence.** Held generations enter `review_hold` and wait. Included
     generations enter `deletion_pending`. For these, the worker flags bound live
     stories `cancel_requested`, disables their card buttons and clears any
     matching sync checkpoint. This step leaves the credential alone.
   - **B. Drain transit.** Every admitted upload is looked up, settled and destroyed,
     and a lookup must then answer absent before it is recorded destroyed. A run takes
     at most 50 uploads per source, those not yet past the hour below first and then
     the oldest, so uploads the provider never accounts for cannot hide a later one it
     can settle; the rest are still owed and the next run takes them. An upload still
     unsettled after one hour on the database clock sends the receipt to review
     (`transit_unresolved`). Nothing is ever uploaded again. With no transit store
     the worker asks the provider nothing: a scope that holds no unresolved upload
     completes, and one that does waits, then goes to review after the hour.
   - **C. Redact**, all or nothing, through `fn_past_posts_redact_generation_records`
     (past-posts lifecycle cleanup): provenance and artifact records, then the bound stories' queued card
     payloads (once those stories are terminal and nothing is owed delivery), then
     the observations and shared item fields.
   - **D. Recount and report.** Every category of the completion predicate is counted
     from the database. Only a zero in all of them completes the scope; a successful
     call completes nothing. The report door enforces the structural part itself: it
     refuses a completion, by name, unless every generation the scope froze is deleted
     and no upload of them is unresolved.
6. A story parked for review is left to a human, and the receipt waits (`intent_live`).

## Receipt states and the public status

| Receipt state | Public status |
|---|---|
| `pending` | `in_progress` |
| `needs_review` | `in_progress` |
| `completed` with scopes still present | `in_progress` |
| `completed` without scopes | `completed` |

The public status says nothing finer: a receipt held for review is
still `in_progress`. A receipt is `needs_review` for one of these reasons:

- `ordering_ambiguous`: a scope is `held` because the request's order against a grant
  is within the skew or missing. Its generations stay unavailable and undeleted.
- `app_unrecognized`: the app identity is not `instagram:<digits>`. A callback signed
  with the legacy Facebook secret is `facebook:legacy` and an unset app id is
  `instagram:unconfigured`; neither is ever mapped to an account.
- `transit_unresolved`: an admitted upload stayed unsettled past the one-hour horizon.
  Cleanup retries hourly. The worker can finish import cleanup when the upload is
  settled and destroyed. Retained records still require review.
- `mapping_incomplete` is reserved and is never raised automatically. Check
  [legacy mappings](meta-deletion-review.md#before-rollout) separately.

After upgrade, the review queue also reports `ordering_ambiguous` for an
undated scope whose imports were already cleaned up, even if its receipt
was marked completed. Each such scope needs its own ordering decision
before any remaining grant can be erased.

The [owner procedure](meta-deletion-review.md) resolves uncertain ordering
against independent evidence. It also covers unrecognized apps, missing
identity evidence, workspace purges, and final erasure. It cannot bypass
unsettled transfers. Operator functions use the caller's privileges and
neither runtime login can execute them.
Keep the affected offer closed while a case is unresolved. Leave cleanup running.

A scope's own states are `pending`, `cleaning`, `held`, `completed` and
`workspace_purged`.

## Deauthorize in detail

The subject is matched through verified identity mappings: the (app identity, subject)
a same-token OAuth exchange proved, never `provider_account_ref`
(`fn_meta_subject_mappings`, `meta_identity_mappings`). Each mapped workspace runs in its own transaction
under its tenant and the `system` actor, and each account's current authorization is
classified against the signed issuance time. A grant verified before the request by
at least five minutes is in scope. A grant authorized at least five minutes after it
is newer. Missing or implausibly future issuance, a tie, and evidence inside the
clock-skew window leave the grant in place for review. A reconciled mapping's
verification time can prove it already existed when the request was issued.

An in-scope current authorization revokes the local credential. Its history
generation is fenced if present. This also works for publish-only connections.
A legacy Facebook signature or a match on the account's reference alone supplies
no verified Instagram grant ownership. Meta receives the same 200 response.

The API logs `meta deauthorize: reconciliation required` for unmatched subjects,
ambiguous order, and unmapped reference matches. The warning carries counts and an
opaque, signing-app-specific reference. Compare that reference privately against
an app-scoped subject established independently by a same-token identity read.
The signing key used for the callback is required for this comparison. Account
reference equality alone never establishes a tenant. An operator must keep the
case open while either the app, subject, or order is unresolved.

## Removing a destination or offboarding a workspace

Removing a destination disables its local grant. Workspace offboarding does the
same after in-flight work drains. Each locally disabled Instagram grant records
`manual_withdrawal_required` in the workspace audit. The removal command also
returns `manual_meta_withdrawal_required` when it disables a grant. Storydump
does not have a verified per-workspace Meta withdrawal API.

If the account owner wants to withdraw the app permission at Meta, first check
whether the account is still needed in another workspace. Removing Storydump from
the Instagram account's app permissions can cut off every workspace using that
app and account. Keep the remote withdrawal open until the account owner confirms
their decision and its outcome.

Disconnecting Drive or offboarding a workspace stops local Drive access and
records `manual_withdrawal_required` with provider `gdrive`. A Drive disconnect
also returns `manual_google_withdrawal_required` when it disables a grant.
Google withdrawal can invalidate the same account's grants across the OAuth
project, including other workspaces. The account owner can withdraw access in
their Google Account after checking whether it is still needed elsewhere.

Already-queued withdrawal jobs make no provider calls. A job whose digest
still matches the locally revoked grant records the manual obligation. Jobs
without a digest or with a changed grant record `revoke_failed` with reason
`unbound_legacy_grant` or `grant_changed` for reconciliation.

## Cascade scope

Deauthorization touches the mapped credential and its history generation. The
account, its posting history, and its workspace stay in place.

**Data deletion without the key ring** writes nothing. It logs only the event and returns
the receipt.

**Data deletion with the key ring** starts with a durable receipt. The worker
removes imported observations, provider-derived item fields, provenance,
artifact records, staged copies and bound card payloads. Owner review checks
the exact authorization again, erases the verified mapping and replaces the
generation's provider subject. For a current grant it also removes the local
credential material and profile, retires the source and minimizes associated
history. The workspace, other origins, Drive files and later grants survive.
Retiring an enabled source resets remaining positive mix shares to equal.

Public status discloses no match information. A no-match and a successfully
resolved request look the same. Only independent evidence proves which data
was removed. The HTTP routes execute no direct SQL.

## What a completed deletion leaves

Review this retention allowlist with the privacy owner before external reuse.

| Record | Remaining fields and purpose |
|---|---|
| Receipt and review decisions | App identity, keyed request digest and version, timestamps, status and digests of status codes support retries and status lookup. Coded actions, opaque case and target references, actor and time document decisions. Detailed scopes, results and frozen links are removed. |
| Connection and generation history | Internal IDs, timestamps and application ID preserve relationships. A removed current account has a placeholder reference and a revoked credential row with an empty payload. The authorization mapping is gone. A later grant retains its own details. |
| Items and repost protection | Redacted item references, keyed media digests and revision numbers protect locks. A fresh connection has a new origin. Media already protected by a different origin stays excluded. |
| Operational history | State, timing, counts, internal references, workflow outcomes, withdrawal audit including a grant digest and delivery references remain. For the erased current account the terminal story loses provider IDs, links and errors. A required container field uses a placeholder. Matched responses, job references, saved labels and attributable notices are minimized. |
| Exceptions | A past grant does not own a later connection's shared ledger. Historical notices may contain handles without a reliable account link. Verify earlier templates, logs, backups, provider copies, delivered Telegram messages and browser copies separately. |

There is no scheduled expiry for this evidence. The privacy owner must
document the purpose, basis, access, duration and disposition of every
exception and confirm it against the running service. This inventory does
not constitute approval.

## Checking deletion locally

`tests/scripts/test_meta_deletion_flow_gate.py` connects two accounts with
synthetic providers and records an import for each on disposable PostgreSQL.
It sends a signed request through the HTTP route and follows the exact returned
URL without a login across fresh app instances. It checks the frozen scope,
exercises a hold and its resolution, then runs the deletion job. The test
checks a blocked erasure rolls back source retirement. It verifies an
unrelated account, the minimized account, replay and reconnection. It also
checks stale writes, previous media exclusion and a fresh import.
The [owner procedure](meta-deletion-review.md) lists the other targeted gates.
These are synthetic checks. They cannot verify Meta's real identity mapping
or the removal of a copy at an external provider.

## Tenant-free lookup

A Meta callback names no workspace. Direct reads of `ig_accounts`, `oauth_credentials`
and `meta_identity_mappings` under the runtime roles are tenant-scoped, so the callbacks
cannot discover ownership through an ordinary unscoped table query. Narrow SECURITY
DEFINER doors, owned by `svc_maintenance` and given only the EXECUTE grants they need,
answer instead:

- **`fn_meta_accounts_for_ref`**, for `svc_ingress`: the account-reference lookup
  `meta_callbacks.resolve_ig_accounts` calls. Deauthorize uses these results only to count unresolved hints.
- **`meta_identity_mappings`'s `fn_meta_subject_mappings`**, for `svc_ingress`: the verified mappings of an
  (app identity, subject), across workspaces.
- **`fn_meta_deletion_receive` and `fn_meta_deletion_status`**, for
  `svc_ingress`: record a request and read a capability's status.
- **`fn_meta_receipt_scope` and `fn_meta_receipt_progress`**, for `svc_worker`: a
  claimed tenant's scopes of one receipt, and the report of one scope's progress.

The receipt and decision tables have no runtime grants. Owner decisions use the separate [review procedure](meta-deletion-review.md).
Revocation runs per workspace with an explicit tenant and actor.

## The app secret is not one setting

`settings` carries two — `INSTAGRAM_APP_SECRET` (annotated *preferred*) and
`FACEBOOK_APP_SECRET` (the older Facebook-app secret; `settings.py`'s note says the
callbacks verify against `INSTAGRAM_APP_SECRET`, then this). Which one signs these callbacks is
decided by **which Meta app the URLs are registered under**, a submission-time
fact the code cannot read. Keying to the wrong one refuses 100% of Meta's
requests and fails App Review, with no symptom beyond a warning line.

Both are therefore candidates, preferred first, and a request is accepted if it
verifies against either — the ordinary key-rotation posture. Every candidate is
a secret we hold, each is checked by a full constant-time comparison, and no
secret configured at all still refuses everything.

The setting that verified a request also names the **app identity** that mappings and
receipts are keyed to: `instagram:<INSTAGRAM_APP_ID>` for the Instagram secret,
`instagram:unconfigured` while that id is unset or is not digits, and `facebook:legacy`
for the legacy secret. It names the app, never the secret's value, so a secret's
rotation maps to the same app, and the two apps cannot alias on a raw subject.

**Give the two apps different secrets.** If both settings hold the same value, the
signature cannot say which app signed. Such a request is ambiguous and is named for the
legacy app, so no mapping answers to it and a deletion request is held for review
(`needs_review`, `app_unrecognized`); a warning is logged for each one. Naming the
preferred setting instead would read a request the legacy Facebook app signed as
Instagram's.

**When you register the callback URLs, note which app you used.**

## Signature verification

`meta_callbacks.verify_signed_request` verifies HMAC-SHA256 over the **raw
base64 payload string**, not the re-encoded JSON — re-serialising would produce
different bytes for the same logical payload and break honest requests.

Properties, each pinned by a test that fails when the property
is removed:

- **Fails closed.** No configured secret refuses everything rather than
  accepting everything — asserted on both callbacks, and directly on the
  primitive, since the route cannot reach the primitive's own guard.
- **The algorithm is checked against a constant**, never dispatched from the
  payload's own field — otherwise a correctly signed request declaring
  `"algorithm": "none"` would be honoured.
- **`hmac.compare_digest`**, not `==`.
- **One refusal for every failure mode.** A caller never learns whether the
  deployment holds a secret or how close their forgery was.

## The key ring

Durable receipts and the worker's cleanup need `PAST_POSTS_HMAC_KEYS`. Its shape, how to
rotate it without splitting a request into two receipts, and what happens without it are
in [`instagram-past-posts-review.md`](instagram-past-posts-review.md#5-the-key-ring).
Without a transit store the worker still runs `meta_deletion_cleanup`: it asks the
provider nothing, so it completes only scopes that hold no unresolved upload.

## Known gaps

1. **The isolated callback unit tests run no SQL.** `tests/src/api/test_meta_callbacks.py` builds
   an engine-less app, so statement bodies never run there. The receipt,
   mapping, deauthorize and cleanup SQL does run, under the runtime roles on a
   throwaway database, in `tests/scripts/test_meta_deletion_flow_gate.py`, `test_meta_deletion_receipts_gate.py`,
   `test_meta_identity_mapping_gate.py`, `test_meta_receipt_doors_gate.py`,
   `test_past_posts_lifecycle_gate.py`, `test_past_posts_deletion_cleanup_gate.py` and
   `test_instagram_source_gate.py` (scene 6).
2. **Owner decisions and exceptions require independent verification.**
   Confirm the operator workflow, the basis for retained records and the
   treatment of backups and legacy notices before sign-off.
3. **Which identifier Meta's callbacks carry is assumed.** The code takes `/me`'s `id`
   to be the app-scoped id named as `user_id`. Confirming that against Meta's test
   callback, and which Meta app the URLs are registered under, are owed.
4. **The transit store's real answers are unverified offline** (Cloudinary's Admin API
   fields, 404 as the only absence signal, destroy's `not found`), and the drain relies
   on them.
5. **`_b64url_decode` duplicates `google_oidc.py`.** Extracting a shared helper
   means editing another signature-verification path.

## See also

- [`instagram-past-posts-review.md`](instagram-past-posts-review.md) — testing, prerequisites, activation, permissions, the key ring and limits
- [`instagram-source-isolated-gate.md`](instagram-source-isolated-gate.md) — the full-composition gate, scene 6 of which drives these endpoints
- `src/services/target/meta_callbacks.py` — verification, fingerprints and the receipt doors' callers
- `src/api/routes/meta.py` — the routes
- `src/services/target/past_posts_lifecycle.py` — deauthorize's revocation; `past_posts_deletion.py` — the cleanup job
- `tests/src/api/test_meta_callbacks.py` — the signature proofs

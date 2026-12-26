# Review Instagram deletion requests

This procedure is for the privacy owner and the database schema owner.
Use a restricted case record and a unique, nonzero UUID for each verified
case. Keep evidence outside this repository. Never put a signed request,
status link, confirmation code, account reference or customer detail in
public notes, shell history or logs. Use a personal audited database login.
The API and worker cannot make these decisions.

## Before rollout

Have the schema owner verify that legacy Instagram authorizations have
been reconciled. In a private, read-only owner session, bind the release's
Instagram app identity as `:app_identity` and check the current coverage.

```sql
BEGIN READ ONLY;
SELECT count(*) AS missing_current_mappings
FROM ig_accounts a
JOIN oauth_credentials c ON c.workspace_id = a.workspace_id AND c.ig_account_id = a.id
WHERE a.state = 'active' AND a.provider_account_ref NOT LIKE 'manual:%'
  AND c.provider = 'ig_login' AND c.state = 'active'
  AND NOT EXISTS (
    SELECT 1 FROM meta_identity_mappings m
    WHERE m.workspace_id = a.workspace_id AND m.ig_account_id = a.id
      AND m.credential_id = c.id AND m.is_current AND m.app_identity = :app_identity
  );
ROLLBACK;
```

Investigate any missing mappings before relying on automatic matching. Zero
establishes current coverage only. Check earlier gaps independently, including
inactive accounts and requests that matched just one of several workspaces.
A receipt freezes its scope on first delivery. A mapping discovered later
does not amend that receipt, even on replay. Escalate affected cases to the
privacy owner and arrange a fresh verified request where needed.

Deployment applies the review and erasure migrations automatically. Confirm
that both `fn_meta_review` and `fn_meta_erase` are installed and the API and
worker run the new version before any decisions.
An older worker can abort reconciliation when it encounters the new generation
guard. Check for interrupted batches and verify progress with the updated
worker. Keep both migrations in any corrective release.

## Before a decision

1. Establish the person's authority, originating app, affected connection
   and request time independently. Use verified support records and the
   provider's original evidence. A handle, an account number alone, an
   HTTP success, a status link or the mere absence of imports proves none
   of these. Record the evidence, affected scope, alternatives considered
   and decision in the private case.
2. Review the [retained data inventory](meta-callback-endpoints.md#what-a-completed-deletion-leaves).
   Establish which legacy notices, shared records, backups and provider
   copies have to be removed or covered by a documented exception. A
   historical handle can belong to another person. Never infer ownership
   of a notification from its text alone. If an exception is unresolved,
   leave the case open and escalate to the privacy owner.
3. Check the installation has durable receipt support and the original
   digest versions. A status of `received` alone has no receipt behind it.
   [Record that request by hand](#record-a-request-that-came-by-email).
   Store no customer data in the case UUID.
   The upgrade holds pending undated work and exposes previously
   completed scopes for review. For held requests, it links any missed
   imports from the same authorization so the worker can suspend their use
   during review. An existing cleanup in progress continues.
   Installation never erases grants. Older links can return to
   `in_progress` until review finishes.

After upgrade, an undated scope that already finished import cleanup
also appears as `ordering_ambiguous`. This applies once any in-flight
cleanup finishes. Review each such scope separately, including overlapping
requests. An `include` decision moves completed cleanup to retained-data
review. An `exclude_newer` decision preserves the later grant. Neither
decision restores deleted imports. A dated request for the same grant
cannot bypass an outstanding ordering decision.

## Record a request that came by email

An email leaves no receipt, and every step below needs one. Once step 1
above is done, the schema owner records the request. It then goes the way
of a request through Meta.

The worker finishes a request only where the
[key ring](instagram-past-posts-review.md#5-the-key-ring) is set. A status of
`received` says that it was missing. Set it on both services first.

In a read-only owner session look up the connection's verified identity. Do
the same for a request that came through Meta.

```sql
BEGIN READ ONLY;
SELECT m.authorization_id, m.app_identity, m.subject_ref, m.is_current,
       m.verified_at, COALESCE(m.authorized_at, (
         SELECT max(e.created_at) FROM audit_events e
         WHERE e.workspace_id = m.workspace_id AND e.entity_kind = 'credential'
           AND e.entity_id = m.credential_id AND e.actor_kind = 'user'
           AND e.to_state = 'active' AND e.created_at <= m.verified_at
       )) AS connected_at
FROM meta_identity_mappings m
WHERE m.workspace_id = :workspace AND m.ig_account_id = :account
ORDER BY m.verified_at;
ROLLBACK;
```

- Write each `authorization_id` into the private case. It is the
  `:authorization` of the comparison under [Read the queue](#read-the-queue).
  A request can cover the account in several workspaces. Look up each one,
  with the target's `workspace_id` and `ig_account_id` from
  `meta_deletion_receipt_scopes`: its identity has to be the one you verified.
- `connected_at` is when the person connected. Where it is empty, nothing
  recorded that. `verified_at` is only when Storydump checked the connection:
  earlier than the request, it proves that the connection is older. Later, it
  proves nothing: leave the request waiting and escalate.
- Take `app_identity` and `subject_ref` from the current row. Without one the
  connection has no verified identity: a request would match nothing and read
  `completed`. Stop and escalate to the privacy owner, also when another row
  names a different pair.

Use the engine described under
[Erase reviewed local data](#erase-reviewed-local-data).

```python
from hashlib import sha256

from src.services.target.meta_callbacks import receive_deletion

receipt = await receive_deletion(
    engine, app_identity=app_identity, subject=subject_ref, issued_at=None,
    fingerprints=[(1, sha256(case_uuid.bytes).hexdigest())],
)
```

- The request covers every workspace that connected this Instagram account,
  as a request through Meta does.
- Leave `issued_at` empty. Every connection it matches then waits in the
  queue as `ordering_ambiguous`. Until the decision the connection stays as
  it is and only the use of its past posts is suspended.
- To decide, compare `connected_at` with the time the email arrived.
  `include` a connection that is older.
- Running it again with the same case returns the same receipt and a new
  code.
- `receipt.code` opens the
  [status page](meta-callback-endpoints.md#the-two-endpoints) for the
  person. The database keeps only its digest.

## Read the queue

Nothing reports a waiting request, so look every week: the privacy policy
promises an answer within 30 days.

Run the following in a private schema-owner session. This read changes
nothing. Use the last target UUID as the first argument on the next page.
Restart at the beginning on subsequent passes because UUIDs do not sort
by arrival time. A missing item may still be in ordinary cleanup.

```sql
BEGIN READ ONLY;
SELECT * FROM fn_meta_review_queue(NULL, 25);
ROLLBACK;
```

The queue returns opaque references, a reason, ordering times and whether
the mapping is current. Treat those as private. Recheck the selected target
against the case before each irreversible action. Confirm whether another
request covers the same authorization. Neither the review queue nor the
case UUID independently verifies the operator's evidence.

In a read-only transaction bind the selected receipt and target, and as
`:authorization` the one written into the private case. It comes from the
[lookup by workspace and account](#record-a-request-that-came-by-email), never
from the request's own rows. The query below includes overlapping receipts
still in cleanup, which the queue can omit.

```sql
SELECT sibling.receipt_id, sibling.scope_id, sibling.state,
       sibling.disposition, picked.authorization_id = :authorization AS verified_grant
FROM meta_deletion_receipt_scopes picked
JOIN meta_deletion_receipt_scopes sibling
  USING (workspace_id, credential_id, authorization_id)
WHERE picked.receipt_id = :receipt AND picked.scope_id = :target
ORDER BY sibling.receipt_id;
```

For a mapped target stop if any grant comparison fails, if the selection
has changed, or if a sibling lacks case evidence. The write checks the
live set again. Reconcile the recorded decisions after it commits.
Save the exact scope UUIDs from the reviewed lookup in the private case,
including the selected target. Local data erasure below requires that list.

## Decide one target

Use bound parameters with the schema owner's client. Run just the
verified decision in a short transaction and confirm the returned result
before committing. Roll back on uncertainty. Never edit a ledger row by
hand or launch a posting process to move a case forward.

```sql
SELECT fn_meta_review(:receipt, :target, :decision, :case_id, :replacement);
```

| Queue reason | Permitted action |
|---|---|
| `ordering_ambiguous` | `include` only with proof the grant was covered. The worker can then flag bound stories for cancellation, disable approval buttons and destroy imported data and temporary copies. Obtain separate approval for these consequences. `exclude_newer` only with proof the grant came later. The last hold can restore an eligible source and rearm its next read. Neither action authorizes a post. |
| `app_unrecognized` or `mapping_incomplete` | For a receipt with no scopes use the receipt UUID as target. Use `no_match` only after independently establishing there is no matching data. For a match, obtain a fresh verified callback under the correct app. It must arrive strictly later, finish with zero scopes and have an erasure decision under this case. Purge or no-match alone cannot qualify. Use `fulfilled` with its receipt UUID as the replacement only after verifying both requests concern the same person and scope. |
| `purged` | Verify workspace removal and external obligations. Use `purged` to compact the residual scope. The procedure checks that the workspace is gone. |
| `transit_unresolved` | No override. Investigate storage settlement and destruction through the established provider process. Leave cleanup to retry. |
| `retained_data` | Proceed to the separate owner operation below after verifying the scope and exceptions. |

After the last `exclude_newer`, verify the account and source separately.
A current source can resume only when its normal read checks pass, including
token expiry. If a refresh was in progress, check again after it settles.
A legacy account that had no history source can still lack one if its
reconciliation ran during the hold. Exclusion does not initiate a provider
read. The next activated release retries missing sources and creates them
**Off**. Check **Settings › Publishing › Posting mix** after that release.
If access is needed sooner, arrange a separately authorized reconnect and
verify the saved history choice.

Use SQL NULL for the replacement except for `fulfilled`. The result is
`recorded` or `replay`. Conflicting decisions fail. Make a new decision only
for a different stage or target. If proof is missing, do nothing.
A later callback alone cannot establish that two people are the same.

## Erase reviewed local data

This step can irreversibly disconnect the matching current account,
remove its profile, retire the source and change the workspace mix using
the ordinary membership rules. Retiring an enabled source resets remaining
positive shares to equal. A return requires fresh consent. Erasing the
current connection also expires pending Instagram reconnects for that
account and every unfinished first connection in the workspace, because a
typed handle alone does not establish the Instagram identity. Reconnects
for other verified accounts remain valid. Check the saved status before
starting a new connection. Confirm these effects and all overlapping
requests before acting. The same authorization can appear in several
completed receipts. One verified operation compacts all those copies under
the same case. Any pending or held copy blocks it. Pass the saved scope
list unchanged; do not refresh it automatically when writing. If the set
has changed, stop and review the overlapping requests again.

Before calling the adapter, obtain the same authorization as for
`include`. The operation can also commit a return to ordinary cleanup
if it finds a generation missed by an older request. That can flag
bound stories for cancellation, disable card buttons and destroy scoped
copies. This can happen before the caller sees the result.

Use a dedicated schema-owner SQLAlchemy async engine with logging disabled
and bound UUIDs. Never use a runtime login. This one takes the owner's
address as Neon gives it and leaves bound values out of SQLAlchemy's error
messages.

```python
from src.services.target.unit_of_work import asyncpg_url, create_engine

engine = create_engine(asyncpg_url(owner_url))
```

### End the account's work first

A request neither revokes the token nor pauses posting. The operation
refuses a current grant while its account has an unfinished Story, a
message to send or a queued job. Once the queue shows `retained_data` with
`current_grant` true, end that work in this order.

1. Remove the account, unless it already is. A workspace owner or admin can
   choose **Remove** for it in **Settings › Connections**. Otherwise the
   schema owner runs the same command, with the target's `workspace_id` and
   `ig_account_id` from `meta_deletion_receipt_scopes`.

   ```python
   from sqlalchemy import text

   from src.services.target.commands import REGISTRY, Command

   async with engine.begin() as conn:
       await conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
       await REGISTRY["disable_account"](
           conn,
           Command(
               kind="disable_account", workspace_id=str(workspace_uuid),
               actor_user_id=str(operator_uuid), channel="operator",
               args={"ig_account_id": str(account_uuid)},
           ),
       )
   ```

   The schedule stops and the stored token is revoked locally. Waiting
   Stories are marked for cancellation and those in review are given up.
   `operator_uuid` is your own Storydump user ID, recorded where a Story
   given up still had an open publish attempt. The workspace's chats see
   what they see after **Remove**.
2. Let its Stories end. The worker cancels the marked ones, settles what it
   had started and sends the messages already queued. A Story that reaches
   review after the removal waits for a member to choose **Give up** in
   **Queue**.
3. Run the operation below. A refusal changes nothing. Wait and run it again.
   If it keeps refusing, look for messages to a chat that is gone. Nothing
   sends or ends those any more, and the refusal doesn't name them. They can
   also keep the cleanup of past posts from finishing.

   ```sql
   BEGIN READ ONLY;
   SELECT o.binding_id, count(*) AS messages
   FROM channel_outbox o
   JOIN channel_bindings b ON b.id = o.binding_id
   WHERE o.workspace_id = :workspace AND b.state = 'revoked'
     AND o.state IN ('pending', 'sending', 'ambiguous')
   GROUP BY o.binding_id;
   ROLLBACK;
   ```

   No row means that no chat is the reason: look at step 2 again. Otherwise
   run this for each chat it lists. It ends every waiting message of that
   chat, not only this account's: nothing can be sent there any more.

   ```python
   from src.services.target.bindings import retire_unsettled

   async with engine.begin() as conn:
       await retire_unsettled(conn, binding_id=str(binding_uuid))
   ```

Nobody should reconnect the account in between. That creates a newer grant,
which the operation leaves in place. Tell the person so before step 1: while
a request waits, the Library may suggest just that.

### Run the operation

The owner adapter opens and commits its own transaction. Do not wrap it in
another transaction.

```python
from src.services.target.meta_deletion_review import erase_reviewed

result = await erase_reviewed(
    engine, receipt=receipt_uuid, target=scope_uuid, case=case_uuid,
    reviewed_scopes=reviewed_scope_uuids,
)
```

- `erased_current` removes the matching current local grant and profile,
  minimizes terminal records and records a manual provider withdrawal
  obligation. Assess shared access before asking for withdrawal at
  Instagram. The operation makes no provider request.
- `erased_past` removes the old mapping and generation identity. A newer
  connection and its shared records survive.
- `requeued` means a previously uncounted generation requires cleanup.
  Wait for a new review entry. `replay` means the same case already ran.
- A refusal rolls back all local changes, including source retirement.
  Resolve unfinished work through its normal owner. For a current grant,
  let queued or running credential refreshes settle and verify that the
  same authorization is still in scope. Never force a story,
  an ambiguous operation or an outstanding message to a terminal state,
  except messages to a chat that is gone (step 3 above).
  If the response was lost, check the queue, scope and decision history
  first. A requeue records no final erasure decision. Once cleanup finishes,
  another call can erase the grant. Repeat the evidence and approval checks
  before retrying. Keep the original case reference.

## Verify the outcome

Compare the original link privately before and after. It must stay open
until all scopes are resolved. The same completed status also covers a
verified no-match. Check audited decisions and independent evidence of
removal, other workspaces and later grants. Record only outcomes and counts.
Before closing the privacy case, confirm provider withdrawal where required,
the disposition of legacy messages and the backup restoration procedure.
Escalate any unknown result. The app cannot recall copies already delivered
to a browser or chat.

For a rehearsal use only a disposable local database and synthetic providers.
The signed flow, and the steps from an emailed request to an erased account,
are in `tests/scripts/test_meta_deletion_flow_gate.py`. The decision,
overlap, rollback and upgrade cases are in that file and
`tests/scripts/test_meta_deletion_review_gate.py`. A local pass supplies
no evidence of a live provider callback, a production deletion or legal
approval.

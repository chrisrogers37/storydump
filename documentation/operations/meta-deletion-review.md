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
   digest versions. A status of `received` alone needs manual follow-up
   and a fresh verified request. Store no customer data in the case UUID.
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

## Read the queue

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

In a read-only transaction bind the selected receipt, target and the
authorization independently verified in the private case. The lookup
includes overlapping receipts still in cleanup, which the queue can omit.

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
and bound UUIDs. The owner adapter opens and commits its own transaction.
Do not wrap it in another transaction or use a runtime login.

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
  an ambiguous operation or an outstanding message to a terminal state.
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
The signed flow is in `tests/scripts/test_meta_deletion_flow_gate.py`.
The decision, overlap, rollback and upgrade cases are in that file and
`tests/scripts/test_meta_deletion_review_gate.py`. A local pass supplies
no evidence of a live provider callback, a production deletion or legal
approval.

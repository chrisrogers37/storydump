"""The schema owner's reviewed decisions on disposable PostgreSQL only."""

import uuid
from datetime import timedelta
from pathlib import Path

import psycopg2
import pytest

from tests.scripts import test_meta_receipt_doors_gate as doors

pytestmark = [pytest.mark.integration, pytest.mark.slow]
db = doors.db
owner = doors.owner


def ref():
    return str(uuid.uuid4())


def held(db):
    w = doors.world(db)
    who = doors.subject()
    doors.map_identity(db, w, who)
    r = doors.receive(db, who, [doors.fingerprint()])
    return w, who, r["id"]


def case(db, rid):
    [(target, reason)] = owner(
        db,
        "SELECT target_id, reason FROM fn_meta_review_queue() WHERE receipt_id=%s",
        (rid,),
    )
    return target, reason


def review(db, rid, target, decision, evidence, other=None):
    return owner(
        db,
        "SELECT fn_meta_review(%s,%s,%s,%s,%s)",
        (rid, target, decision, evidence, other),
    )[0][0]


@pytest.mark.parametrize("role", ["ingress", "worker"])
def test_runtime_roles_cannot_review_or_read_decisions(db, role):
    for sql in (
        "SELECT * FROM fn_meta_review_queue()",
        "SELECT fn_meta_review(NULL,NULL,NULL,NULL)",
        "SELECT fn_meta_finish_review(NULL)",
        "SELECT fn_meta_erase(NULL,NULL,NULL,NULL)",
        "SELECT * FROM meta_deletion_decisions",
    ):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            doors.run(db[role], sql)


def test_invalid_or_repeated_decision_does_not_change_the_scope(db):
    w, _, rid = held(db)
    target, reason = case(db, rid)
    proof = ref()
    assert reason == "ordering_ambiguous"
    for args in [
        (target, "include", None),
        (ref(), "include", proof),
        (target, "no_match", proof),
        (target, "complete", proof),
    ]:
        with pytest.raises(psycopg2.errors.RaiseException):
            review(db, rid, *args)
    assert doors.scopes(db, rid)[0][-1] == "held"
    assert review(db, rid, target, "include", proof) == "recorded"
    assert review(db, rid, target, "include", proof) == "replay"
    with pytest.raises(psycopg2.errors.RaiseException, match="conflict"):
        review(db, rid, target, "exclude_newer", proof)
    assert doors.scopes(db, rid) == [
        (w["ws"], w["authorization"], "in_scope", "pending")
    ]
    assert doors.receipt(db, rid)["state"] == "pending"
    assert owner(
        db, "SELECT decision, actor=session_user FROM meta_deletion_decisions"
    ) == [("include", True)]


@pytest.mark.parametrize(
    ("enabled", "assigned"), [(True, True), (False, True), (True, False)]
)
def test_exclusion_releases_only_the_last_hold(db, enabled, assigned):
    w, who, rid = held(db)
    other = doors.receive(db, who, [doors.fingerprint()])["id"]
    owner(
        db,
        "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
        " VALUES (%s,%s,'example',%s)",
        (w["ws"], w["past_posts"], int(enabled)),
    )
    if not assigned:
        owner(
            db,
            "UPDATE media_source_destinations SET state='retired' WHERE source_id=%s",
            (w["past_posts"],),
        )
    owner(
        db,
        "UPDATE media_sources SET next_sync_at=NULL, alerted_at=now(),state='error',current_authorization_generation_id=%s WHERE id=%s",
        (w["generation"], w["past_posts"]),
    )
    doors.set_lifecycle(db, w, "review_hold")
    for receipt, expected in ((rid, "review_hold"), (other, "active")):
        assert (
            review(db, receipt, case(db, receipt)[0], "exclude_newer", ref())
            == "recorded"
        )
        assert doors.lifecycles(db, w)[w["generation"]] == expected
        assert doors.receipt(db, receipt)["state"] == "completed"
        assert not doors.frozen(db, receipt)
    assert not owner(db, "SELECT * FROM fn_meta_review_queue()")
    readable = enabled and assigned
    assert owner(
        db,
        "SELECT next_sync_at IS NOT NULL,alerted_at IS NULL,state FROM media_sources WHERE id=%s",
        (w["past_posts"],),
    ) == [(readable, readable, "active" if readable else "error")]
    assert owner(
        db,
        "SELECT count(*) FROM audit_events WHERE entity_id=%s AND detail->>'reason'='review_released'",
        (w["past_posts"],),
    ) == [(1,)]


def test_last_exclusion_does_not_supersede_a_refreshing_current_grant(db):
    w, _, rid = held(db)
    ws, source = w["ws"], w["past_posts"]
    owner(
        db,
        "UPDATE workspaces SET source_mix_mode='equal',source_mix_policy_version=1,"
        " source_membership_policy='reset_equal',source_mix_revision=1,"
        " source_mix_conversion_version=1,source_mix_converted_at=now() WHERE id=%s",
        (ws,),
    )
    owner(
        db,
        "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
        " VALUES (%s,%s,'example',1)",
        (ws, source),
    )
    owner(
        db,
        "UPDATE media_sources SET current_authorization_generation_id=%s WHERE id=%s",
        (w["generation"], source),
    )
    doors.set_lifecycle(db, w, "review_hold")
    # The original token expires while the refresh is in flight.
    owner(
        db,
        "UPDATE oauth_credentials SET expires_at=now() WHERE id=%s",
        (w["credential"],),
    )
    target, _ = case(db, rid)
    assert review(db, rid, target, "exclude_newer", ref()) == "recorded"
    authority = "SELECT admitted,reason FROM fn_source_read_authority(%s,%s,true)"
    assert owner(db, authority, (ws, source)) == [(False, "credential_unavailable")]
    # Successful refresh writes the replacement on the same grant.
    owner(
        db,
        "UPDATE oauth_credentials SET expires_at=now()+interval '1 day',"
        " encrypted_payload='refreshed' WHERE id=%s",
        (w["credential"],),
    )
    assert owner(db, authority, (ws, source)) == [(True, None)]


def test_unrecognized_app_needs_independent_proof_and_cannot_bind_an_account(db):
    w, who, rid = held(db)
    unknown = doors.receive(db, who, [doors.fingerprint()], app="facebook:legacy")
    key = unknown["id"]
    assert case(db, key) == (key, "app_unrecognized")
    for action, other in (("include", None), ("fulfilled", rid), ("no_match", rid)):
        with pytest.raises(psycopg2.errors.RaiseException):
            review(db, key, key, action, ref(), other)
    assert doors.status(db, unknown["capability"]) == [("in_progress",)]
    assert review(db, key, key, "no_match", ref()) == "recorded"
    assert doors.status(db, unknown["capability"]) == [("completed",)]
    assert doors.scopes(db, rid) == [(w["ws"], w["authorization"], "held", "held")]


def test_mixed_workspace_receipt_waits_for_every_decision(db):
    a, b = doors.world(db), doors.world(db)
    who = doors.subject()
    for w in a, b:
        doors.map_identity(db, w, who)
    rid = doors.receive(db, who, [doors.fingerprint()])["id"]
    [(one,)] = owner(db, "SELECT target_id FROM fn_meta_review_queue(NULL,1)")
    [(two,)] = owner(db, "SELECT target_id FROM fn_meta_review_queue(%s,1)", (one,))
    review(db, rid, one, "include", ref())
    assert doors.receipt(db, rid)["state"] == "needs_review"
    review(db, rid, two, "exclude_newer", ref())
    assert doors.receipt(db, rid)["state"] == "pending"
    assert len(doors.scopes(db, rid)) == 1


@pytest.mark.parametrize("issued", [None, doors.T0 + timedelta(days=1)])
def test_late_generation_for_publish_only_authorization_cannot_land(db, issued):
    w = doors.world(db)
    auth = ref()
    who = doors.subject()
    doors.map_identity(db, w, who, authorization=auth)
    rid = doors.receive(db, who, [doors.fingerprint()], issued=issued)["id"]
    assert not doors.frozen(db, rid)
    with pytest.raises(psycopg2.errors.CheckViolation, match="under deletion review"):
        owner(
            db,
            "INSERT INTO instagram_past_posts_generations(workspace_id,source_id,"
            "origin_ig_account_id,credential_id,authorization_id,app_id,subject_id,authorized_at,lifecycle)"
            " VALUES (%s,%s,%s,%s,%s,'app','subject',now(),'superseded')",
            (w["ws"], w["past_posts"], w["iga"], w["credential"], auth),
        )
    doors.grant(db, w)


def apply_legacy_holds(db):
    sql = Path("scripts/migrations/015_meta_review.sql").read_text()
    owner(
        db,
        sql[
            sql.index("WITH held AS") : sql.index(
                "CREATE TABLE meta_deletion_decisions"
            )
        ],
    )


def test_upgrade_fences_a_legacy_hold_missing_its_later_generation(db):
    w, _, rid = held(db)
    owner(
        db, "DELETE FROM meta_deletion_receipt_generations WHERE receipt_id=%s", (rid,)
    )
    assert not doors.frozen(db, rid)
    apply_legacy_holds(db)
    apply_legacy_holds(db)
    assert doors.frozen(db, rid) == {w["generation"]}
    assert case(db, rid)[1] == "ordering_ambiguous"


def test_legacy_pending_replay_held_but_cleaning_preserved(db):
    w = doors.world(db)
    who = doors.subject()
    doors.map_identity(db, w, who)
    fp = doors.fingerprint()
    pending, cleaning = [
        doors.receive(db, who, [f], issued=doors.T0 + timedelta(days=1))["id"]
        for f in (fp, doors.fingerprint())
    ]
    owner(db, "UPDATE meta_deletion_receipts SET issued_at=NULL")
    owner(
        db,
        "UPDATE meta_deletion_receipt_scopes SET state='cleaning' WHERE receipt_id=%s",
        (cleaning,),
    )
    apply_legacy_holds(db)
    assert doors.receive(db, who, [fp])["id"] == pending
    assert case(db, pending)[1] == "ordering_ambiguous"
    assert doors.scopes(db, cleaning)[0][-1] == "cleaning"


def test_included_scope_can_be_compacted_after_workspace_purge(db):
    _, _, rid = held(db)
    target = case(db, rid)[0]
    proof = ref()
    review(db, rid, target, "include", proof)
    with pytest.raises(psycopg2.errors.RaiseException):
        review(db, rid, target, "purged", proof)
    # A disappeared workspace has no resources surviving the purge.
    owner(
        db, "DELETE FROM meta_deletion_receipt_generations WHERE receipt_id=%s", (rid,)
    )
    owner(
        db,
        "UPDATE meta_deletion_receipt_scopes SET workspace_id=gen_random_uuid() WHERE receipt_id=%s",
        (rid,),
    )
    doors.run(db["worker"], "SELECT fn_meta_receipt_cleanup_jobs(1)")
    assert case(db, rid) == (target, "purged")
    assert review(db, rid, target, "purged", proof) == "recorded"
    assert review(db, rid, target, "purged", proof) == "replay"
    assert not doors.scopes(db, rid)


def test_decision_serializes_with_source_mutation(db):
    w, _, rid = held(db)
    target, _ = case(db, rid)
    with psycopg2.connect(db["owner"]) as blocker, blocker.cursor() as cur:
        cur.execute("SELECT fn_lock_source_read_prefix(%s)", (w["ws"],))
        with pytest.raises(psycopg2.errors.LockNotAvailable):
            owner(
                db,
                "SET LOCAL lock_timeout='150ms'; SELECT fn_meta_review(%s,%s,'include',%s)",
                (rid, target, ref()),
            )
    assert review(db, rid, target, "include", ref()) == "recorded"


def erase(db, rid, target, proof, *, reviewed=None):
    scopes = [target] if reviewed is None else reviewed
    return owner(
        db, "SELECT fn_meta_erase(%s,%s,%s,%s::uuid[])", (rid, target, proof, scopes)
    )[0][0]


def no_history(db):
    """A second connection in the same workspace, with no source or intent."""
    chain = doors.world(db)
    ws = chain["ws"]
    [(account,)] = owner(
        db,
        "INSERT INTO ig_accounts(workspace_id,provider_account_ref,handle) VALUES (%s,'100','sample') RETURNING id",
        (ws,),
    )
    [(credential,)] = owner(
        db,
        "INSERT INTO oauth_credentials(workspace_id,ig_account_id,provider,encrypted_payload)"
        " VALUES (%s,%s,'ig_login','synthetic') RETURNING id",
        (ws, account),
    )
    w = dict(
        ws=ws,
        iga=account,
        credential=credential,
        authorization=ref(),
        media=chain["media"],
    )
    who = doors.subject()
    doors.map_identity(db, w, who)
    return w, who


def completed_import(db, w, who):
    r = doors.receive(
        db, who, [doors.fingerprint()], issued=doors.T0 + timedelta(days=1)
    )
    assert not doors.frozen(db, r["id"])
    assert doors.progress(db, r["id"], w, "completed") == "completed"
    assert doors.status(db, r["capability"]) == [("in_progress",)]
    target, reason = case(db, r["id"])
    assert reason == "retained_data"
    return r, target


def test_legacy_cleaning_finishes_before_order_review_and_exclusion(db):
    w, who = no_history(db)
    r = doors.receive(
        db, who, [doors.fingerprint()], issued=doors.T0 + timedelta(days=1)
    )
    rid = r["id"]
    # Before ordering review, the first undated request could reach cleaning on its own.
    owner(db, "UPDATE meta_deletion_receipts SET issued_at=NULL WHERE id=%s", (rid,))
    doors.progress(db, rid, w, "cleaning")
    apply_legacy_holds(db)
    [(target,)] = owner(
        db,
        "SELECT scope_id FROM meta_deletion_receipt_scopes WHERE receipt_id=%s",
        (rid,),
    )
    proof = ref()
    with pytest.raises(
        psycopg2.errors.RaiseException, match="ordering review unavailable"
    ):
        review(db, rid, target, "exclude_newer", proof)
    assert doors.progress(db, rid, w, "completed") == "completed"
    assert case(db, rid) == (target, "ordering_ambiguous")
    assert doors.status(db, r["capability"]) == [("in_progress",)]
    assert review(db, rid, target, "exclude_newer", proof) == "recorded"
    assert review(db, rid, target, "exclude_newer", proof) == "replay"
    assert not doors.scopes(db, rid)
    assert doors.status(db, r["capability"]) == [("completed",)]
    assert owner(
        db,
        "SELECT c.state,c.encrypted_payload,m.is_current FROM oauth_credentials c"
        " JOIN meta_identity_mappings m ON m.credential_id=c.id WHERE c.id=%s",
        (w["credential"],),
    ) == [("active", "synthetic", True)]


@pytest.mark.parametrize("legacy_first", [True, False])
@pytest.mark.parametrize("completed", [True, False])
def test_last_exclusion_releases_generation_omitted_by_legacy_scope(
    db, legacy_first, completed
):
    w, who, legacy = held(db)
    # Before the generation guard, a receipt could predate the first import.
    owner(
        db,
        "DELETE FROM meta_deletion_receipt_generations WHERE receipt_id=%s",
        (legacy,),
    )
    if completed:
        owner(
            db,
            "UPDATE meta_deletion_receipt_scopes SET state='completed', disposition='in_scope' WHERE receipt_id=%s",
            (legacy,),
        )
        owner(
            db,
            "UPDATE meta_deletion_receipts SET state='completed', review_reason=NULL, completed_at=now() WHERE id=%s",
            (legacy,),
        )
    other = doors.receive(db, who, [doors.fingerprint()])["id"]
    assert not doors.frozen(db, legacy)
    assert doors.frozen(db, other) == {w["generation"]}
    owner(
        db,
        "UPDATE media_sources SET current_authorization_generation_id=%s WHERE id=%s",
        (w["generation"], w["past_posts"]),
    )
    doors.set_lifecycle(db, w, "review_hold")
    first, last = (legacy, other) if legacy_first else (other, legacy)
    for receipt, expected in ((first, "review_hold"), (last, "active")):
        target, reason = case(db, receipt)
        assert reason == "ordering_ambiguous"
        assert review(db, receipt, target, "exclude_newer", ref()) == "recorded"
        assert doors.lifecycles(db, w)[w["generation"]] == expected
        assert doors.receipt(db, receipt)["state"] == "completed"


def test_legacy_completed_scope_requires_its_own_inclusion_before_erasure(db):
    w, who = no_history(db)
    legacy, target = completed_import(db, w, who)
    rid = legacy["id"]
    owner(db, "UPDATE meta_deletion_receipts SET issued_at=NULL WHERE id=%s", (rid,))
    apply_legacy_holds(db)
    assert case(db, rid) == (target, "ordering_ambiguous")
    dated, other = completed_import(db, w, who)
    proof = ref()
    with pytest.raises(
        psycopg2.errors.RaiseException, match="ordering review unavailable"
    ):
        review(db, dated["id"], other, "exclude_newer", proof)
    for receipt, scope in ((rid, target), (dated["id"], other)):
        with pytest.raises(psycopg2.errors.RaiseException, match="ordering decision"):
            erase(db, receipt, scope, proof)
    before = doors.receipt(db, rid)
    assert review(db, rid, target, "include", proof) == "recorded"
    assert review(db, rid, target, "include", proof) == "replay"
    assert doors.receipt(db, rid) == before
    assert case(db, rid) == (target, "retained_data")
    assert doors.status(db, legacy["capability"]) == [("in_progress",)]
    assert (
        erase(db, dated["id"], other, proof, reviewed=[target, other])
        == "erased_current"
    )
    assert owner(
        db,
        "SELECT stage,decision FROM meta_deletion_decisions WHERE receipt_id=%s"
        " AND target_id=%s AND case_id=%s ORDER BY stage",
        (rid, target, proof),
    ) == [("order", "include"), ("retention", "erased_current")]
    for r in legacy, dated:
        assert doors.status(db, r["capability"]) == [("completed",)]


def test_erase_refuses_a_completed_request_missing_from_the_review(db):
    w, who = no_history(db)
    a, target = completed_import(db, w, who)
    proof = ref()
    b, other = completed_import(db, w, who)
    with pytest.raises(psycopg2.errors.RaiseException, match="reviewed scopes changed"):
        erase(db, a["id"], target, proof)
    for scopes in ([], [target, target], [target, ref()], [target, other, other]):
        with pytest.raises(
            psycopg2.errors.RaiseException, match="reviewed scopes changed"
        ):
            erase(db, a["id"], target, proof, reviewed=scopes)
    for receipt in (a, b):
        assert doors.status(db, receipt["capability"]) == [("in_progress",)]
    assert owner(
        db, "SELECT state FROM oauth_credentials WHERE id=%s", (w["credential"],)
    ) == [("active",)]
    assert (
        erase(db, a["id"], target, proof, reviewed=[other, target]) == "erased_current"
    )


def test_same_grant_cases_compact_only_after_every_hold_is_decided(db):
    w, who = no_history(db)
    unknown = doors.receive(db, who, [doors.fingerprint()], app="facebook:legacy")["id"]
    a, target = completed_import(db, w, who)
    b = doors.receive(db, who, [doors.fingerprint()])
    proof = ref()
    with pytest.raises(psycopg2.errors.RaiseException, match="still under review"):
        erase(db, a["id"], target, proof)
    assert owner(
        db, "SELECT state FROM oauth_credentials WHERE id=%s", (w["credential"],)
    ) == [("active",)]
    sibling = case(db, b["id"])[0]
    review(db, b["id"], sibling, "include", proof)
    doors.progress(db, b["id"], w, "completed")
    assert (
        erase(db, a["id"], target, proof, reviewed=[target, sibling])
        == "erased_current"
    )
    for r in (a, b):
        assert doors.status(db, r["capability"]) == [("completed",)]
        assert not doors.scopes(db, r["id"])
    with pytest.raises(psycopg2.errors.RaiseException):
        erase(db, a["id"], target, ref())
    with pytest.raises(psycopg2.errors.RaiseException, match="evidence required"):
        review(db, unknown, unknown, "fulfilled", ref(), a["id"])
    assert review(db, unknown, unknown, "fulfilled", proof, a["id"]) == "recorded"
    after = doors.receive(db, who, [doors.fingerprint()], app="facebook:legacy")["id"]
    with pytest.raises(psycopg2.errors.RaiseException, match="evidence required"):
        review(db, after, after, "fulfilled", proof, a["id"])


def test_newer_authorization_on_same_credential_survives(db):
    w, who = no_history(db)
    r, target = completed_import(db, w, who)
    owner(
        db,
        "UPDATE meta_identity_mappings SET is_current=false WHERE credential_id=%s",
        (w["credential"],),
    )
    doors.map_identity(
        db, w, who, authorization=ref(), authorized_at=doors.T0 + timedelta(days=2)
    )
    assert erase(db, r["id"], target, ref()) == "erased_past"
    assert owner(
        db,
        "SELECT c.state, c.encrypted_payload<>'', a.handle, m.is_current"
        " FROM oauth_credentials c JOIN ig_accounts a ON a.id=c.ig_account_id"
        " JOIN meta_identity_mappings m ON m.credential_id=c.id WHERE c.id=%s",
        (w["credential"],),
    ) == [("active", True, "sample", True)]


@pytest.mark.parametrize("state", ["ready", "leased"])
def test_current_grant_waits_for_credential_refresh(db, state):
    w, who = no_history(db)
    receipt, target = completed_import(db, w, who)
    proof = ref()
    [(job,)] = owner(
        db,
        "INSERT INTO jobs(workspace_id,kind,lane,serialization_key,max_attempts,payload)"
        " VALUES (%s,'refresh_credential','bulk','cred:' || %s::uuid,5,"
        " jsonb_build_object('v',1,'credential_id',%s::uuid)) RETURNING id",
        (w["ws"], w["credential"], w["credential"]),
    )
    if state == "leased":
        owner(
            db,
            "UPDATE jobs SET state='leased', locked_by='test', lease_token=gen_random_uuid(),"
            " locked_until=now()+interval '1 minute' WHERE id=%s",
            (job,),
        )
    with pytest.raises(psycopg2.errors.RaiseException, match="unresolved work"):
        erase(db, receipt["id"], target, proof)
    assert doors.status(db, receipt["capability"]) == [("in_progress",)]
    owner(
        db,
        "UPDATE jobs SET state='succeeded', locked_by=NULL, lease_token=NULL,"
        " locked_until=NULL WHERE id=%s",
        (job,),
    )
    assert erase(db, receipt["id"], target, proof) == "erased_current"


def test_unresolved_work_blocks_and_terminal_records_are_minimized(db):
    w, who = no_history(db)
    r, target = completed_import(db, w, who)
    ws, account = w["ws"], w["iga"]
    proof = ref()
    [(intent,)] = owner(
        db,
        "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,provider_account_ref,"
        " approval_mode,schedule_slot_at,state,ig_media_id,ig_permalink) VALUES (%s,%s,%s,'manual:sample',"
        " 'manual',now(),'failed','old','old') RETURNING id",
        (ws, account, w["media"]),
    )
    [(binding,)] = owner(
        db,
        "INSERT INTO channel_bindings(workspace_id,channel,external_ref) VALUES (%s,'telegram_group',%s) RETURNING id",
        (ws, ref()),
    )
    [(notice,)] = owner(
        db,
        "INSERT INTO channel_outbox(workspace_id,binding_id,kind,payload)"
        " VALUES (%s,%s,'notification',jsonb_build_object('v',1,'text',%s::text)) RETURNING id",
        (
            ws,
            binding,
            "⚠️ Instagram connection for 100 needs re-authorization. Posting for this account is paused until you reconnect it from the dashboard.",
        ),
    )
    with pytest.raises(psycopg2.errors.RaiseException, match="unresolved work"):
        erase(db, r["id"], target, proof)
    owner(db, "UPDATE channel_outbox SET state='failed' WHERE id=%s", (notice,))
    [(job,)] = owner(
        db,
        "INSERT INTO jobs(workspace_id,kind,lane,serialization_key,max_attempts,payload)"
        " VALUES (%s,'reauth_prompt','bulk','ig:100',1,jsonb_build_object('v',1,'ig_account_id',%s::uuid)) RETURNING id",
        (ws, account),
    )
    with pytest.raises(psycopg2.errors.RaiseException, match="unresolved work"):
        erase(db, r["id"], target, proof)
    owner(db, "UPDATE jobs SET state='review_required' WHERE id=%s", (job,))
    # A historical notice tied only to a handle is not proof of identity.
    [(bound,), (legacy,)] = owner(
        db,
        "INSERT INTO channel_outbox(workspace_id,binding_id,kind,payload,state)"
        " SELECT %s,%s,'notification',jsonb_build_object('v',1,'text','⏳ @sample has no content left.') || extra,'failed'"
        " FROM (VALUES (jsonb_build_object('ig_account_id',%s::uuid)),('{}'::jsonb)) notices(extra) RETURNING id",
        (ws, binding, account),
    )
    assert erase(db, r["id"], target, proof) == "erased_current"
    assert owner(
        db,
        "SELECT state,provider_account_ref='erased:'||ig_account_id,ig_media_id,ig_permalink FROM post_intents WHERE id=%s",
        (intent,),
    ) == [("failed", True, None, None)]
    assert owner(
        db, "SELECT serialization_key='erased:'||id FROM jobs WHERE id=%s", (job,)
    ) == [(True,)]
    assert owner(
        db,
        "SELECT payload->>'redacted',payload->>'text' FROM channel_outbox WHERE id=%s",
        (notice,),
    ) == [("true", None)]
    assert owner(
        db, "SELECT payload->>'redacted' FROM channel_outbox WHERE id=%s", (bound,)
    ) == [("true",)]
    assert owner(
        db, "SELECT payload ? 'text' FROM channel_outbox WHERE id=%s", (legacy,)
    ) == [(True,)]
    assert owner(
        db,
        "SELECT count(*) FROM audit_events WHERE entity_id=%s AND detail->>'event'='manual_withdrawal_required'",
        (w["credential"],),
    ) == [(1,)]
    with pytest.raises(psycopg2.errors.CheckViolation, match="immutable"):
        owner(
            db, "UPDATE post_intents SET ig_media_id='changed' WHERE id=%s", (intent,)
        )


def test_unfinished_generation_omitted_by_an_old_receipt_goes_back_to_cleanup(db):
    w, who = no_history(db)
    # The generation predates the guard. Model an old completed scope
    # that had no frozen row when the new source was created.
    [(source,)] = owner(
        db,
        "INSERT INTO media_sources(workspace_id,provider,origin_ig_account_id,config)"
        " VALUES (%s,'instagram_past_posts',%s,jsonb_build_object('v',1)) RETURNING id",
        (w["ws"], w["iga"]),
    )
    [(g,)] = owner(
        db,
        "INSERT INTO instagram_past_posts_generations(workspace_id,source_id,origin_ig_account_id,"
        "credential_id,authorization_id,app_id,subject_id,authorized_at) VALUES (%s,%s,%s,%s,%s,'1','100',now()) RETURNING id",
        (w["ws"], source, w["iga"], w["credential"], w["authorization"]),
    )
    r = doors.receive(
        db, who, [doors.fingerprint()], issued=doors.T0 + timedelta(days=1)
    )
    rid = r["id"]
    owner(
        db, "DELETE FROM meta_deletion_receipt_generations WHERE receipt_id=%s", (rid,)
    )
    doors.progress(db, rid, w, "completed")
    target, _ = case(db, rid)
    assert erase(db, rid, target, ref()) == "requeued"
    assert doors.frozen(db, rid) == {g}
    assert doors.receipt(db, rid)["state"] == "pending"
    assert not owner(db, "SELECT decision FROM meta_deletion_decisions")
    assert doors.status(db, r["capability"]) == [("in_progress",)]

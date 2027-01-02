"""One rollback-only tenant transaction per case on the socket-only owner fixture."""

from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.services.target import (
    intent_ledger,
    owner_actions as actions,
    owner_moderation as moderation,
    owner_proposals,
    readers,
    unit_of_work,
)
from tests.owner_reads import actions_postgres, postgres

cluster = postgres.cluster
store = postgres.store
owner = actions_postgres.owner
pytestmark = pytest.mark.asyncio


@pytest.fixture
async def queue(owner):
    access, person = owner
    grant = await actions_postgres.connect(owner, permission="stories:moderate")
    ws = grant.workspace_id
    async with access._tenant(person.actor, ws) as tx:
        await actions._bind(tx, grant.ref)
        await unit_of_work.apply_gucs(tx, tenant_id=ws, channel="cli")
        try:
            source = await tx.scalar(
                text("""
                INSERT INTO media_sources(workspace_id,provider,config)
                VALUES (:ws,'gdrive','{"v": 1}') RETURNING id
            """),
                {"ws": ws},
            )
            account = await tx.scalar(
                text("""
                INSERT INTO ig_accounts(workspace_id,provider_account_ref,handle,tz)
                VALUES (:ws,'fixture-account','example','UTC') RETURNING id
            """),
                {"ws": ws},
            )
            item = await tx.scalar(
                text("""
                INSERT INTO media_items(workspace_id,source_id,provider_file_ref,content_hash,
                                        media_kind,file_name)
                VALUES (:ws,:source,'hidden-file','fixture-hash','image','hidden-name.jpg')
                RETURNING id
            """),
                {"ws": ws, "source": source},
            )
            yield tx, grant, dict(ws=ws, account=account, item=item)
        finally:
            await tx.rollback()


async def _story(
    queue,
    state="awaiting_approval",
    *,
    repeat=False,
    origin="planned",
    op=None,
    uploaded=False,
):
    tx, grant, binds = queue
    intent = await tx.scalar(
        text("""
        INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,provider_account_ref,
            approval_mode,schedule_slot_at,origin,repeat_unit,repeat_every,repeat_at)
        VALUES (:ws,:account,:item,'fixture-account','manual',now()-interval '1 minute',:origin,
                CASE WHEN :repeat THEN 'day' END,CASE WHEN :repeat THEN 1 END,
                CASE WHEN :repeat THEN time '13:00' END)
        RETURNING id
    """),
        binds | dict(origin=origin, repeat=repeat),
    )
    if state == "scheduled":
        return intent
    if state != "review_required":
        for next_state in ("prompt_pending", "awaiting_approval", "approved"):
            await intent_ledger.transition(tx, str(intent), next_state)
            if next_state == state:
                return intent
    if op or uploaded:
        await tx.execute(
            text("""
            UPDATE post_intents SET cap_consumed_on=(now() AT TIME ZONE 'UTC')::date-1,
                transit_asset_ref=CASE WHEN :upload THEN 'hidden-upload' END,
                ig_container_id=CASE WHEN :called THEN 'hidden-container' END,
                publish_step=CASE WHEN :called THEN 'publish_called' ELSE 'transit_uploaded' END
             WHERE id=:id
        """),
            dict(id=intent, upload=uploaded, called=bool(op)),
        )
        if origin == "cadence":
            await tx.execute(
                text("""
                INSERT INTO daily_post_counts(workspace_id,ig_account_id,local_date,count,cap_at_write)
                VALUES (:ws,:account,(now() AT TIME ZONE 'UTC')::date-1,1,4)
            """),
                binds,
            )
    if op:
        await tx.execute(
            text("""
            INSERT INTO provider_operations(workspace_id,intent_id,provider,op_kind,
                business_key,lease_token,state)
            VALUES (:ws,:id,'ig','publish',:key,:lease,:state)
        """),
            dict(
                ws=grant.workspace_id,
                id=intent,
                key=str(uuid4()),
                lease=uuid4(),
                state=op,
            ),
        )
    if state == "publishing_ambiguous":
        await intent_ledger.transition(tx, str(intent), "publishing")
    await intent_ledger.transition(tx, str(intent), state)
    return intent


async def _choose(tx, grant):
    page = await owner_proposals.targets(tx, grant, {"kind": "queue"})
    (choice,) = page["items"]
    assert len(choice["target"]) == 64 and "@example" in choice["label"]
    assert all(
        x not in str(choice) for x in (grant.workspace_id, "fixture-account", "hidden-")
    )
    return choice["target"]


async def _preview(tx, grant, action):
    params = dict(action=action, target=await _choose(tx, grant))
    expires = await tx.scalar(text("SELECT now()+interval '15 minutes'"))
    await owner_proposals.lock_source(tx, grant, "preview_story", params)
    pending = await actions._preview(
        tx, grant, "preview_story", params, expires, "fixture-membership"
    )
    assert pending["state"] == "pending"
    return pending


async def _apply(tx, grant, pending, expected="verified"):
    for _ in range(2):
        result = await actions._decide(
            tx, grant, str(pending["id"]), "apply", "chat", "fixture-membership"
        )
        assert result["state"] == expected
    assert await tx.scalar(
        text("""
        SELECT count(*) FROM audit_events WHERE workspace_id=:ws
        AND detail->>'event'='owner_command' AND detail->>'change_ref'=:ref
    """),
        dict(ws=grant.workspace_id, ref=str(pending["id"])),
    ) == int(expected == "verified")


@pytest.mark.parametrize(
    "action,state,lock",
    [
        ("skip", "skipped", "skip"),
        ("reject", "rejected", "reject"),
        ("mark_posted", "posted", "recent"),
        ("cancel", "awaiting_approval", None),
    ],
)
async def test_decide_once_and_verify_exact_effects(queue, action, state, lock):
    tx, grant, binds = queue
    intent = await _story(queue, origin="cadence")
    pending = await _preview(tx, grant, action)
    assert not pending["proposal"]["publishing"]
    assert (
        await tx.scalar(
            text("SELECT state FROM post_intents WHERE id=:id"), {"id": intent}
        )
        == "awaiting_approval"
    )
    await _apply(tx, grant, pending)
    current = await readers.row(
        tx,
        """
        SELECT state,cancel_requested,published_via,
               (SELECT kind FROM post_locks WHERE workspace_id=:ws) AS lock,
               (SELECT sum(count) FROM daily_post_counts WHERE workspace_id=:ws) AS debits,
               (SELECT count(*) FROM jobs WHERE workspace_id=:ws) AS jobs
          FROM post_intents WHERE workspace_id=:ws AND id=:id
    """,
        ws=binds["ws"],
        id=intent,
    )
    assert current == dict(
        state=state,
        cancel_requested=action == "cancel",
        lock=lock,
        published_via="manual" if state == "posted" else "api",
        debits=1 if state == "posted" else None,
        jobs=0,
    )
    if action == "cancel":
        assert "request" in pending["proposal"]["after"].lower()


@pytest.mark.parametrize(
    "action,op,via,verdict",
    [
        ("resolve_posted", "ambiguous", "api", "posted"),
        ("resolve_posted", "permitted", "api", "posted"),
        ("resolve_posted", "failed", "manual", None),
        ("resolve_posted", None, "manual", None),
        ("resolve_cancel", "ambiguous", None, "given_up"),
        ("resolve_cancel", None, None, None),
    ],
)
async def test_review_verdict_debit_and_upload_cleanup(queue, action, op, via, verdict):
    tx, grant, binds = queue
    # Keep the database calendar on a different date from the UTC account,
    # even on CI hosts that default to UTC.
    zone = await tx.scalar(
        text(
            "SELECT CASE WHEN (now() AT TIME ZONE 'UTC')::time < time '12:00' THEN 'Etc/GMT+12' ELSE 'Pacific/Kiritimati' END"
        )
    )
    await tx.execute(text("SELECT set_config('TimeZone', :zone, true)"), {"zone": zone})
    intent = await _story(
        queue, "review_required", op=op, origin="cadence", uploaded=True
    )
    pending = await _preview(tx, grant, action)
    proposal = pending["proposal"]
    assert set(proposal["args"]) == {"intent_id", "episode", "resolution"}
    assert proposal["args"]["resolution"] in ("cancel", "posted")
    if verdict:
        assert "uncertain" in proposal["effects"]
    if via == "manual":
        assert "by hand" in proposal["after"]
    await _apply(tx, grant, pending)
    result = await readers.row(
        tx,
        """
        SELECT state,published_via,cap_consumed_on=(now() AT TIME ZONE 'UTC')::date AS today,
               (SELECT response_ref->>'verdict' FROM provider_operations WHERE intent_id=:id) AS verdict,
               (SELECT sum(count) FROM daily_post_counts WHERE workspace_id=:ws) AS debits,
               (SELECT count(*) FROM jobs WHERE workspace_id=:ws AND kind='publish_pipeline') AS cleanup
          FROM post_intents WHERE id=:id
    """,
        ws=binds["ws"],
        id=intent,
    )
    assert result == dict(
        state="posted" if via else "cancelled",
        published_via=via or "api",
        today=via == "manual",
        verdict=verdict,
        debits=1,
        cleanup=int(via != "api"),
    )


@pytest.mark.parametrize(
    "action,initial,successors",
    [
        ("cancel", "scheduled", 0),
        ("cancel_series", "scheduled", 0),
        ("cancel_series", "review_required", 0),
        ("resolve_cancel", "review_required", 1),
        ("skip", "awaiting_approval", 1),
        ("reject", "awaiting_approval", 0),
        ("mark_posted", "awaiting_approval", 1),
    ],
)
async def test_repetition_and_requests(queue, action, initial, successors):
    tx, grant, binds = queue
    intent = await _story(queue, initial, repeat=True)
    pending = await _preview(tx, grant, action)
    assert "series" in pending["proposal"]["after"].lower()
    await _apply(tx, grant, pending)
    row = await readers.row(
        tx,
        """
        SELECT state,cancel_requested,repeat_unit,
               (SELECT count(*) FROM post_intents WHERE workspace_id=:ws AND id<>:id AND state='scheduled') AS successors
          FROM post_intents WHERE id=:id
    """,
        ws=binds["ws"],
        id=intent,
    )
    assert row["successors"] == successors
    assert row["cancel_requested"] is (initial == "scheduled")
    assert row["repeat_unit"] == (None if action == "cancel_series" else "day")
    if initial == "review_required":
        assert row["state"] == "cancelled"


async def test_automatic_successor_needs_separate_authority(queue):
    tx, grant, binds = queue
    await _story(queue, repeat=True)
    await tx.execute(
        text("UPDATE media_items SET auto_approve=true WHERE id=:item"), binds
    )
    with pytest.raises(PermissionError):
        await _preview(tx, grant, "skip")
    proposed = await moderation.prepare(
        tx, grant, dict(action="skip", target=await _choose(tx, grant))
    )
    assert proposed["publishing"] and "automatic" in proposed["effects"].lower()
    with pytest.raises(PermissionError):
        await _preview(tx, grant, "cancel_series")
    allowed = replace(grant, scopes=grant.scopes | {"publishing:control"})
    proposal = (await _preview(tx, allowed, "cancel_series"))["proposal"]
    assert proposal["publishing"] and "return to rotation" in proposal["effects"]


@pytest.mark.parametrize(
    "state,repeat,action",
    [
        ("scheduled", False, "cancel"),
        ("review_required", True, "cancel_series"),
        ("review_required", False, "resolve_cancel"),
    ],
)
async def test_release_for_automatic_reuse_needs_permission(
    queue, state, repeat, action
):
    tx, grant, binds = queue
    await _story(queue, state, repeat=repeat)
    await tx.execute(
        text("UPDATE media_items SET auto_approve=true WHERE id=:item"), binds
    )
    with pytest.raises(PermissionError):
        await _preview(tx, grant, action)


async def test_scoped_selectors_and_closed_actions(queue):
    tx, grant, _ = queue
    intent = await _story(queue, "scheduled")
    target = await _choose(tx, grant)
    for other in (
        replace(grant, ref=str(uuid4())),
        replace(grant, generation=grant.generation + 1),
        replace(grant, workspace_id=str(uuid4())),
        replace(grant, user_id=str(uuid4())),
    ):
        with pytest.raises(ValueError):
            await moderation.prepare(tx, other, dict(target=target, action="cancel"))
    for scope in ("changes:review", "stories:moderate"):
        limited = replace(grant, scopes=grant.scopes - {scope})
        with pytest.raises(PermissionError):
            await moderation.targets(tx, limited, {"kind": "queue"})
        with pytest.raises(PermissionError):
            await moderation.prepare(tx, limited, dict(target=target, action="cancel"))
    for action in (
        "skip",
        "reject",
        "resolve_posted",
        "mark_posted",
        "cancel_series",
        "resolve_cancel",
        "retry",
        "resolve_retry",
        "approve",
        "publish_now",
        {},
        None,
    ):
        with pytest.raises(ValueError):
            await moderation.prepare(tx, grant, dict(target=target, action=action))
    for extra in (
        {"target": str(intent)},
        {"episode": "other"},
        {"args": {}},
        {"stop_repeat": True},
    ):
        with pytest.raises(ValueError):
            await moderation.prepare(
                tx, grant, dict(target=target, action="cancel") | extra
            )


@pytest.mark.parametrize("change", ["episode", "permit", "cleanup", "repeat"])
async def test_preview_goes_stale_on_relevant_change(queue, change):
    tx, grant, binds = queue
    intent = await _story(
        queue, "review_required", op="ambiguous", repeat=True, uploaded=True
    )
    pending = await _preview(tx, grant, "resolve_cancel")
    await tx.execute(
        text(
            {
                "episode": "UPDATE post_intents SET entered_state_at=now()+interval '1 second' WHERE id=:id",
                "permit": "UPDATE provider_operations SET state='failed' WHERE intent_id=:id",
                "cleanup": "UPDATE post_intents SET transit_asset_ref=NULL WHERE id=:id",
                "repeat": "UPDATE post_intents SET repeat_every=2 WHERE id=:id",
            }[change]
        ),
        {"id": intent},
    )
    await _apply(tx, grant, pending, "stale")
    assert (
        await tx.scalar(text("SELECT count(*) FROM jobs WHERE workspace_id=:ws"), binds)
        == 0
    )


async def test_missing_lock_rolls_back_decision(queue, monkeypatch):
    tx, grant, binds = queue
    intent = await _story(queue)
    pending = await _preview(tx, grant, "skip")
    ingest = actions.commands.ingest

    async def incomplete(tx, *args, **kwargs):
        result = await ingest(tx, *args, **kwargs)
        await tx.execute(
            text("UPDATE post_locks SET expires_at=NULL WHERE workspace_id=:ws"), binds
        )
        return result

    monkeypatch.setattr(actions.commands, "ingest", incomplete)
    await _apply(tx, grant, pending, "refused")
    assert (
        await tx.scalar(
            text("SELECT state FROM post_intents WHERE id=:id"), {"id": intent}
        )
        == "awaiting_approval"
    )
    assert (
        await tx.scalar(
            text("SELECT count(*) FROM post_locks WHERE workspace_id=:ws"), binds
        )
        == 0
    )


async def test_in_flight_cancel_is_only_a_request_and_never_claims_resolution(queue):
    tx, grant, _ = queue
    intent = await _story(queue, "publishing_ambiguous", op="ambiguous", uploaded=True)
    for action in ("mark_posted", "resolve_posted", "resolve_cancel", "retry"):
        with pytest.raises(ValueError):
            await _preview(tx, grant, action)
    pending = await _preview(tx, grant, "cancel")
    assert "already have posted" in pending["proposal"]["effects"]
    await _apply(tx, grant, pending)
    assert await readers.row(
        tx,
        """
        SELECT i.state,i.cancel_requested,o.state AS permit
          FROM post_intents i JOIN provider_operations o ON o.intent_id=i.id WHERE i.id=:id
    """,
        id=intent,
    ) == dict(state="publishing_ambiguous", cancel_requested=True, permit="ambiguous")
    assert not (await moderation.targets(tx, grant, {"kind": "queue"}))["items"]


async def test_lock_replacement_must_not_accelerate_reuse_unreviewed(queue):
    tx, grant, binds = queue
    await _story(queue)
    pending = await _preview(tx, grant, "skip")
    await tx.execute(
        text("""
        INSERT INTO post_locks(workspace_id,media_item_id,kind,expires_at)
        VALUES (:ws,:item,'skip',now()+interval '365 days')
    """),
        binds,
    )
    await _apply(tx, grant, pending, "stale")
    with pytest.raises(PermissionError):
        await _preview(tx, grant, "skip")


async def test_missing_permit_cannot_turn_uncertain_call_into_manual_report(queue):
    tx, grant, _ = queue
    intent = await _story(queue, "review_required", uploaded=True)
    await tx.execute(
        text("UPDATE post_intents SET publish_step='publish_called' WHERE id=:id"),
        {"id": intent},
    )
    with pytest.raises(ValueError):
        await _preview(tx, grant, "resolve_posted")


async def test_only_end_series_remains_after_cancellation_request(queue):
    tx, grant, _ = queue
    await _story(queue, "awaiting_approval", repeat=True)
    requested = await _preview(tx, grant, "cancel")
    await _apply(tx, grant, requested)
    for action in ("cancel", "reject", "mark_posted", "skip"):
        with pytest.raises(ValueError):
            await _preview(tx, grant, action)
    stopped = await _preview(tx, grant, "cancel_series")
    await _apply(tx, grant, stopped)
    assert not (await moderation.targets(tx, grant, {"kind": "queue"}))["items"]

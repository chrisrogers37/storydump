"""Private owner publication admission on the socket-only fixture.

Run explicitly with --noconftest. All Story setup and assertions are inside
one rolled-back ingress transaction. No queue consumer or provider is used.
"""

import hashlib
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from src.services.target import (
    commands,
    intent_ledger,
    jobs,
    owner_actions,
    owner_admission,
    owner_publication,
    prompts,
    readers,
    source_policy,
    unit_of_work,
)
from tests.owner_reads import actions_postgres, postgres

cluster = postgres.cluster
store = postgres.store
owner = actions_postgres.owner
pytestmark = pytest.mark.asyncio


@pytest.fixture
async def subject(owner):
    access, person = owner
    grant = await actions_postgres.connect(owner, permission="stories:publish")
    ws = grant.workspace_id
    async with access._tenant(person.actor, ws) as tx:
        await owner_actions._bind(tx, grant.ref)
        await unit_of_work.apply_gucs(tx, tenant_id=ws, channel="cli")
        await tx.execute(
            text("UPDATE workspaces SET api_publishing_enabled=true WHERE id=:ws"),
            {"ws": ws},
        )
        source = await tx.scalar(
            text(
                "INSERT INTO media_sources(workspace_id,provider,config)"
                """ VALUES (:ws,'gdrive','{"v": 1}') RETURNING id"""
            ),
            {"ws": ws},
        )
        account = await tx.scalar(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref)"
                " VALUES (:ws,'fixture-account') RETURNING id"
            ),
            {"ws": ws},
        )
        await tx.execute(
            text(
                "INSERT INTO oauth_credentials(workspace_id,provider,ig_account_id,"
                " encrypted_payload,expires_at) VALUES"
                " (:ws,'ig_login',:acct,'fictional-unusable',now()+interval '1 day'),"
                " (:ws,'gdrive',NULL,'fictional-unusable',now()+interval '1 day')"
            ),
            {"ws": ws, "acct": account},
        )
        item = await tx.scalar(
            text(
                "INSERT INTO media_items(workspace_id,source_id,provider_file_ref,"
                " content_hash,media_kind,file_name,mime_type)"
                " VALUES (:ws,:src,'fixture-file','fixture-index','image',"
                " 'fixture.jpg','image/jpeg') RETURNING id"
            ),
            {"ws": ws, "src": source},
        )
        await source_policy.suitability_context(tx, workspace_id=ws)
        args = {
            "account_id": str(account),
            "source_id": str(source),
            "item_id": str(item),
            "account_hash": hashlib.sha256(b"fixture-account").hexdigest(),
            "file_hash": hashlib.sha256(b"fixture-file").hexdigest(),
            "media_sha256": hashlib.sha256(b"fictional reviewed contents").hexdigest(),
            "dry_run": True,
        }
        try:
            yield tx, grant, args
        finally:
            await tx.rollback()


async def _waiting(tx, grant, args):
    intent = str(
        await tx.scalar(
            text(
                "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,"
                " provider_account_ref,approval_mode,schedule_slot_at,origin)"
                " VALUES (:ws,:account_id,:item_id,'fixture-account','manual',"
                " clock_timestamp(),'planned') RETURNING id"
            ),
            {"ws": grant.workspace_id, **args},
        )
    )
    await prompts.prompt_intent(tx, {"id": intent}, bindings=[])
    await intent_ledger.transition(tx, intent, "awaiting_approval")
    return intent


async def _pending(tx, grant, args, *, via="chat"):
    """Supply the immutable proposal normally constructed by owner_actions."""
    proposal = {
        "kind": "approve" if "intent_id" in args else "publish_now",
        "args": args,
        "revision": "fixture-revision",
        "publishing": True,
    }
    ref = await tx.scalar(
        text(
            "INSERT INTO owner_changes(connection_id,user_id,workspace_id,generation,"
            " operation,params,proposal,confirmation,expires_at)"
            " VALUES (:ref,:actor,:ws,:generation,'preview_publish','{}',"
            " CAST(:proposal AS jsonb),:via,statement_timestamp()+interval '5 minutes')"
            " RETURNING id"
        ),
        {
            "ref": grant.ref,
            "actor": grant.user_id,
            "ws": grant.workspace_id,
            "generation": grant.generation,
            "proposal": json.dumps(proposal),
            "via": via,
        },
    )
    return await owner_actions._change(tx, grant, str(ref), lock=True)


async def _counts(tx, grant):
    return (
        await tx.execute(
            text(
                "SELECT (SELECT count(*) FROM post_intents WHERE workspace_id=:ws),"
                " (SELECT count(*) FROM jobs WHERE workspace_id=:ws),"
                " (SELECT count(*) FROM command_dedup WHERE principal=:principal),"
                " (SELECT count(*) FROM channel_outbox WHERE workspace_id=:ws),"
                " (SELECT count(*) FROM daily_post_counts WHERE workspace_id=:ws)"
            ),
            {
                "ws": grant.workspace_id,
                "principal": f"owner:{grant.client.audience}:{grant.ref}",
            },
        )
    ).one()


@pytest.mark.parametrize("waiting,via", [(False, "chat"), (True, "browser")])
async def test_exact_review_admits_one_human_approval(subject, waiting, via):
    tx, grant, args = subject
    if waiting:
        args["intent_id"] = await _waiting(tx, grant, args)
    review = await _pending(tx, grant, args, via=via)
    before = await tx.scalar(text("SELECT clock_timestamp()"))
    result = await owner_admission.admit(tx, grant, review, via)
    intent = result.data["intent_id"]
    assert result.outcome == "enqueued"
    assert await _counts(tx, grant) == (1, 1, 1, 0, 0)
    story = await readers.row(
        tx,
        "SELECT i.*,j.payload,j.serialization_key,j.state AS job_state"
        " FROM post_intents i JOIN jobs j ON j.workspace_id=i.workspace_id"
        " AND j.payload->>'intent_id'=i.id::text WHERE i.id=:id AND i.workspace_id=:ws",
        id=intent,
        ws=grant.workspace_id,
    )
    assert story["state"] == "approved" and story["origin"] == "planned"
    assert story["owner_publication"] and story["approval_rule"] is None
    assert story["repeat_unit"] is None and story["cap_consumed_on"] is None
    assert story["job_state"] == "ready"
    assert story["payload"] == {
        "v": 1,
        "intent_id": intent,
        "dry_run": True,
        "publication_protocol": 1,
    }
    assert story["serialization_key"] == "ig:fixture-account"
    if waiting:
        assert intent == args["intent_id"]
    else:
        assert story["schedule_slot_at"] >= before
        assert str(story["scheduled_by_user_id"]) == grant.user_id
    transitions = await readers.rows(
        tx,
        "SELECT from_state,to_state FROM audit_events WHERE workspace_id=:ws"
        " AND entity_id=:id AND actor_kind='user' AND actor_user_id=:actor AND channel='cli'",
        ws=grant.workspace_id,
        id=intent,
        actor=grant.user_id,
    )
    assert {(e["from_state"], e["to_state"]) for e in transitions} == {
        ("scheduled", "prompt_pending"),
        ("prompt_pending", "awaiting_approval"),
        ("awaiting_approval", "approved"),
        *([] if waiting else [(None, "scheduled")]),
    }
    await owner_actions._settle(tx, review, "verified", via, "a" * 64)
    with pytest.raises(PermissionError):
        await owner_admission.admit(tx, grant, review, via)
    assert await _counts(tx, grant) == (1, 1, 1, 0, 0)


async def test_service_rejects_wrong_scope_altered_review_and_wrong_surface(subject):
    tx, grant, args = subject
    review = await _pending(tx, grant, args, via="browser")
    forged = review | {
        "proposal": review["proposal"] | {"args": args | {"dry_run": False}}
    }
    limited = replace(grant, scopes=grant.scopes - {"stories:publish"})
    for principal, row, via in [
        (limited, review, "browser"),
        (grant, forged, "browser"),
        (grant, review, "chat"),
    ]:
        with pytest.raises(PermissionError):
            await owner_admission.admit(tx, principal, row, via)
    assert await _counts(tx, grant) == (0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE workspaces SET is_paused=true WHERE id=:ws",
        "UPDATE workspaces SET api_publishing_enabled=false WHERE id=:ws",
        "UPDATE workspaces SET dry_run_mode=false WHERE id=:ws",
        "UPDATE media_items SET link_url='https://example.invalid/' WHERE workspace_id=:ws",
        "UPDATE media_items SET provider_file_ref='another-file' WHERE workspace_id=:ws",
        "UPDATE ig_accounts SET provider_account_ref='another-account' WHERE workspace_id=:ws",
        "UPDATE media_items SET state='missing' WHERE workspace_id=:ws",
        "UPDATE media_items SET media_kind='video' WHERE workspace_id=:ws",
    ],
)
async def test_changed_subject_rolls_back_the_whole_plan(subject, change):
    tx, grant, args = subject
    review = await _pending(tx, grant, args)
    await tx.execute(text(change), {"ws": grant.workspace_id})
    with pytest.raises(commands.CommandRefused):
        async with tx.begin_nested():
            await owner_admission.admit(tx, grant, review, "chat")
    assert await _counts(tx, grant) == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("change", ["live", "repeat", "uncertain", "cancel"])
async def test_no_second_plan_repeat_or_uncertain_retry(subject, change):
    tx, grant, args = subject
    intent = await _waiting(tx, grant, args)
    if change != "live":
        args["intent_id"] = intent
        mutation = {
            "repeat": "repeat_unit='day', repeat_every=1, repeat_at='10:00'",
            "uncertain": "publish_step='publish_called'",
            "cancel": "cancel_requested=true",
        }[change]
        await tx.execute(
            text(f"UPDATE post_intents SET {mutation} WHERE id=:id"), {"id": intent}
        )
    review = await _pending(tx, grant, args)
    with pytest.raises(commands.CommandRefused):
        async with tx.begin_nested():
            await owner_admission.admit(tx, grant, review, "chat")
    assert await _counts(tx, grant) == (1, 0, 0, 0, 0)
    assert (
        await tx.scalar(
            text("SELECT state FROM post_intents WHERE id=:id"), {"id": intent}
        )
        == "awaiting_approval"
    )


@pytest.mark.parametrize("fault", ["job", "binding"])
async def test_missing_evidence_after_approval_rolls_back_every_write(
    subject, monkeypatch, fault
):
    tx, grant, args = subject
    review = await _pending(tx, grant, args)
    if fault == "job":
        monkeypatch.setattr(jobs, "mint_publish_job", AsyncMock(return_value=None))
    else:
        monkeypatch.setattr(
            owner_publication,
            "bind_publication",
            AsyncMock(side_effect=owner_publication.PublicationChanged("changed")),
        )
    with pytest.raises(commands.CommandRefused):
        async with tx.begin_nested():
            await owner_admission.admit(tx, grant, review, "chat")
    assert await _counts(tx, grant) == (0, 0, 0, 0, 0)


async def test_generic_command_cannot_request_immediate_publication(subject):
    tx, grant, args = subject
    forged = commands.Command(
        kind="schedule_item",
        workspace_id=grant.workspace_id,
        actor_user_id=grant.user_id,
        channel="web",
        args={
            "ig_account_id": args["account_id"],
            "media_item_id": args["item_id"],
            "immediate": True,
            "publish_now": True,
            "proposal": args,
        },
    )
    with pytest.raises(commands.CommandRefused):
        await commands.execute(tx, forged)
    with pytest.raises(commands.UnknownCommand):
        await commands.execute(tx, replace(forged, kind="publish_now"))
    assert await _counts(tx, grant) == (0, 0, 0, 0, 0)

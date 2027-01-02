"""Approve one reviewed Story in the caller's owner decision savepoint.

owner_actions holds the connection, membership, workspace and exact pending
change. It has just reproduced the proposal under the source locks. No public
command creates and approves a Story in one call. The only job producer here
is the ordinary approve command, with its media, role and audit checks.
"""

import hashlib
import json
import re

from sqlalchemy import text

from src.services.target import (
    commands,
    command_executors,
    intent_ledger,
    owner_publication,
    prompts,
    readers,
)

_SUBJECT = {
    "account_id",
    "item_id",
    "source_id",
    "account_hash",
    "file_hash",
    "media_sha256",
    "dry_run",
}


async def _reviewed(tx, grant, row, via):
    """Require the exact immutable review, even at this private boundary."""
    if (
        "stories:publish" not in grant.scopes
        or via not in ("chat", "browser")
        or (via == "chat" and "changes:confirm" not in grant.scopes)
        or row["operation"] != "preview_publish"
        or row["state"] != "pending"
    ):
        raise PermissionError
    pending = await readers.row(
        tx,
        "SELECT d.proposal FROM public.owner_changes d"
        " JOIN public.owner_read_connections c ON c.id=d.connection_id"
        " WHERE d.id=:id AND d.connection_id=:ref AND d.user_id=:actor AND d.workspace_id=:ws"
        " AND d.operation='preview_publish' AND d.state='pending' AND d.expires_at>clock_timestamp()"
        " AND (:via='browser' OR d.confirmation='chat')"
        " AND d.generation=:generation AND c.generation=d.generation"
        " AND c.revoked_at IS NULL AND c.access_until>clock_timestamp()"
        " AND 'stories:publish'=ANY(c.scopes) FOR UPDATE OF d",
        id=row["id"],
        ref=grant.ref,
        actor=grant.user_id,
        ws=grant.workspace_id,
        via=via,
        generation=grant.generation,
    )
    if not pending or json.dumps(pending["proposal"], sort_keys=True) != json.dumps(
        row["proposal"], sort_keys=True
    ):
        raise PermissionError
    proposal = pending["proposal"]
    kind, args = proposal["kind"], proposal["args"]
    if (
        kind not in ("publish_now", "approve")
        or set(args)
        != (_SUBJECT if kind == "publish_now" else _SUBJECT | {"intent_id"})
        or type(args["dry_run"]) is not bool
        or not isinstance(args["media_sha256"], str)
        or not re.fullmatch("[a-f0-9]{64}", args["media_sha256"])
    ):
        raise commands.CommandRefused("invalid_args")
    return proposal


async def _plan_now(tx, grant, args):
    """Use the existing planned birth and both ordinary ledger transitions.

    The owner review is the prompt. No Telegram request for a second
    decision, auto-approval rule or timer survives this transaction. The
    pipeline still owns quota and account serialization at the publish flip.
    """
    await commands.authorize(
        tx,
        "schedule_item",
        workspace_id=grant.workspace_id,
        actor_user_id=grant.user_id,
    )
    plan = await command_executors._plan_item(
        tx,
        commands.Command(
            kind="schedule_item",
            workspace_id=grant.workspace_id,
            actor_user_id=grant.user_id,
            channel="cli",
            args={
                "ig_account_id": args["account_id"],
                "media_item_id": args["item_id"],
            },
        ),
        immediate=True,
    )
    intent = plan.data["intent_id"]
    try:
        await prompts.prompt_intent(tx, {"id": intent}, bindings=[])
        await intent_ledger.transition(tx, intent, "awaiting_approval")
    except intent_ledger.IntentTransitionRefused as exc:
        raise commands.CommandRefused("illegal_transition") from exc
    return intent


async def _subject(tx, ws, intent, args):
    """Recover the two provider references without storing them in the review."""
    refs = await readers.row(
        tx,
        "SELECT a.provider_account_ref, m.provider_file_ref FROM post_intents i"
        " JOIN workspaces w ON w.id=i.workspace_id"
        " JOIN ig_accounts a ON a.workspace_id=i.workspace_id AND a.id=i.ig_account_id"
        " JOIN media_items m ON m.workspace_id=i.workspace_id AND m.id=i.media_item_id"
        " JOIN media_sources s ON s.workspace_id=m.workspace_id AND s.id=m.source_id"
        " WHERE i.workspace_id=:ws AND i.id=:intent AND a.id=:acct AND m.id=:item AND s.id=:src"
        " AND i.provider_account_ref=a.provider_account_ref AND m.media_kind='image'"
        " AND s.provider='gdrive' AND i.repeat_unit IS NULL AND NOT i.cancel_requested"
        " AND i.state='awaiting_approval' AND i.schedule_slot_at<=clock_timestamp()"
        " AND i.publish_step='none' AND i.transit_asset_ref IS NULL AND i.ig_container_id IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM provider_operations o"
        "                 WHERE o.workspace_id=i.workspace_id AND o.intent_id=i.id)"
        " AND w.state='active' AND NOT w.is_paused AND w.dry_run_mode=:dry"
        " FOR UPDATE OF m,i",
        ws=ws,
        intent=intent,
        acct=args["account_id"],
        item=args["item_id"],
        src=args["source_id"],
        dry=args["dry_run"],
    )
    if (
        not refs
        or hashlib.sha256(refs["provider_account_ref"].encode()).hexdigest()
        != args["account_hash"]
        or hashlib.sha256(refs["provider_file_ref"].encode()).hexdigest()
        != args["file_hash"]
    ):
        raise commands.CommandRefused("media_unsuitable")
    return refs


async def admit(tx, grant, row, via) -> commands.CommandResult:
    """Return only an approved, pinned Story with one verified, ready job."""
    proposal = await _reviewed(tx, grant, row, via)
    args = proposal["args"]
    ws = grant.workspace_id
    intent = (
        await _plan_now(tx, grant, args)
        if proposal["kind"] == "publish_now"
        else args["intent_id"]
    )
    refs = await _subject(tx, ws, intent, args)
    result = await commands.ingest(
        tx,
        commands.Command(
            kind="approve",
            workspace_id=ws,
            actor_user_id=grant.user_id,
            channel="cli",
            args={"intent_id": intent},
        ),
        external_ref=str(row["id"]),
        principal=f"owner:{grant.client.audience}:{grant.ref}",
        payload=proposal,
    )
    if (
        result.outcome != "enqueued"
        or result.after_commit is not None
        or result.data.get("intent_id") != intent
        or result.data.get("state") != "approved"
        or result.data.get("job") != "publish_pipeline"
        or result.data.get("dry_run") is not args["dry_run"]
        or result.data.get("paused") is not False
    ):
        raise commands.CommandRefused("illegal_transition")
    try:
        await owner_publication.bind_publication(
            tx,
            workspace_id=ws,
            intent_id=intent,
            account_id=args["account_id"],
            item_id=args["item_id"],
            source_id=args["source_id"],
            media_sha256=args["media_sha256"],
            dry_run=args["dry_run"],
            **refs,
        )
    except owner_publication.PublicationChanged as exc:
        raise commands.CommandRefused("media_unsuitable") from exc
    # The ordinary approval minted this job before we could bind its
    # intent. Mark it inside the same transaction. The insert trigger covers
    # later retries from every command surface, including older binaries.
    await tx.execute(
        text(
            "UPDATE jobs SET payload=payload||jsonb_build_object('publication_protocol',1)"
            " WHERE workspace_id=:ws AND kind='publish_pipeline' AND state='ready' AND payload->>'intent_id'=:intent"
        ),
        {"ws": ws, "intent": intent},
    )
    if not await tx.scalar(
        text(
            "SELECT count(*)=1 AND bool_and(state='ready' AND NOT cancel_requested"
            " AND attempts=0 AND serialization_key=:key"
            " AND payload=CAST(:payload AS jsonb)) FROM jobs"
            " WHERE workspace_id=:ws AND kind='publish_pipeline' AND payload->>'intent_id'=:intent"
            " AND (state='ready' OR state='leased')"
        ),
        {
            "ws": ws,
            "intent": intent,
            "key": f"ig:{refs['provider_account_ref']}",
            "payload": json.dumps(
                {
                    "v": 1,
                    "intent_id": intent,
                    "dry_run": args["dry_run"],
                    "publication_protocol": 1,
                }
            ),
        },
    ):
        raise commands.CommandRefused("illegal_transition")
    return result

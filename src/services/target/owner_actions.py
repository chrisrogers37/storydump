"""One immutable proposal, one authorized decision and one durable receipt.

A preview cannot admit a command. Only the transaction holding the original
connection and pending decision can execute, and it must reproduce the exact
review from current locked state before crossing the command port.
"""

from __future__ import annotations

import json
import time
from datetime import UTC
from uuid import UUID

from sqlalchemy import text

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    audit,
    commands,
    owner_change_contract as changes,
    owner_connections as connections,
    owner_inspection,
    owner_admission,
    owner_publish_review,
    owner_proposals as proposals,
    owner_reads as reads,
    readers,
    sessions,
    unit_of_work,
)
from src.services.target.owner_oauth import TimedReply

_SCOPES = {
    op.name: op.scope
    for op in reads.MANAGEMENT_CATALOG
    if op.name.startswith("preview_")
}
_KINDS = {
    "preview_publish": {"approve", "publish_now"},
    "preview_workspace": {"rename_workspace"},
    "preview_destination": {"create_destination"},
    "preview_team": {"invite_member", "revoke_invitation", "remove_member"},
    "preview_mix": {"mix_change"},
    "preview_source": {"set_source_approval", "sync_now", "source_policy_change"},
    "preview_item": {
        "set_item_link",
        "set_item_auto_approve",
        "set_item_not_before",
        "allow_item",
    },
    "preview_settings": {
        "settings_change",
        "account_settings_change",
        "pause_workspace",
        "resume_workspace",
    },
    "preview_reschedule": {"reschedule_item"},
    "preview_plan": {"schedule_item", "reschedule_item"},
    "preview_story": {"skip", "reject", "cancel", "mark_posted", "resolve_review"},
}
_DISPLAY = {"target": 112, "before": 200, "after": 200, "effects": 500}


def _reference(value):
    if not isinstance(value, str) or str(UUID(value, version=4)) != value:
        raise ValueError
    return value


def _require(grant, *scopes):
    if (
        grant.contract != "sd6"
        or not reads.can_manage(grant.scopes)
        or not grant.scopes.issuperset(scopes)
    ):
        raise PermissionError


def _origin(grant):
    return sessions.Session(grant.session_id, grant.user_id)


async def _bind(tx, ref):
    if not await tx.scalar(
        text(
            "SELECT row_security_active('public.owner_changes')"
            " AND row_security_active('public.users')"
            " AND row_security_active('public.workspace_invitations')"
            " AND row_security_active('public.service_tokens')"
            " AND row_security_active('public.ig_accounts')"
            " AND row_security_active('public.daily_post_counts')"
            " AND row_security_active('public.media_sources')"
            " AND row_security_active('public.media_items')"
            " AND row_security_active('public.audit_events')"
            " AND row_security_active('public.jobs')"
            " AND row_security_active('public.provider_operations')"
            " AND row_security_active('public.post_intents')"
            " AND row_security_active('public.post_locks')"
            " AND row_security_active('public.oauth_credentials')"
            " AND row_security_active('public.media_source_destinations')"
            " AND row_security_active('public.category_post_case_mix')"
            " AND row_security_active('public.instagram_media_assets')"
            " AND row_security_active('public.instagram_media_index')"
            " AND row_security_active('public.instagram_item_tombstones')"
            " AND row_security_active('public.instagram_intent_provenance')"
            " AND row_security_active('public.instagram_source_policies')"
            " AND row_security_active('public.instagram_past_posts_generations')"
        )
    ):
        raise PermissionError
    await tx.execute(
        text("SELECT set_config('app.owner_connection_id',:ref,true)"),
        {"ref": _reference(ref)},
    )


async def _connection(tx, actor, ws, ref, *, lock=False):
    row = await readers.row(
        tx,
        "SELECT c.*, p.epoch=c.epoch AS current_epoch FROM public.owner_read_connections c"
        " JOIN public.owner_read_people p ON p.user_id=c.user_id"
        " JOIN users u ON u.id=c.user_id AND u.state='active'"
        " WHERE c.id=:ref AND c.workspace_id=:ws AND c.user_id=:u AND c.approved_at IS NOT NULL"
        + (" FOR SHARE OF c" if lock else ""),
        ref=ref,
        ws=ws,
        u=actor.user_id,
    )
    if not row or connections._decode_registration(row).get("contract") != "sd6":
        raise PermissionError
    return row


async def _deadline(access, tx, row, grant, *, browser=None):
    _require(grant)
    if (
        row["revoked_at"]
        or not row.get("current_epoch", True)
        or connections._selection(row) != grant
        or not access._allowed(grant.client, grant.scopes)
    ):
        raise PermissionError
    expires = min(
        row["access_until"],
        row["expires_at"],
        await connections._check_time(tx, _origin(grant)),
    )
    if browser and browser != _origin(grant):
        expires = min(expires, await connections._check_time(tx, browser))
    handoff = await access.check_window(tx, row, issuing=False, expires=expires)
    return expires, handoff


async def _change(tx, grant, ref, *, lock=False):
    args = {"id": ref, "connection": grant.ref}
    sql = (
        "SELECT * FROM public.owner_changes WHERE id=:id AND connection_id=:connection"
    )
    # Only pending rows pass the restrictive UPDATE policy. The connection
    # lock already serializes decisions, including a loser reading the winner.
    if lock:
        pending = await readers.row(tx, sql + " FOR UPDATE", **args)
        if pending:
            return pending
    row = await readers.row(tx, sql, **args)
    if not row:
        raise LookupError
    if lock and row["state"] == "pending":
        raise PermissionError
    return row


async def _member_revision(tx, actor, workspace_id):
    # On writes and browser review, _member already holds the membership row
    # through commit. Status reads it in the same snapshot as authorization.
    changed = await tx.scalar(
        text(
            "SELECT updated_at FROM workspace_members"
            " WHERE user_id=:u AND workspace_id=:ws AND role='owner'"
        ),
        {"u": actor.user_id, "ws": workspace_id},
    )
    if not changed:
        raise PermissionError
    return changed.astimezone(UTC).isoformat()


def _state(row, grant, now, member_revision):
    state = row["state"]
    if state == "pending":
        if now >= row["expires_at"]:
            state = "expired"
        elif (
            grant is None
            or row["generation"] != grant.generation
            or row["proposal"].get("member_revision") != member_revision
        ):
            state = "stale"
    return state


def _review(row, grant, now, member_revision):
    proposal = row["proposal"]
    expires = row["expires_at"].astimezone(UTC)
    state = _state(row, grant, now, member_revision)
    if state == "verified":
        if row["operation"] == "preview_publish":
            state = "queued"
        elif proposal["kind"] == "sync_now" or proposal.get("cancel_request"):
            state = "requested"
    return {
        **(
            {"review_url": owner_inspection.REVIEW_PAGE + row["review_ref"]}
            if state == "queued"
            else {}
        ),
        "change_ref": str(row["id"]),
        "operation": row["operation"],
        "state": state,
        "confirmation": row["confirmation"],
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
        "publishing": proposal["publishing"],
        **{k: proposal[k] for k in _DISPLAY},
    }


def _permission(grant, operation, proposal):
    _require(grant, _SCOPES[operation])
    if proposal["publishing"] and operation != "preview_publish":
        _require(grant, "publishing:control")


def _json(data):
    # In particular, false and 0 must never denote the same reviewed value.
    return json.dumps(data, sort_keys=True, allow_nan=False)


async def _preview(tx, grant, name, params, expires, member_revision):
    proposal = await proposals.prepare(tx, grant, name, params)
    _permission(grant, name, proposal)
    limits = _DISPLAY
    if name == "preview_team":
        limits = limits | {"target": 254}
    elif name == "preview_mix":
        limits = limits | {"before": changes.MIX_DISPLAY, "after": changes.MIX_DISPLAY}
    if (
        proposal["kind"] not in _KINDS[name]
        or type(proposal["publishing"]) is not bool
        or not proposal["revision"]
        or any(
            not isinstance(proposal[k], str)
            or not 0 < len(proposal[k]) <= limit
            or not proposal[k].isprintable()
            for k, limit in limits.items()
        )
    ):
        raise ValueError
    return await readers.row(
        tx,
        "INSERT INTO public.owner_changes"
        " (connection_id,user_id,workspace_id,generation,operation,params,proposal,confirmation,expires_at)"
        " VALUES (:ref,:u,:ws,:gen,:op,CAST(:params AS jsonb),CAST(:proposal AS jsonb),:mode,"
        " least(:expires,statement_timestamp()+interval '10 minutes')) RETURNING *",
        ref=grant.ref,
        u=grant.user_id,
        ws=grant.workspace_id,
        gen=grant.generation,
        op=name,
        params=_json(params),
        proposal=_json(proposal | {"member_revision": member_revision}),
        mode="chat"
        if "changes:confirm" in grant.scopes
        and (name != "preview_publish" or "stories:review-media" in grant.scopes)
        else "browser",
        expires=expires,
    )


async def _ingest(tx, grant, row, via):
    proposal = row["proposal"]
    change_ref = str(row["id"])
    # The existing command port admits delegated clients on the CLI channel.
    # Pin the transport on the principal and audit even for browser decisions.
    await unit_of_work.apply_gucs(tx, tenant_id=grant.workspace_id, channel="cli")
    if row["operation"] == "preview_publish":
        result = await owner_admission.admit(tx, grant, row, via)
    elif proposal["kind"] in {
        "mix_change",
        "source_policy_change",
        "create_destination",
    }:
        from src.services.target import (
            owner_destination,
            owner_mix,
            owner_source_policy,
        )

        resource = {
            "mix_change": owner_mix,
            "source_policy_change": owner_source_policy,
            "create_destination": owner_destination,
        }[proposal["kind"]]
        result = await resource.apply(tx, grant, proposal)
        if result.outcome != "executed" or result.after_commit is not None:
            raise commands.CommandRefused("invalid_args")
    else:
        command = commands.Command(
            kind=proposal["kind"],
            workspace_id=grant.workspace_id,
            actor_user_id=grant.user_id,
            channel="cli",
            args=proposal["args"],
        )
        result = await commands.ingest(
            tx,
            command,
            external_ref=change_ref,
            principal=f"owner:{grant.client.audience}:{grant.ref}",
            payload=proposal,
        )
        if (
            (
                result.outcome != "executed"
                and not (
                    proposal["kind"] == "sync_now" and result.outcome == "enqueued"
                )
            )
            or (result.after_commit is not None and proposal["kind"] != "invite_member")
            or not await proposals.verify_result(
                tx, grant, row["operation"], proposal, result
            )
        ):
            raise commands.CommandRefused("invalid_args")
    story = result.data.get("intent_id")
    await audit.record(
        tx,
        workspace_id=grant.workspace_id,
        entity_kind="post_intent" if story else "workspace",
        entity_id_sql="CAST(:entity AS uuid)",
        entity=story or grant.workspace_id,
        from_state=None,
        to_state=None,
        detail={
            "v": 1,
            "event": "owner_command",
            "kind": proposal["kind"],
            "change_ref": change_ref,
            "audience": grant.client.audience,
            "confirmation": via,
        },
    )

    if row["operation"] == "preview_publish":
        return owner_inspection.review_link(grant.workspace_ref, story).split("#")[
            1
        ], None
    if proposal["kind"] == "invite_member":
        return None, (result.data["invitation_id"], result.after_commit)
    return None, None


async def _settle(tx, row, state, via, review_ref=None):
    updated = await readers.row(
        tx,
        "UPDATE public.owner_changes SET state=:state,decided_via=:via,decided_at=statement_timestamp(),review_ref=:review_ref"
        " WHERE id=:id AND state='pending'"
        " AND (:state <> 'verified' OR expires_at>statement_timestamp()) RETURNING *",
        id=row["id"],
        state=state,
        via=via,
        review_ref=review_ref,
    )
    if not updated:
        if state == "verified":
            raise _Expired
        raise PermissionError
    return updated


async def _decide(tx, grant, ref, decision, via, member_revision, review_code=None):
    row = await _change(tx, grant, ref, lock=True)
    name = row["operation"]
    _permission(grant, name, row["proposal"])
    if decision == "apply" and via == "chat":
        _require(grant, "changes:confirm")
        if row["confirmation"] != "chat":
            raise PermissionError
    if decision == "apply" and name == "preview_publish":
        if via == "chat":
            _require(grant, "stories:review-media")
        if not review_code or review_code != row["params"]["proof"]:
            raise PermissionError
    elif review_code is not None:
        raise ValueError
    if row["state"] != "pending":
        return row
    state = _state(
        row, grant, await tx.scalar(text("SELECT clock_timestamp()")), member_revision
    )
    if state != "pending":
        return await _settle(tx, row, state, via)
    if decision == "decline":
        return await _settle(tx, row, "declined", via)

    try:
        fresh = await proposals.prepare(tx, grant, name, row["params"])
    except (ValueError, PermissionError):
        fresh = None
    if (
        not fresh
        or fresh["kind"] not in _KINDS[name]
        or _json(fresh | {"member_revision": member_revision}) != _json(row["proposal"])
    ):
        return await _settle(tx, row, "stale", via)
    try:
        # A business refusal, failed verification or expired clock must roll
        # back admission and all its effects before the receipt is finalized.
        async with tx.begin_nested():
            if row["expires_at"] <= await tx.scalar(text("SELECT clock_timestamp()")):
                raise _Expired
            ref, mail = await _ingest(tx, grant, row, via)
            settled = await _settle(tx, row, "verified", via, ref)
            if mail:
                settled["_dispatch"] = mail
            return settled
    except commands.CommandRefused:
        return await _settle(tx, row, "refused", via)
    except _Expired:
        return await _settle(tx, row, "expired", via)


class _Expired(Exception):
    pass


async def _write(
    access,
    actor,
    ws,
    ref,
    *,
    grant=None,
    preview=None,
    params=None,
    change_ref=None,
    decision=None,
    review_code=None,
):
    via = "chat" if grant else "browser"
    async with access._tenant(actor, ws) as tx:
        await _bind(tx, ref)
        tx.info["past_posts_capability"] = access.past_posts_capability
        # The first reads select a lock path only. Never authorize from them.
        if grant is None:
            grant = connections._selection(await _connection(tx, actor, ws, ref))
        origin = _origin(grant)
        for session in sorted({actor, origin}, key=lambda s: s.id):
            await connections._lock_session(tx, session)
        if await connections._lock_epoch(tx, origin, create=False) != grant.epoch:
            raise PermissionError
        if preview:
            await proposals.lock_source(tx, grant, preview, params)
        elif decision == "apply":
            route = await _change(tx, grant, change_ref)
            if route["state"] == "pending":
                await proposals.lock_source(
                    tx, grant, route["operation"], route["params"]
                )
        # Take UPDATE directly. _locked's membership gate takes SHARE, which
        # two concurrent writers must never both have to upgrade.
        await tx.execute(
            text("SELECT id FROM workspaces WHERE id=:ws FOR UPDATE"), {"ws": ws}
        )
        locked = await access._locked(tx, origin, ws, ref, floor="owner")
        if not locked:
            raise PermissionError
        expires, _ = await _deadline(access, tx, locked, grant, browser=actor)
        revision = await _member_revision(tx, actor, ws)
        if preview:
            row = await _preview(tx, grant, preview, params, expires, revision)
        else:
            row = await _decide(
                tx, grant, change_ref, decision, via, revision, review_code
            )
        now = await tx.scalar(text("SELECT clock_timestamp()"))
        _, handoff = await _deadline(access, tx, locked, grant, browser=actor)
    if dispatch := row.pop("_dispatch", None):
        from src.services.target import owner_team

        await owner_team.dispatch(access, actor, ws, *dispatch)
    connections.require_handoff(handoff)
    reply = _review(row, grant, now, revision)
    return TimedReply(reply, handoff) if via == "browser" else reply


async def perform(access, grant, name: str, params: dict) -> dict:
    """Grant already resolved by the adapter. Delivery also needs access.finish."""
    _require(grant)
    actor = _origin(grant)
    ws, ref = grant.workspace_id, grant.ref
    try:
        if name in _SCOPES:
            _require(grant, _SCOPES[name])
            if name == "preview_publish":
                params = await owner_publish_review.prepare(access, grant, params)
            return await _write(
                access, actor, ws, ref, grant=grant, preview=name, params=params
            )
        if name not in ("change_targets", "team_status"):
            if name not in ("apply_change", "decline_change", "change_status"):
                raise ValueError
            if set(params) != {"change_ref"} and not (
                name == "apply_change"
                and set(params) == {"change_ref", "review_code"}
                and params["review_code"]
            ):
                raise ValueError
            change_ref = _reference(params["change_ref"])
            if name != "change_status":
                if name == "apply_change":
                    _require(grant, "changes:confirm")
                return await _write(
                    access,
                    actor,
                    ws,
                    ref,
                    grant=grant,
                    change_ref=change_ref,
                    decision="apply" if name == "apply_change" else "decline",
                    review_code=params.get("review_code"),
                )
        async with access.tenant(grant) as tx:
            await _bind(tx, ref)
            await reads.active_workspace_for(tx, ws, grant.user_id, "owner")
            await _deadline(access, tx, await _connection(tx, actor, ws, ref), grant)
            if name == "team_status":
                from src.services.target import owner_team

                return await owner_team.status(tx, grant, params)
            if name == "change_targets":
                return await proposals.targets(tx, grant, params)
            row = await _change(tx, grant, change_ref)
            _permission(grant, row["operation"], row["proposal"])
            revision = await _member_revision(tx, actor, ws)
            return _review(
                row, grant, await tx.scalar(text("SELECT clock_timestamp()")), revision
            )
    except TenantResolutionError as exc:
        raise PermissionError from exc


async def browser_decide(
    access,
    actor,
    workspace_id: str,
    connection_ref: str,
    change_ref: str,
    decision: str,
    review_code: str | None = None,
) -> TimedReply:
    if decision not in ("apply", "decline"):
        raise ValueError
    try:
        return await _write(
            access,
            actor,
            workspace_id,
            connection_ref,
            change_ref=_reference(change_ref),
            decision=decision,
            review_code=review_code,
        )
    except TenantResolutionError as exc:
        raise PermissionError from exc


async def browser_list(
    access, actor, workspace_id: str, connection_ref: str, change_ref: str | None = None
) -> TimedReply:
    """Personal history survives withdrawal until the connection is erased."""
    try:
        async with access._tenant(actor, workspace_id) as tx:
            await _bind(tx, connection_ref)
            await connections._lock_person(tx, actor)
            await connections._member(tx, actor, workspace_id, "owner")
            revision = await _member_revision(tx, actor, workspace_id)
            connection = await _connection(
                tx, actor, workspace_id, connection_ref, lock=True
            )
            items = await readers.rows(
                tx,
                "SELECT * FROM public.owner_changes WHERE connection_id=:ref"
                " AND (CAST(:change AS uuid) IS NULL OR id=:change)"
                " ORDER BY created_at DESC,id DESC LIMIT 20",
                ref=connection_ref,
                change=None if change_ref is None else _reference(change_ref),
            )
            grant = connections._selection(connection)
            try:
                _, handoff = await _deadline(
                    access, tx, connection, grant, browser=actor
                )
            except (PermissionError, TenantResolutionError):
                grant = handoff = None
            started = time.monotonic()
            expires = await connections._check_time(tx, actor)
            now = await tx.scalar(text("SELECT clock_timestamp()"))
        deadline = started + (expires - now).total_seconds()
        if handoff is not None:
            deadline = min(deadline, handoff)
        connections.require_handoff(deadline)
        return TimedReply(
            {"changes": [_review(row, grant, now, revision) for row in items]}, deadline
        )
    except TenantResolutionError as exc:
        raise PermissionError from exc

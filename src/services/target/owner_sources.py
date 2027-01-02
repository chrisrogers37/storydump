"""Reviewed changes to a single connected source. No provider calls."""

from src.services.target import (
    category_mix,
    owner_targets,
    readers,
    source_policy,
    source_state,
    vocabulary,
    workspaces,
)
from src.services.target.owner_inspection import utc_slot
from src.services.target.owner_proposals import _revision

_ACTIVE = f"""
      FROM media_sources s
      JOIN oauth_credentials drive ON drive.workspace_id=s.workspace_id
       AND drive.provider='gdrive' AND drive.state='active'
      JOIN workspaces w ON w.id=s.workspace_id
      {category_mix._CURRENT_MIX_JOIN}
     WHERE s.workspace_id=:ws AND s.provider='gdrive' AND s.state='active'
       AND {workspaces.CONNECTED_SQL}
"""
_REF = owner_targets._reference(
    "s.id,s.updated_at,w.updated_at,drive.id,drive.updated_at,x.id,x.updated_at"
)
_SOURCES = (
    f"""
    SELECT {_REF} AS target, s.id, s.created_at, s.last_sync_success_at,
           s.approval_mode, w.approval_mode AS workspace_mode,
           w.is_paused, w.dry_run_mode, w.api_publishing_enabled, x.ratio
"""
    + _ACTIVE
)
_TARGETS = {
    "sources": (_SOURCES, _REF, "s.created_at,s.id", "s,drive", {"sources:change"})
}


def _rule(source, value):
    if value is None:
        return f"Approval = {source['workspace_mode']} (inherited from workspace)"
    return f"Approval = {value} (source override)"


def _describe(source):
    last = source["last_sync_success_at"]
    sync = (
        "Last successful sync " + utc_slot(last) if last else "No successful sync yet"
    )
    mix = "off" if source["ratio"] == 0 else "on"
    return dict(
        target=source["target"],
        label=f"Drive {workspaces.source_code(source['id'])} added {utc_slot(source['created_at'])}",
        summary=f"{_rule(source, source['approval_mode'])}. Posting mix {mix}. {sync}.",
    )


async def targets(tx, grant, params):
    return await owner_targets.targets(
        tx, grant, params, registry=_TARGETS, describe=_describe
    )


async def _sync_jobs(tx, ws, sid):
    # The port coalesces by serialization key alone. Require a real carrier
    # for this source, including only chunks for the current Drive walk.
    return await readers.rows(
        tx,
        """
        SELECT j.id::text AS id, j.updated_at, j.state,
               j.kind='sync_media_source' AND j.payload->>'reason'='demand' AS demand
          FROM jobs j JOIN media_sources s ON s.workspace_id=j.workspace_id
           AND j.payload->>'source_id'=s.id::text
         WHERE j.workspace_id=:ws AND s.id=:sid AND j.serialization_key=:key
           AND j.state IN ('ready','leased') AND NOT j.cancel_requested
           AND (j.deadline_at IS NULL OR j.deadline_at>clock_timestamp())
           AND (j.kind='sync_media_source' OR (j.kind='first_ingest_chunk'
                AND j.payload->>'walk'=s.sync_checkpoint->>'walk'))
         ORDER BY j.id FOR SHARE OF j
        """,
        ws=ws,
        sid=sid,
        key=f"src:{sid}",
    )


async def _impact(tx, ws, sid, sync):
    # A Drive file moved from another source can reclaim its existing row
    # on sync, retaining its item flag even if it had gone missing.
    # A concurrent item toggle can change an unflagged row without taking
    # the source lock. Lock candidate rows before counting standing approvals.
    items = await readers.rows(
        tx,
        """
        SELECT m.id, m.updated_at, m.auto_approve FROM media_items m
          JOIN media_sources s ON s.workspace_id=m.workspace_id AND s.id=m.source_id
         WHERE m.workspace_id=:ws AND s.provider='gdrive'
           AND NOT m.source_projection_redacted AND (:sync OR m.source_id=:sid)
         ORDER BY m.id FOR SHARE OF m
        """,
        ws=ws,
        sid=sid,
        sync=sync,
    )
    flags = [item for item in items if item["auto_approve"]]
    stories = await readers.rows(
        tx,
        """
        SELECT i.id, i.updated_at, i.state, i.schedule_slot_at<=statement_timestamp() AS due,
               m.id AS item, m.updated_at AS item_version, m.auto_approve
          FROM media_items m JOIN post_intents i
            ON i.workspace_id=m.workspace_id AND i.media_item_id=m.id
         WHERE m.workspace_id=:ws AND m.source_id=:sid AND NOT i.cancel_requested
           AND (i.state=ANY(CAST(:states AS text[])) OR
                (i.owner_publication IS NOT NULL AND i.state IN ('approved','publishing')))
         ORDER BY m.id,i.id FOR SHARE OF m,i
        """,
        ws=ws,
        sid=sid,
        states=list(vocabulary.UNSERVED_STATES),
    )
    accounts = await readers.rows(
        tx,
        """SELECT id, updated_at, next_slot_at<=statement_timestamp() AS due
             FROM ig_accounts WHERE workspace_id=:ws AND state='active' ORDER BY id""",
        ws=ws,
    )
    # Even a change from inherited manual to explicit manual invalidates
    # the worker's reviewed policy. Never silently invalidate an approved job.
    if any(item["state"] not in vocabulary.UNSERVED_STATES for item in stories):
        raise ValueError("A reviewed publication is in progress")
    summary = (
        f"Active accounts {len(accounts)}. Unserved Stories here {len(stories)}"
        f" ({sum(bool(s['due']) for s in stories)} due)."
    )
    return _revision(flags, stories, accounts), len(flags), summary


async def prepare(tx, grant, params):
    """Rebuild the exact review at acceptance under the same source locks."""
    if params.get("action") in source_policy.EDITABLE:
        from src.services.target import owner_source_policy

        return await owner_source_policy.prepare(tx, grant, params)
    sync = params.get("action") == "sync"
    value = params.get("value")
    if sync:
        if params.keys() != {"target", "action"}:
            raise ValueError("Sync takes a source target only")
    elif (
        params.keys() != {"target", "action", "value"}
        or params["action"] != "approval"
        or value not in (*vocabulary.APPROVAL_POSITIONS, "inherit")
    ):
        raise ValueError("Expected a source approval rule")
    ws = grant.workspace_id
    await source_state.lock_all_workspace_sources(tx, workspace_id=ws)
    source = await owner_targets.resolve(
        tx, grant, "sources", params["target"], registry=_TARGETS
    )
    previous = source["approval_mode"]
    mode = previous if sync else (None if value == "inherit" else value)
    if not sync and previous == mode:
        raise ValueError("Source rule is unchanged")
    sid = str(source["id"])
    impact, flags, summary = await _impact(tx, ws, sid, sync)
    effective = mode or source["workspace_mode"]
    publishing = effective != "manual" or (sync and flags > 0)
    if publishing and "publishing:control" not in grant.scopes:
        raise PermissionError

    args = {"source_id": sid}
    description = _describe(source)
    pending = None
    if sync:
        pending = await _sync_jobs(tx, ws, sid)
        status = "Sync pending" if pending else "No sync pending"
        before = f"{status}. {description['summary']}"
        after = "Drive sync requested. Completion unconfirmed."
        effects = (
            "Reuse a pending sync or queue one. New and restored files can enter rotation. "
            "Repeatedly missing files can expire planned Stories. "
            f"Moved files keep item flags ({flags} across Drive)."
        )
    else:
        args["approval_mode"] = mode
        before = _rule(source, previous)
        after = _rule(source, mode)
        rule = {
            "manual": "Ask for approval.",
            "returning": "Auto-approve eligible items previously posted via the API.",
            "auto": "Auto-approve every eligible Story.",
        }[effective]
        effects = (
            f"{rule} Applies from the next serve across destinations. "
            f"Item flags ({flags}) take priority. Waiting cards stay unchanged."
        )
    effects += " " + summary
    if publishing or flags:
        effects += " Automatic posting to Instagram is possible."
    if source["is_paused"]:
        effects += " Workspace paused."
    if source["dry_run_mode"]:
        effects += " Dry run on."
    if not source["api_publishing_enabled"]:
        effects += " API posting off."
    return dict(
        kind="sync_now" if sync else "set_source_approval",
        args=args,
        revision=_revision(source, impact, pending),
        publishing=publishing,
        target=description["label"],
        before=before,
        after=after,
        effects=effects,
    )


async def verify(tx, grant, proposal, result):
    """Check the command result against the actual setting or pending work."""
    args = proposal["args"]
    sid = args["source_id"]
    if result.after_commit is not None or result.data.get("source_id") != sid:
        return False
    row = await readers.row(
        tx,
        "SELECT s.approval_mode " + _ACTIVE + " AND s.id=:sid",
        ws=grant.workspace_id,
        sid=sid,
    )
    if not row:
        return False
    if proposal["kind"] == "set_source_approval":
        return (
            result.outcome == "executed"
            and result.data == args
            and row["approval_mode"] == args["approval_mode"]
        )
    if proposal["kind"] != "sync_now":
        return False
    pending = await _sync_jobs(tx, grant.workspace_id, sid)
    if result.outcome == "executed":
        return bool(pending) and result.data == args | {"sync": "already_pending"}
    return (
        result.outcome == "enqueued"
        and result.data.get("job") == "sync_media_source"
        and any(j["id"] == result.data.get("job_id") and j["demand"] for j in pending)
    )

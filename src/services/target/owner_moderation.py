"""Owner decisions on one live Story. Never retries or authorizes a publish."""

import re
from datetime import date, timedelta

from src.config.defaults import DEFAULT_SKIP_TTL_DAYS
from src.services.target import (
    auto_approval,
    intent_ledger,
    owner_proposals,
    owner_targets,
    readers,
    source_policy,
    vocabulary,
)
from src.services.target.owner_inspection import utc_slot

_REF = owner_targets._reference(
    "i.id,i.updated_at,i.state,i.entered_state_at,i.cancel_requested,i.publish_step,"
    "i.schedule_slot_at,i.ig_account_id,a.updated_at,m.id,m.updated_at,"
    "s.id,s.updated_at,p.revision,w.updated_at"
)
_QUEUE = f"""
    SELECT {_REF} AS target, a.handle, i.id, i.origin, i.state, i.schedule_slot_at,
           i.entered_state_at, i.cancel_requested, i.repeat_unit, i.repeat_every,
           i.repeat_days, i.repeat_at, i.publish_step, i.published_via,
           i.ig_container_id IS NOT NULL AS container, i.ig_media_id IS NOT NULL AS media,
           i.transit_asset_ref IS NOT NULL AS upload, i.cap_consumed_on,
           i.cap_refunded_at, i.media_item_id, i.ig_account_id,
           i.schedule_slot_at <= statement_timestamp() AND i.entered_state_at >=
              statement_timestamp()-make_interval(mins => coalesce(w.approval_ttl_minutes,:ttl)) AS current_card,
           fn_safe_tz(coalesce(a.tz,w.tz)) AS tz,
           (now() AT TIME ZONE fn_safe_tz(coalesce(a.tz,w.tz)))::date AS today,
           w.skip_ttl_days, w.repost_ttl_days, m.times_posted
      FROM media_items m
      JOIN post_intents i ON i.workspace_id=m.workspace_id AND i.media_item_id=m.id
      JOIN ig_accounts a ON a.workspace_id=i.workspace_id AND a.id=i.ig_account_id
      JOIN workspaces w ON w.id=i.workspace_id
      JOIN media_sources s ON s.workspace_id=m.workspace_id AND s.id=m.source_id
      LEFT JOIN instagram_source_policies p ON p.workspace_id=s.workspace_id AND p.source_id=s.id
     WHERE i.workspace_id=:ws AND w.state='active' AND {intent_ledger.LIVE_ACCOUNT}
       AND a.provider_account_ref=i.provider_account_ref AND i.{intent_ledger.NOT_TERMINAL}
       AND (NOT i.cancel_requested OR i.repeat_unit IS NOT NULL OR i.state='review_required')
"""


_REGISTRY = {
    "queue": (_QUEUE, _REF, "i.schedule_slot_at,i.id", "m,i", {"stories:moderate"})
}


def _choices(row):
    if row["repeat_unit"]:
        yield "cancel_series"
    if row["state"] == "review_required":
        yield "resolve_cancel"
        if not row["cancel_requested"]:
            yield "resolve_posted"
    elif not row["cancel_requested"]:
        yield "cancel"
        if row["state"] == "awaiting_approval" and row["current_card"]:
            yield from ("skip", "reject", "mark_posted")


def _describe(row):
    status = row["state"] + (" (cancelling)" if row["cancel_requested"] else "")
    summary = f"{status}, {row['origin']}, {utc_slot(row['schedule_slot_at'])}. Options include {', '.join(_choices(row))}."
    return dict(target=row["target"], label=owner_targets.label(row), summary=summary)


async def targets(tx, grant, params):
    return await owner_targets.targets(
        tx, grant, params, registry=_REGISTRY, describe=_describe
    )


async def _operations(tx, ws, intent):
    # The command uses the newest publish permit, never the container permit.
    # Keep its verdict stable from the repeated preview until verification.
    return await readers.rows(
        tx,
        """
        SELECT id,op_kind,state,generation,updated_at
          FROM provider_operations WHERE workspace_id=:ws AND intent_id=:id
         ORDER BY generation DESC,id FOR UPDATE
    """,
        ws=ws,
        id=intent,
    )


def _command(row, action, ops):
    if action not in _choices(row):
        raise ValueError("Decision unavailable")
    if action in ("skip", "reject", "mark_posted") and (
        ops
        or row["publish_step"] != "none"
        or row["container"]
        or row["media"]
        or row["upload"]
        or row["cap_consumed_on"]
    ):
        raise ValueError("Approval already attempted")
    args = {"intent_id": str(row["id"])}
    if action == "cancel_series":
        return "cancel", args | {"stop_repeat": True}
    if action in ("resolve_posted", "resolve_cancel"):
        return "resolve_review", args | dict(
            resolution=action.removeprefix("resolve_"),
            episode=utc_slot(row["entered_state_at"]),
        )
    return action, args


def _verdict(row, ops, posted):
    """Distinguish a manual report from a report of a possibly successful API call."""
    published = [op for op in ops if op["op_kind"] == "publish"]
    op = published[0] if published else None
    if any(p["state"] != "failed" for p in published[1:]):
        raise ValueError("Conflicting publication evidence")
    if not op or op["state"] == "failed":
        if (
            row["media"]
            or row["publish_step"] == "effect_confirmed"
            or (not op and row["publish_step"] == "publish_called")
        ):
            raise ValueError("Incomplete publication evidence")
        return "manual", "No successful API call recorded."
    if (
        row["publish_step"] != "publish_called"
        or not row["container"]
        or not row["cap_consumed_on"]
        or row["cap_refunded_at"]
    ):
        raise ValueError("Inconsistent publication evidence")
    if op["state"] == "succeeded":
        if not posted:
            raise ValueError("Publication already recorded")
        return "api", "A successful API call was recorded."
    return "api", "Instagram may already have posted. The API outcome is uncertain."


async def _repeat(tx, ws, row, posted):
    # Project the same grid as tg_intent_repeat. A post skips through the
    # current account-local day. A skipped occurrence may already be overdue.
    next_time = await readers.row(
        tx,
        """
        SELECT min(t) AS at, min(t) <= statement_timestamp() AS due
          FROM post_intents i
          CROSS JOIN LATERAL fn_repeat_times(i.repeat_unit,i.repeat_every,
              i.repeat_days,i.repeat_at,i.schedule_slot_at,:zone,
              GREATEST(i.schedule_slot_at + interval '1 microsecond',
                   CASE WHEN :posted THEN COALESCE(fn_wall_instant(
                       CAST(CAST(:tomorrow AS date) AS timestamp),:zone),
                       CAST(CAST(:tomorrow AS date) AS timestamp) AT TIME ZONE :zone) END),NULL) t
         WHERE i.workspace_id=:ws AND i.id=:id
    """,
        ws=ws,
        id=row["id"],
        zone=row["tz"],
        posted=posted,
        tomorrow=row["today"] + timedelta(days=1),
    )
    if not next_time["at"]:
        raise ValueError("Unknown next occurrence")
    return next_time


async def _counts(tx, ws, account, today, previous):
    rows = await readers.rows(
        tx,
        """
        SELECT local_date,count FROM daily_post_counts
         WHERE workspace_id=:ws AND ig_account_id=:account
           AND local_date IN (:today,:previous) ORDER BY local_date FOR UPDATE
    """,
        ws=ws,
        account=account,
        today=today,
        previous=previous,
    )
    return {str(r["local_date"]): r["count"] for r in rows}


async def _hold(tx, ws, row, kind, days):
    # Both writers replace an existing expiry, even a later one. Pin that
    # fact so shortening a hold cannot silently accelerate automatic reuse.
    return await readers.row(
        tx,
        """
        SELECT id,updated_at,expires_at,
               expires_at IS NULL OR expires_at>now()+make_interval(days => :days) AS shorter
          FROM post_locks
         WHERE workspace_id=:ws AND media_item_id=:item AND kind=:kind
           AND (ig_account_id IS NULL OR ig_account_id=:account) FOR UPDATE
    """,
        ws=ws,
        item=row["media_item_id"],
        account=row["ig_account_id"],
        kind=kind,
        days=days,
    )


def _repeat_rule(row):
    if not row["repeat_unit"]:
        return None
    return row["repeat_unit"], row["repeat_every"], row["repeat_days"], row["repeat_at"]


def _rule(row):
    if not row["repeat_unit"]:
        return "One occurrence."
    owner_targets.zone(row["tz"])
    days = ",".join(
        ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[d - 1]
        for d in row["repeat_days"] or ()
    )
    every, unit = row["repeat_every"], row["repeat_unit"]
    return f"Every {every} {unit}{'s' if every != 1 else ''} {days} at {row['repeat_at']} {row['tz']}.".replace(
        "  ", " "
    )


async def prepare(tx, grant, params):
    if not {"stories:moderate", "changes:review"} <= grant.scopes:
        raise PermissionError
    target, action = params.get("target"), params.get("action")
    if (
        params.keys() != {"action", "target"}
        or not isinstance(action, str)
        or not isinstance(target, str)
        or not re.fullmatch("[0-9a-f]{64}", target)
    ):
        raise ValueError("Expected one Story and one decision")
    ws = grant.workspace_id
    try:
        context = await source_policy.suitability_context(tx, workspace_id=ws)
    except source_policy.PolicyRefused:
        raise ValueError("Unavailable Story") from None
    row = await owner_targets.resolve(tx, grant, "queue", target, registry=_REGISTRY)
    ops = await _operations(tx, ws, row["id"])
    kind, args = _command(row, action, ops)
    review = row["state"] == "review_required"
    posted = action in ("mark_posted", "resolve_posted")
    stop = action == "cancel_series"
    request = kind == "cancel" and not review
    effects = []
    if review:
        via, note = _verdict(row, ops, posted)
        effects.append(note)
    else:
        via = "manual"
    day = row["cap_consumed_on"]
    cap = await _counts(tx, ws, row["ig_account_id"], row["today"], day)
    if row["cap_refunded_at"] or (
        row["origin"] == "cadence" and day and not cap.get(str(day))
    ):
        raise ValueError("Inconsistent daily debit")
    expected_cap = cap.copy()
    facts = await auto_approval.facts(tx, workspace_id=ws, intent_id=row["id"])
    if not facts or facts.position not in vocabulary.APPROVAL_POSITIONS:
        raise ValueError("Missing approval rule")
    publishing = False
    hold = None
    if request:
        state = row["state"]
        after = "Cancellation requested. The Story is still pending."
        effects.append(
            "Only the request is verified. The worker decides the outcome. An in-flight post can still finish."
        )
        if (
            row["publish_step"] == "publish_called"
            or row["state"] == "publishing_ambiguous"
        ):
            effects.append("Instagram may already have posted.")
        if day and row["origin"] == "cadence":
            effects.append("A refund depends on the final outcome.")
    elif action == "skip":
        state, after = "skipped", "Skipped this occurrence."
        days = row["skip_ttl_days"] or DEFAULT_SKIP_TTL_DAYS
        hold = await _hold(tx, ws, row, "skip", days)
        effects.append(
            f"Reset the workspace skip lock for this item to {days} days. Planned Stories may override it."
        )
    elif action == "reject":
        state, after = "rejected", "Rejected this Story."
        hold = await _hold(tx, ws, row, "reject", 0)
        effects.append(
            "Block this item across the workspace until someone allows it again."
        )
    elif posted:
        state = "posted"
        after = "Record an owner report that this Story was posted " + (
            "by hand." if via == "manual" else "via the API."
        )
        effects.append("Confirm only after checking Instagram. No new post or retry.")
        if via == "manual":
            day = row["today"]
            if row["origin"] == "cadence":
                if review and row["cap_consumed_on"]:
                    previous = str(row["cap_consumed_on"])
                    expected_cap[previous] -= 1
                expected_cap[str(day)] = expected_cap.get(str(day), 0) + 1
                effects.append(f"Count it once on {day} in the account zone.")
        elif facts.position == "returning" and not facts.posted_via_api:
            publishing = True
            effects.append("This item now qualifies for automatic returning posts.")
        if row["origin"] == "planned":
            effects.append("Outside the daily cadence.")
        elif via == "api":
            effects.append("Keep the daily debit.")
        hold = await _hold(tx, ws, row, "recent", context.resolved_repost_ttl_days)
        effects.append(
            f"Reset the account repost lock to {context.resolved_repost_ttl_days} days."
        )
    else:
        state, after = "cancelled", "Give up and close this review as cancelled."
        effects.append("Keep any debit. No retry or removal from Instagram.")
    if hold and hold["shorter"] and action != "reject":
        publishing = True
        effects.append("This shortens the lock and may allow earlier automatic reuse.")
    cleanup = review and row["upload"] and (not posted or via == "manual")
    if cleanup:
        effects.append("Queue upload cleanup.")
    successor = None
    if row["repeat_unit"]:
        if stop or action == "reject":
            after += " End the series."
        else:
            successor = await _repeat(tx, ws, row, posted)
            if request:
                after += f" Series continues. Estimated next slot {utc_slot(successor['at'])}."
            else:
                after += f" Series continues, next slot {utc_slot(successor['at'])}."
            if successor["due"]:
                after += " Already due."
            automatic, note = owner_proposals._automation(
                facts._replace(
                    cancel_requested=False,
                    posted_via_api=facts.posted_via_api or (posted and via == "api"),
                )
            )
            publishing |= automatic
            effects.append(note)
    if (kind == "cancel" or action == "resolve_cancel") and not successor:
        automatic, note = owner_proposals._automation(
            facts._replace(cancel_requested=False)
        )
        publishing |= automatic
        effects.append("Once cancelled this item may return to rotation. " + note)
    checks = dict(
        state=state,
        day=str(day) if day else None,
        counts=expected_cap,
        via=via if posted else row["published_via"],
        step="effect_confirmed" if posted and via == "api" else row["publish_step"],
        cancelling=request or row["cancel_requested"],
        repeat=None if stop else _repeat_rule(row),
        posted_count=row["times_posted"] + int(posted),
        successor=utc_slot(successor["at"]) if successor and not request else None,
    )
    return dict(
        kind=kind,
        cancel_request=request,
        args=args,
        revision=owner_proposals._revision(
            row, ops, cap, hold, facts._asdict(), successor
        ),
        verification=dict(
            digest=owner_proposals._revision(checks),
            prior_day=str(row["cap_consumed_on"]) if row["cap_consumed_on"] else None,
            cleanup=cleanup,
            verdict=review
            and any(
                o["op_kind"] == "publish" and o["state"] in ("permitted", "ambiguous")
                for o in ops
            ),
        ),
        publishing=publishing,
        target=owner_targets.label(row),
        before=f"{row['origin']} {row['state']} at {utc_slot(row['schedule_slot_at'])}. {_rule(row)}",
        after=after,
        effects=" ".join(effects),
    )


async def verify(tx, grant, proposal, result):
    """Check the exact transaction effects before the receipt becomes final.

    The proof is internal to the immutable review. No command argument or
    displayed sentence is used to predict a second outcome after execution.
    """
    args = proposal["args"]
    proof = proposal["verification"]
    ws = grant.workspace_id
    row = await readers.row(
        tx,
        """
        SELECT i.state,i.cap_consumed_on,i.cap_refunded_at,i.published_via,i.publish_step,
               i.cancel_requested,i.repeat_unit,i.repeat_every,i.repeat_days,i.repeat_at,
               i.ig_account_id,i.media_item_id,m.times_posted,
               (now() AT TIME ZONE fn_safe_tz(coalesce(a.tz,w.tz)))::date AS today,
               a.last_posted_at=now() AND m.last_posted_at=now() AS stamped,
               w.skip_ttl_days,w.repost_ttl_days,
               (SELECT count(*) FROM jobs j
                 WHERE j.workspace_id=i.workspace_id AND j.kind='publish_pipeline'
                   AND j.payload->>'intent_id'=i.id::text AND j.created_at=now()
                   AND j.state='ready' AND NOT j.cancel_requested) AS cleanup,
               (SELECT n.schedule_slot_at FROM post_intents n
                 WHERE n.workspace_id=i.workspace_id AND n.ig_account_id=i.ig_account_id
                   AND n.media_item_id=i.media_item_id AND n.id<>i.id AND n.state='scheduled'
                   AND n.origin='planned' AND NOT n.cancel_requested
                   AND n.repeat_unit=i.repeat_unit AND n.repeat_every=i.repeat_every
                   AND n.repeat_days IS NOT DISTINCT FROM i.repeat_days AND n.repeat_at=i.repeat_at
                   AND EXISTS (SELECT 1 FROM audit_events e
                                WHERE e.workspace_id=i.workspace_id AND e.entity_id=n.id
                                  AND e.detail->>'event'='repeated' AND e.detail->>'follows'=i.id::text)
               ) AS successor
          FROM post_intents i
          JOIN workspaces w ON w.id=i.workspace_id
          JOIN ig_accounts a ON a.workspace_id=i.workspace_id AND a.id=i.ig_account_id
          JOIN media_items m ON m.workspace_id=i.workspace_id AND m.id=i.media_item_id
         WHERE i.workspace_id=:ws AND i.id=:id
    """,
        ws=ws,
        id=args["intent_id"],
    )
    if not row or row["cleanup"] != int(proof["cleanup"]):
        return False
    prior = date.fromisoformat(proof["prior_day"]) if proof["prior_day"] else None
    counts = await _counts(tx, ws, row["ig_account_id"], row["today"], prior)
    actual = dict(
        state=row["state"],
        day=str(row["cap_consumed_on"]) if row["cap_consumed_on"] else None,
        counts=counts,
        via=row["published_via"],
        step=row["publish_step"],
        cancelling=row["cancel_requested"],
        repeat=_repeat_rule(row),
        posted_count=row["times_posted"],
        successor=utc_slot(row["successor"]) if row["successor"] else None,
    )
    if proof["digest"] != owner_proposals._revision(actual) or row["cap_refunded_at"]:
        return False
    if proof["verdict"]:
        result = await readers.row(
            tx,
            """
            SELECT state,response_ref->>'verdict' AS verdict,response_ref->>'by' AS actor
              FROM provider_operations
             WHERE workspace_id=:ws AND intent_id=:id AND op_kind='publish'
             ORDER BY generation DESC LIMIT 1
        """,
            ws=ws,
            id=args["intent_id"],
        )
        posted = row["state"] == "posted"
        if result != dict(
            state="succeeded" if posted else "failed",
            verdict="posted" if posted else "given_up",
            actor=str(grant.user_id),
        ):
            return False
    if row["state"] == "posted" and not row["stamped"]:
        return False
    lock = {"skipped": "skip", "rejected": "reject", "posted": "recent"}.get(
        row["state"]
    )
    if not lock:
        return True
    ttl = (
        intent_ledger.resolve_repost_ttl_days(row["repost_ttl_days"])
        if lock == "recent"
        else row["skip_ttl_days"] or DEFAULT_SKIP_TTL_DAYS
    )
    return bool(
        await readers.row(
            tx,
            """
        SELECT 1 FROM post_locks
         WHERE workspace_id=:ws AND media_item_id=:item AND kind=:kind
           AND ((kind='recent' AND ig_account_id=:acct) OR
                (ig_account_id IS NULL AND created_by_intent_id=:id AND created_by_user_id=:actor))
           AND CASE WHEN kind='reject' THEN expires_at IS NULL
                    ELSE expires_at=now()+make_interval(days => :ttl) END
    """,
            ws=ws,
            item=row["media_item_id"],
            kind=lock,
            acct=row["ig_account_id"],
            id=args["intent_id"],
            actor=grant.user_id,
            ttl=ttl,
        )
    )

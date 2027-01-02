"""Future planned Stories only. A plan never grants publication.

The serving sweep evaluates current rules, even on an intent born 'manual'.
Require an effective manual rule for every new or moved slot. An owner can
still end an automated series without moving its current occurrence.
"""

import re
from datetime import UTC, datetime

from src.services.target import (
    command_executors as executors,
    commands,
    intent_ledger,
    library_eligibility,
    owner_proposals as proposals,
    owner_targets,
    prompts,
    readers,
    source_policy,
    vocabulary,
    workspaces,
)
from src.services.target.owner_inspection import utc_slot


# No provider identifiers, filenames, links or other content in a choice.
_VERSIONS = "m.id, m.updated_at, s.id, s.updated_at, p.revision, w.updated_at"
_ITEM = owner_targets._reference(_VERSIONS)
_PLAN = owner_targets._reference(
    _VERSIONS + ", i.id, i.updated_at, i.schedule_slot_at, a.id, a.updated_at"
)
_MEDIA = """
       m.id AS media_item_id, m.media_kind, m.created_at, m.auto_approve,
       m.link_url IS NOT NULL AS linked, s.provider, s.id AS source_id,
       s.approval_mode AS source_mode, w.approval_mode AS workspace_mode,
       w.dry_run_mode, w.is_paused, w.api_publishing_enabled
  FROM media_items m
  JOIN workspaces w ON w.id = m.workspace_id
  JOIN media_sources s ON s.workspace_id = m.workspace_id AND s.id = m.source_id
  LEFT JOIN instagram_source_policies p ON p.workspace_id = s.workspace_id AND p.source_id = s.id
"""
_LIBRARY = f"""
 SELECT {_ITEM} AS target, {_MEDIA}
 WHERE m.workspace_id = :ws AND m.state = 'available' AND NOT m.source_projection_redacted
   AND s.state = 'active' AND NOT COALESCE((s.config->>'removed')::boolean, false)
"""
_PLANS = f"""
 SELECT {_PLAN} AS target, i.id, i.schedule_slot_at, i.ig_account_id, i.approval_mode,
        i.scheduled_by_user_id, {intent_ledger.repeat_sql("i.")} AS repeat,
        a.handle, a.state, COALESCE(a.tz, w.tz) AS tz, a.tz IS NULL AS inherited, {_MEDIA}
   JOIN post_intents i ON i.workspace_id = m.workspace_id AND i.media_item_id = m.id
   JOIN ig_accounts a ON a.workspace_id = i.workspace_id AND a.id = i.ig_account_id
  WHERE i.workspace_id = :ws AND i.origin = 'planned' AND i.state = 'scheduled'
    AND i.schedule_slot_at > clock_timestamp() AND NOT i.cancel_requested
    AND i.owner_publication IS NULL AND i.publish_step = 'none'
    AND i.provider_account_ref = a.provider_account_ref AND {intent_ledger.LIVE_ACCOUNT}
"""
_TARGETS = {
    "library": (_LIBRARY, _ITEM, "m.created_at DESC,m.id", "m", {"stories:plan"}),
    "plans": (_PLANS, _PLAN, "i.schedule_slot_at,i.id", "m,i", {"stories:plan"}),
}


def _slot(at, tz, repeat):
    rule = vocabulary.describe_repeat(repeat) if repeat else "once"
    return f"{owner_targets.slot(at, tz)}, {rule}"


def _choice(row):
    if "schedule_slot_at" in row:
        label = owner_targets.label(row)
        summary = _slot(row["schedule_slot_at"], row["tz"], row["repeat"])
    else:
        source = {"gdrive": "Drive", "instagram_past_posts": "Instagram"}[
            row["provider"]
        ]
        label = f"{source} {row['media_kind']} {workspaces.library_code(row['media_item_id'])}"
        summary = f"Added {utc_slot(row['created_at'])}. Preview checks eligibility for the selected account."
    return dict(target=row["target"], label=label, summary=summary)


def _advice(row, verdict):
    if not verdict:
        return "Eligibility unavailable. Check the Library."
    if verdict["eligible"]:
        if (
            row["auto_approve"]
            or (row["source_mode"] or row["workspace_mode"]) != "manual"
        ):
            return "The item is eligible but this client needs manual approval rules to create a plan."
        return "Eligible for this account now. Review checks the time and current rules again."
    reason = verdict["reason"]
    if reason == "locked":
        locks = verdict["in_the_way"]
        if locks == ["seasonal"]:
            return "A hold applies. Choose a time on or after the Not before date."
        return (
            "Planning blocked by "
            + ", ".join(locks)
            + ". No lock override in this client."
        )
    return {
        "live_intent": "Already waiting to post on this account.",
        "source_off": "The source is off.",
        "destination_not_allowed": "This source is not enabled for the selected account.",
        "too_recent": "Younger than the source minimum age.",
        "unsupported": "The media format is unsupported.",
        "credited_excluded": "The source excludes credited posts.",
        "attribution_unknown": "The source excludes posts with unknown attribution.",
        "slide_not_first": "The source uses only the first carousel slide.",
        "origin_unavailable": "Check the source Instagram connection.",
    }.get(
        reason,
        "Unavailable for this account. Check the item and its source in the Library.",
    )


async def targets(tx, grant, params):
    if "account" not in params:
        return await owner_targets.targets(
            tx, grant, params, registry=_TARGETS, describe=_choice
        )
    if params["kind"] != "library":
        raise ValueError("Only library candidates accept an account")
    page_params = dict(params)
    ref = page_params.pop("account")
    rows, page = await owner_targets.target_rows(
        tx, grant, page_params, registry=_TARGETS
    )
    account = await owner_targets.account_for_display(tx, grant, ref)
    # Use the Library's own answers in the same snapshot as the item page.
    # Do not fetch item usage history, provider identifiers or content.
    context = await source_policy._read_context(tx, grant.workspace_id, None)
    answers = await readers.rows(
        tx,
        f"SELECT * FROM ({library_eligibility.ANSWERS_SQL}) v "
        "WHERE v.media_item_id = ANY(CAST(:items AS uuid[]))",
        **context.binds(),
        acct=account["id"],
        sid=None,
        media=None,
        intent=None,
        items=[r["media_item_id"] for r in rows],
    )
    by_item = {row["media_item_id"]: row for row in answers}
    return dict(
        items=[
            _choice(row) | {"summary": _advice(row, by_item.get(row["media_item_id"]))}
            for row in rows
        ],
        **page,
    )


def _options(params):
    """The owner wire format uses strings. The command port accepts typed rules."""
    edit = "target" in params
    required = {"target"} if edit else {"account", "item", "local_at"}
    if (
        not required <= params.keys()
        or params.keys() - required - {"local_at", "repeat", "every", "on"}
        or not params.keys() & {"local_at", "repeat"}
        or not all(isinstance(value, str) for value in params.values())
    ):
        raise ValueError("Expected one plan or one account and item")
    args = {}
    if "local_at" in params:
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}", params["local_at"]
        ):
            raise ValueError("Expected YYYY-MM-DD HH:MM")
        args["local_at"] = params["local_at"]
    unit = params.get("repeat")
    if unit in vocabulary.REPEAT_UNITS:
        raw = params.get("every", "1")
        if not re.fullmatch("[1-9][0-9]{0,2}", raw) or int(raw) > (
            365 if unit == "day" else 52
        ):
            raise ValueError("Invalid repeat interval")
        rule = {"unit": unit, "every": int(raw)}
        if "on" in params:
            days = params["on"].split(",")
            if unit != "week" or len(days) != len(set(days)):
                raise ValueError("Invalid repeat days")
            rule["days"] = sorted(vocabulary.WEEKDAYS.index(day) + 1 for day in days)
        args["repeat"] = rule
    elif {"every", "on"} & params.keys():
        raise ValueError("Missing repeat unit")
    elif unit == "none" and edit:
        args["repeat"] = None
    elif unit is not None:
        raise ValueError("Unknown repeat unit")
    return args


async def _selection(tx, grant, params, args):
    if "target" in params:
        row = await owner_targets.resolve(
            tx, grant, "plans", params["target"], registry=_TARGETS
        )
        args["intent_id"] = str(row["id"])
        return row, owner_targets.label(row)
    account = await owner_targets.resolve(tx, grant, "accounts", params["account"])
    item = await owner_targets.resolve(
        tx, grant, "library", params["item"], registry=_TARGETS
    )
    args.update(
        ig_account_id=str(account["id"]), media_item_id=str(item["media_item_id"])
    )
    row = dict(
        item,
        ig_account_id=account["id"],
        state=account["state"],
        tz=account["tz"] or account["default_tz"],
        inherited=account["tz"] is None,
        approval_mode="manual",
        scheduled_by_user_id=grant.user_id,
        repeat=None,
    )
    return row, f"{_choice(item)['label']} for {owner_targets.label(account)}"


async def _time(tx, row, args):
    tz = owner_targets.zone(row["tz"])
    if "local_at" in args:
        local = args["local_at"]
        wall = datetime.fromisoformat(local)
        first = wall.replace(tzinfo=tz)
        if first.utcoffset() != first.replace(fold=1).utcoffset():
            raise ValueError("Skipped or ambiguous local time")
        at = await executors._planned_instant(tx, local_at=local, tz=tz.key)
        if first.astimezone(UTC) != at:
            raise ValueError("Time zone mismatch")
    else:
        at = row["schedule_slot_at"]
        wall = await executors._local_wall(tx, at=at, tz=tz.key)
        if at.astimezone(tz).replace(tzinfo=None) != wall:
            raise ValueError("Time zone mismatch")
    return at, wall


def _rule(command, previous, wall):
    """Use the command's day carry and off-day refusals, including on a move."""
    args = command.args
    weekly = previous and previous["days"]
    columns = executors._repeat_arg(command, wall=wall, kept_days=weekly)
    if columns:
        return dict(
            unit=columns["repeat_unit"],
            every=columns["repeat_every"],
            days=columns["repeat_days"],
            at=columns["repeat_at"].strftime("%H:%M"),
        )
    if "repeat" in args and not previous:
        raise ValueError("No repeat to clear")
    days = None
    if weekly and "local_at" in args:
        days = executors._on_its_day(weekly, wall)
    if previous and "repeat" not in args:
        return previous | {"days": days, "at": wall.strftime("%H:%M")}
    return None


async def _suitability(tx, context, row, at):
    """Resolve the same candidate as the port, with no override of lock warnings."""
    ws, media, account = (
        context.workspace_id,
        row["media_item_id"],
        row["ig_account_id"],
    )
    locks = await readers.rows(
        tx,
        """SELECT id, kind, expires_at, updated_at FROM post_locks
            WHERE workspace_id = :ws AND media_item_id = :media
              AND (ig_account_id IS NULL OR ig_account_id = :acct)
              AND (expires_at IS NULL OR expires_at > :now)
            ORDER BY id FOR SHARE""",
        ws=ws,
        media=media,
        acct=account,
        now=context.evaluated_at,
    )
    candidates = await source_policy.suitability(
        tx,
        workspace_id=ws,
        ig_account_id=account,
        media_item_id=media,
        existing_intent_id=row.get("id"),
        require_validation=False,
        context=context,
    )
    if len(candidates) != 1:
        raise ValueError("Item unavailable")
    verdict = candidates[0]
    if (
        not verdict["base_suitable"]
        or verdict["live_intent_conflict"]
        or (verdict["warning_locks"] and row.get("id") is None)
    ):
        raise ValueError("Unavailable, locked or already planned")
    if verdict["blocking_locks"] and (
        verdict["blocking_locks"] != ["seasonal"]
        or await executors._too_early(tx, workspace_id=ws, media_id=str(media), at=at)
    ):
        raise ValueError("Locked item")
    return proposals._revision(
        verdict, locks, context.past_posts_enabled, context.resolved_repost_ttl_days
    )


async def _timing(tx, ws, row, at):
    account, existing = row["ig_account_id"], row.get("id")
    timing = await readers.row(
        tx,
        """
        SELECT clock_timestamp() < :at AS future,
               CAST(CAST(:at AS timestamptz) AT TIME ZONE w.tz AS date) AS day,
               ARRAY(SELECT i.id FROM post_intents i
                      WHERE i.workspace_id = w.id AND i.ig_account_id = :acct
                        AND i.id IS DISTINCT FROM CAST(:existing AS uuid)
                        AND i.schedule_slot_at = :at AND i.state = 'scheduled'
                        AND NOT i.cancel_requested ORDER BY i.id FOR SHARE) AS conflicts
          FROM workspaces w WHERE w.id = :ws
        """,
        ws=ws,
        acct=account,
        at=at,
        existing=existing,
    )
    if not timing["future"]:
        raise ValueError("Slot already due")
    if row["is_paused"]:
        forecast, estimates = None, "Paused. This may expire or run on resume."
    else:
        forecast, estimates = await proposals._estimates(
            tx, ws, account, at, timing["day"], exclude=existing
        )
    bindings = sorted(await prompts.push_bindings(tx, ws))
    delivery = (
        "Bound chats may be notified."
        if bindings
        else "No push route. Review on the web."
    )
    zone = "workspace" if row["inherited"] else "account"
    count = len(timing["conflicts"])
    noun = "Story" if count == 1 else "Stories"
    note = (
        f"First slot in {zone} zone. This account has {count} other {noun} scheduled then. "
        f"{estimates} {delivery}"
    )
    return proposals._revision(timing, forecast, bindings), note


def _expected(row, at, repeat):
    return proposals._revision(
        row["ig_account_id"],
        row["media_item_id"],
        row["source_id"],
        row["tz"],
        row["approval_mode"],
        row["scheduled_by_user_id"],
        utc_slot(at),
        repeat,
    )


async def prepare(tx, grant, params):
    """Build the exact command and receipt without admitting anything."""
    if not grant.scopes.issuperset({"stories:plan", "changes:review"}):
        raise PermissionError
    args = _options(params)
    ws = grant.workspace_id
    context = await source_policy.suitability_context(tx, workspace_id=ws)
    row, label = await _selection(tx, grant, params, args)
    kind = "reschedule_item" if "target" in params else "schedule_item"
    command = commands.Command(kind, ws, grant.user_id, "cli", args)
    before = row.get("schedule_slot_at")
    previous = row["repeat"]
    # Check for an explicit manual policy. A link, dry run, missing login,
    # disabled API or lack of previous posts can all stop being a barrier.
    automated = (
        row["auto_approve"] or (row["source_mode"] or row["workspace_mode"]) != "manual"
    )
    stopping = params.get("repeat") == "none" and "local_at" not in params
    if automated:
        if "publishing:control" not in grant.scopes:
            raise PermissionError
        if not stopping:
            raise ValueError("Planning requires manual approval rules")
    try:
        at, wall = await _time(tx, row, args)
        repeat = _rule(command, previous, wall)
        if before == at and previous == repeat:
            raise ValueError("Plan unchanged")
        media = None if stopping else await _suitability(tx, context, row, at)
    except commands.CommandRefused:
        raise ValueError("Invalid time or repeat") from None

    timing, note = await _timing(tx, ws, row, at)
    if automated:
        effects = "End the series. The current Story can still post automatically."
    else:
        effects = (
            "No approval now. A person must approve under current rules. "
            "Rules are checked when due and later changes could allow automatic posting."
        )
        if repeat:
            effects += " The rule applies to this and future occurrences."
        elif previous:
            effects += " End the series after this Story."
    if row["dry_run_mode"]:
        effects += " Dry run is on."
    return dict(
        kind=kind,
        args=args,
        revision=proposals._revision(row, media, timing),
        expected=_expected(row, at, repeat),
        publishing=automated,
        target=label,
        before=_slot(before, row["tz"], previous) if before else "New planned Story",
        after=_slot(at, row["tz"], repeat),
        effects=f"{effects} {note}",
    )


async def verify(tx, grant, proposal, result):
    """A verified receipt needs the exact future occurrence and its entire rule."""
    data = result.data
    intent = data.get("intent_id")
    if (
        not intent
        or data.get("state") != "scheduled"
        or data.get("overridden")
        or intent != proposal["args"].get("intent_id", intent)
    ):
        return False
    row = await readers.row(
        tx,
        f"""
        SELECT i.ig_account_id, i.media_item_id, m.source_id, COALESCE(a.tz,w.tz) AS tz,
               i.approval_mode, i.scheduled_by_user_id, i.schedule_slot_at,
               {intent_ledger.repeat_sql("i.")} AS repeat
          FROM post_intents i
          JOIN workspaces w ON w.id = i.workspace_id
          JOIN media_items m ON m.workspace_id = i.workspace_id AND m.id = i.media_item_id
          JOIN ig_accounts a ON a.workspace_id = i.workspace_id AND a.id = i.ig_account_id
         WHERE i.workspace_id = :ws AND i.id = :intent AND i.origin = 'planned'
           AND i.state = 'scheduled' AND NOT i.cancel_requested
           AND i.schedule_slot_at > clock_timestamp() AND i.provider_account_ref = a.provider_account_ref
           AND i.approval_rule IS NULL AND i.approved_by_user_id IS NULL
           AND i.owner_publication IS NULL AND i.publish_step = 'none'
           AND (i.repeat_at IS NULL OR EXTRACT(second FROM i.repeat_at) = 0)
           AND {intent_ledger.LIVE_ACCOUNT}
        """,
        ws=grant.workspace_id,
        intent=intent,
    )
    return bool(
        row
        and data.get("schedule_slot_at") == row["schedule_slot_at"].isoformat()
        and data.get("tz") == row["tz"]
        and "repeat" in data
        and data["repeat"] == row["repeat"]
        and _expected(row, row["schedule_slot_at"], row["repeat"])
        == proposal["expected"]
    )

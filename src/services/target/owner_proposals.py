"""Review one change under the same locks used to check it again at acceptance.

These functions do not admit a command. Only owner_actions may do that, after
comparing the fresh proposal with the immutable one the owner reviewed.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

from src.services.target import (
    auto_approval,
    commands,
    command_executors,
    ig_credentials,
    intent_ledger,
    owner_targets,
    readers,
    source_policy,
    source_state,
    upcoming,
    vocabulary,
    workspaces,
)


def _domain(operation):
    # Keep the command-specific readback next to the proposal it validates.
    if operation == "preview_destination":
        from src.services.target import owner_destination

        return owner_destination
    if operation == "preview_team":
        from src.services.target import owner_team

        return owner_team
    if operation == "preview_story":
        from src.services.target import owner_moderation

        return owner_moderation
    if operation == "preview_plan":
        from src.services.target import owner_planning

        return owner_planning
    if operation == "preview_source":
        from src.services.target import owner_sources

        return owner_sources
    if operation == "preview_mix":
        from src.services.target import owner_mix

        return owner_mix
    if operation == "preview_workspace":
        from src.services.target import owner_workspace

        return owner_workspace
    if operation == "preview_item":
        from src.services.target import owner_library

        return owner_library
    return None


async def targets(tx, grant, params):
    # Listing clients may materialize the schema's optional null defaults.
    params = {
        k: v
        for k, v in params.items()
        if v is not None or k not in {"account", "item_code"}
    }
    if params.get("kind") == "policies":
        from src.services.target import owner_source_policy

        return await owner_source_policy.targets(tx, grant, params)
    operation = {
        "library": "preview_plan",
        "plans": "preview_plan",
        "queue": "preview_story",
        "catalog": "preview_item",
        "sources": "preview_source",
        "mix": "preview_mix",
    }.get(params.get("kind"))
    return await (_domain(operation) or owner_targets).targets(tx, grant, params)


async def verify_result(tx, grant, operation, proposal, result):
    if domain := _domain(operation):
        return await domain.verify(tx, grant, proposal, result)
    return await verify(tx, grant, proposal)


async def lock_source(tx, grant, name, params):
    # This prefix itself takes the workspace UPDATE lock. Enter it before
    # membership's SHARE. A setting's publishing impact (including inherited
    # TTLs) isn't known until the current values are read under this lock.
    if name.startswith("preview_"):
        await source_state.lock_workspace_sources(tx, workspace_id=grant.workspace_id)


def _revision(*values):
    data = json.dumps(values, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


async def prepare(tx, grant, name, params):
    """Validate after authorization and workspace lock, for preview and apply."""
    if "changes:review" not in grant.scopes:
        raise PermissionError
    if name == "preview_settings":
        if "settings:change" not in grant.scopes:
            raise PermissionError
        proposal = await _settings(tx, grant, params)
    elif name == "preview_publish":
        from src.services.target import owner_publish_review

        proposal = await owner_publish_review.proposal(tx, grant, params)
    elif domain := _domain(name):
        try:
            proposal = await domain.prepare(tx, grant, params)
        except commands.CommandRefused:
            raise ValueError("Unavailable action") from None
    elif name == "preview_reschedule":
        if "stories:reschedule" not in grant.scopes:
            raise PermissionError
        try:
            proposal = await _move(tx, grant, params)
        except commands.CommandRefused:
            raise ValueError("Unavailable time or media") from None
    else:
        raise ValueError("Unknown proposal")
    if (
        name != "preview_publish"
        and proposal["publishing"]
        and "publishing:control" not in grant.scopes
    ):
        raise PermissionError
    if not re.fullmatch(r"ws_[a-zA-Z0-9_-]{1,60}", grant.workspace_ref):
        raise ValueError("Invalid workspace reference")
    proposal["effects"] = f"Workspace {grant.workspace_ref}. " + proposal["effects"]
    if len(proposal["effects"]) > 500:
        raise ValueError("Incomplete change summary")
    return proposal


_CADENCE = frozenset(
    {"tz", "posts_per_day", "posting_hours_start", "posting_hours_end"}
)
_DAYS = frozenset({"skip_ttl_days", "repost_ttl_days"})
_CONTROLS = frozenset({"dry_run_mode", "api_publishing_enabled", "is_paused"})
_SETTINGS = _CADENCE | _DAYS | _CONTROLS | {"approval_mode", "approval_ttl_minutes"}


def _parse(key, raw, account):
    if not isinstance(key, str) or key not in (_CADENCE if account else _SETTINGS):
        raise ValueError("Unsupported setting")
    if not isinstance(raw, str) or not raw:
        raise ValueError("A setting value is required")
    if raw == "inherit":
        value = None
    elif key in _CONTROLS:
        if raw not in ("true", "false"):
            raise ValueError("Expected true or false")
        value = raw == "true"
    elif key == "tz":
        value = owner_targets.zone(raw).key
    elif key == "approval_mode":
        if raw not in vocabulary.APPROVAL_POSITIONS:
            raise ValueError("Unknown approval mode")
        value = raw
    else:
        if not re.fullmatch("0|[1-9][0-9]{0,5}", raw):
            raise ValueError("Expected a whole number")
        value = int(raw)
        if key == "posts_per_day" and not 1 <= value <= 50:
            raise ValueError("Expected 1 to 50 posts")
        if key in {"posting_hours_start", "posting_hours_end"} and value > 23:
            raise ValueError("Expected an hour from 0 to 23")
    if key == "is_paused":
        if value is None:
            raise ValueError("Pause cannot inherit")
        return value
    validate = (
        workspaces.validate_account_settings
        if account
        else workspaces.validate_settings
    )
    try:
        return validate({key: value})[key]
    except workspaces.InvalidWorkspaceArgs:
        raise ValueError("Invalid setting") from None


def _effective(key, value, default):
    if value is None or (key in _DAYS and value == 0):
        return default
    return value


def _description(key, value, default, account):
    effective = _effective(key, value, default)
    if key == "tz":
        owner_targets.zone(effective)
    if key in _DAYS and value == 0:
        return f"{key} = 0 (uses app default {effective})"
    if value is None:
        source = "workspace" if account else "app"
        return f"{key} = {effective} (inherited from {source})"
    if isinstance(value, bool):
        value = str(value).lower()
    return f"{key} = {value}"


def _impact(key, value, previous, default):
    if key == "is_paused":
        if value:
            return False, (
                "Pause scheduling and serving now. In-flight posts may finish. "
                "Planned Stories can expire if the workspace stays paused."
            )
        return True, (
            "Resume now. Due Stories and waiting publish jobs can run, "
            "including automatic posts. Missed Stories may expire."
        )
    if key in _CADENCE:
        return True, (
            "The next slot and planned times stay fixed. Future scheduling uses "
            "the new defaults for accounts without overrides, or the new account "
            "schedule. Automatic posts may run earlier."
        )
    if key == "approval_mode":
        rule = {
            "manual": "Ask a person to approve each Story.",
            "returning": "Automatically approve items previously posted through the API.",
            "auto": "Automatically approve every eligible Story.",
        }[value]
        return value != "manual", (
            f"{rule} Source and item rules take priority. Auto-approval can "
            "post to Instagram. Existing cards stay unchanged."
        )
    if key == "dry_run_mode":
        return True, (
            "New approvals use this mode. Dry runs simulate publishing. With dry "
            "run off, automatic approvals may post to Instagram. Jobs already "
            "approved keep their original mode."
        )
    if key == "api_publishing_enabled":
        if value:
            return True, (
                "API publishing becomes available immediately. Automatic rules "
                "can approve Stories at serving. Pending approvals may post."
            )
        return False, (
            "New Stories require posting by hand. Pending API posts may be "
            "held for review. In-flight posts may finish."
        )
    shorter = _effective(key, value, default) < _effective(key, previous, default)
    if key == "approval_ttl_minutes":
        if shorter:
            return True, (
                "Waiting approvals may expire on the next check. Expiry can "
                "start a repeat sooner, including an automatic post. Future "
                "approvals also use this shorter window."
            )
        return False, "Applies to waiting and future approvals. No Story is approved."
    return shorter, (
        "Changes how long an item stays out of rotation. Existing lock expiry "
        "times stay fixed. A shorter interval can allow earlier automatic reuse."
    )


async def _pending(tx, ws, projected, context):
    """Bind the work a new setting can activate, even while paused.

    The source prefix already holds the workspace, accounts and sources.
    Keep the active items and intents stable through command admission too.
    The revision includes due flags rather than a moving timestamp. Never
    send source, credential, job, item or intent identities to the reviewer.
    """
    accounts = await readers.rows(
        tx,
        f"""SELECT a.id, a.updated_at, a.next_slot_at, a.state,
                   a.state = 'active' AND a.next_slot_at IS NOT NULL AND
                   a.next_slot_at <= statement_timestamp() AS due
              FROM ig_accounts a WHERE a.workspace_id = :ws AND {intent_ledger.LIVE_ACCOUNT}
             ORDER BY a.id""",
        ws=ws,
    )
    sources = await readers.rows(
        tx,
        """SELECT s.id, s.updated_at, s.approval_mode, p.revision
             FROM media_sources s LEFT JOIN instagram_source_policies p
               ON p.workspace_id = s.workspace_id AND p.source_id = s.id
            WHERE s.workspace_id = :ws ORDER BY s.id""",
        ws=ws,
    )
    logins = await readers.rows(
        tx,
        """SELECT id, ig_account_id, state FROM oauth_credentials
            WHERE workspace_id = :ws AND provider = :ig ORDER BY id FOR SHARE""",
        ws=ws,
        ig=vocabulary.PROVIDER_IG_LOGIN,
    )
    # An unminted cadence slot does not identify an item. Bind the cursor,
    # queued plan jobs and source policy, but lock only the items that
    # already have live work. The scheduler decides eligibility at pickup.
    ttl = _effective(
        "approval_ttl_minutes",
        projected["approval_ttl_minutes"],
        projected["defaults"]["approval_ttl_minutes"],
    )
    stories = await readers.rows(
        tx,
        f"""SELECT i.id, i.state, i.updated_at, i.ig_account_id, i.provider_account_ref,
                   i.cancel_requested, i.repeat_unit, i.schedule_slot_at,
                   i.schedule_slot_at <= statement_timestamp() AS due,
                   i.state = 'awaiting_approval' AND i.entered_state_at
                     < statement_timestamp() - make_interval(mins => :ttl) AS expiring,
                   m.id AS item, m.updated_at AS item_version, m.auto_approve,
                   m.link_url IS NOT NULL AS linked, s.approval_mode AS source_mode,
                   EXISTS (SELECT 1 FROM post_intents p WHERE p.workspace_id = :ws
                            AND p.media_item_id = i.media_item_id AND p.state = 'posted'
                            AND p.published_via = 'api') AS returning_item
              FROM media_items m JOIN post_intents i
                ON i.workspace_id = m.workspace_id AND i.media_item_id = m.id
              LEFT JOIN media_sources s ON s.workspace_id = m.workspace_id AND s.id = m.source_id
             WHERE i.workspace_id = :ws AND i.{intent_ledger.NOT_TERMINAL}
             ORDER BY m.id, i.id FOR SHARE OF m, i""",
        ws=ws,
        ttl=ttl,
    )
    holds = await readers.rows(
        tx,
        f"""SELECT l.id, l.updated_at, l.expires_at FROM post_locks l WHERE l.workspace_id = :ws
              AND (l.expires_at IS NULL OR l.expires_at > statement_timestamp())
              AND EXISTS (SELECT 1 FROM post_intents i WHERE i.workspace_id = :ws
                           AND i.media_item_id = l.media_item_id AND i.{intent_ledger.NOT_TERMINAL})
            ORDER BY l.id FOR SHARE OF l""",
        ws=ws,
    )
    jobs = await readers.rows(
        tx,
        """SELECT id, kind, updated_at, state, run_at, run_at <= statement_timestamp() AS due,
                  payload->>'dry_run' AS dry_run, payload->>'slot_at' AS slot_at
             FROM jobs WHERE workspace_id = :ws AND kind IN ('publish_pipeline','plan_slot')
              AND state IN ('ready','leased') AND NOT cancel_requested
            ORDER BY id FOR SHARE""",
        ws=ws,
    )
    active = {
        login["ig_account_id"]
        for login in logins
        if login["state"] == ig_credentials.USABLE_STATE
    }
    due = automatic = 0
    for story in stories:
        if (
            story["state"] not in vocabulary.UNSERVED_STATES
            or story["cancel_requested"]
        ):
            continue
        facts = auto_approval.Facts(
            provider_account_ref=story["provider_account_ref"],
            cancel_requested=False,
            api_publishing_enabled=projected["api_publishing_enabled"],
            dry_run=projected["dry_run_mode"],
            has_login=story["ig_account_id"] in active,
            has_link=story["linked"],
            flagged=story["auto_approve"],
            position=story["source_mode"] or projected["approval_mode"],
            posted_via_api=story["returning_item"],
        )
        due += story["due"]
        automatic += _automation(facts)[0]
    revision = _revision(
        context.past_posts_enabled,
        context.resolved_repost_ttl_days,
        {key: projected[key] for key in _SETTINGS},
        accounts,
        sources,
        logins,
        stories,
        holds,
        jobs,
    )
    summary = (
        f"Active Stories total {len(stories)} ({due} due, {automatic} with auto rules, "
        f"{sum(s['state'] == 'approved' for s in stories)} approved, "
        f"{sum(s['expiring'] for s in stories)} expiring). "
        f"Due cadence slots total {sum(a['due'] for a in accounts)}. "
        f"Pending jobs total {len(jobs)}. Future slots use item eligibility at pickup."
    )
    return revision, summary


async def _settings(tx, grant, params):
    account = "target" in params
    if params.keys() - {"setting", "value", "target"}:
        raise ValueError("Unexpected setting arguments")
    key = params.get("setting")
    value = _parse(key, params.get("value"), account)
    if key == "tz" and value is not None:
        valid = await readers.row(tx, "SELECT fn_safe_tz(:tz) = :tz AS valid", tz=value)
        if not valid["valid"]:
            raise ValueError("Unknown zone")
    workspace = await workspaces.get_workspace(tx, workspace_id=grant.workspace_id)
    if not workspace:
        raise ValueError("Workspace unavailable")
    args = {"settings": {key: value}}
    context = None
    if account:
        # Every account change affects cadence. Enter the common prefix before
        # locking even the one account (source_state orders accounts by id).
        context = await source_policy.suitability_context(
            tx, workspace_id=grant.workspace_id
        )
        row = await owner_targets.resolve(tx, grant, "accounts", params["target"])
        kind = "account_settings_change"
        args["ig_account_id"] = str(row["id"])
        default = workspace[key]
        target = owner_targets.label(row)
    else:
        row = workspace
        default = workspace["defaults"].get(key)
        target = "Workspace"
        kind = "settings_change"
        if key == "is_paused":
            kind = "pause_workspace" if value else "resume_workspace"
            args = {}
    previous = row[key]
    if value == previous:
        raise ValueError("Setting is already in effect")
    publishing, effects = _impact(key, value, previous, default)
    work_revision = None
    if publishing:
        if "publishing:control" not in grant.scopes:
            raise PermissionError
        context = context or await source_policy.suitability_context(
            tx, workspace_id=grant.workspace_id
        )
        projected = workspace if account else workspace | {key: value}
        work_revision, summary = await _pending(
            tx, grant.workspace_id, projected, context
        )
        effects += " " + summary
    # These values are part of the worker's reviewed photo identity. Even
    # tightening policy can interrupt a previously confirmed publication.
    queued = []
    if key in {
        "approval_mode",
        "api_publishing_enabled",
        "dry_run_mode",
        "tz",
        "posts_per_day",
        "repost_ttl_days",
    }:
        affected = ""
        selection = {}
        if account:
            affected = " AND i.ig_account_id=:account"
            selection["account"] = args["ig_account_id"]
        elif key in {"tz", "posts_per_day"}:
            affected = f" AND a.{key} IS NULL"
        queued = await readers.rows(
            tx,
            """SELECT i.id FROM post_intents i JOIN ig_accounts a
                 ON a.workspace_id=i.workspace_id AND a.id=i.ig_account_id
                WHERE i.workspace_id=:ws AND i.owner_publication IS NOT NULL
                  AND i.state IN ('approved','publishing')"""
            + affected
            + " ORDER BY i.id FOR SHARE OF i",
            ws=grant.workspace_id,
            **selection,
        )
        if queued:
            effects += f" Reviewed photos affected ({len(queued)}) may stop for review. In-flight posts can finish."
    return dict(
        kind=kind,
        args=args,
        revision=_revision(
            workspace["updated_at"],
            previous,
            default,
            params.get("target"),
            work_revision,
            queued,
        ),
        publishing=publishing,
        target=target,
        before=_description(key, previous, default, account),
        after=_description(key, value, default, account),
        effects=effects,
    )


def _automation(facts):
    # A temporary block is not permission to accelerate an automatic post.
    # Even a first-time item can become returning before this Story is served.
    verdict = auto_approval.decide(facts)
    future = auto_approval.decide(facts._replace(posted_via_api=True))
    if verdict.rule:
        note = "Automatic approval can post when due."
    elif verdict.would_be:
        note = {
            "link": "Removing the item link could allow automatic posting.",
            "api_off": "Turning on API publishing could allow automatic posting.",
            "no_login": "Reconnecting Instagram could allow automatic posting.",
        }[verdict.blocked_by]
    elif future.rule or future.would_be:
        note = "An earlier API post of this item can trigger automatic approval."
    else:
        return False, "Current rules require a person to approve."
    return True, note


async def _estimates(tx, ws, account, at, day, exclude=None):
    """One day of the calendar's two projections, with no media fields.

    The calendar uses workspace days, even for an account in another zone.
    As in upcoming.upcoming, read one past each bound and detect truncation.
    """
    bounds = dict(ws=ws, from_date=day, to_date=day + timedelta(days=1))
    cadence = await readers.rows(
        tx,
        f"SELECT ig_account_id, schedule_slot_at FROM ({upcoming._PREDICTED_SQL}) p",
        lead=upcoming.WALK_LEAD_DAYS,
        span_days=1 + upcoming.WALK_LEAD_DAYS + 2,
        lim=upcoming.PREDICTED_MAX + 1,
        **bounds,
    )
    series = await readers.rows(
        tx,
        f"SELECT ig_account_id, schedule_slot_at, intent_id, repeat FROM ({upcoming._REPEATING_SQL}) r",
        lim=upcoming.REPEATING_MAX + 1,
        **bounds,
    )
    if len(cadence) > upcoming.PREDICTED_MAX or len(series) > upcoming.REPEATING_MAX:
        raise ValueError("Incomplete calendar projection")

    def overlaps(slot):
        return slot["ig_account_id"] == account and slot["schedule_slot_at"] == at

    hits = sum(map(overlaps, cadence))
    repeats = sorted(
        (str(s["intent_id"]), s["repeat"])
        for s in series
        if overlaps(s) and s["intent_id"] != exclude
    )
    note = f"Estimated overlaps include {hits} cadence and {len(repeats)} repeat slots."
    return _revision(hits, repeats), note


async def _move(tx, grant, params):
    local = params.get("local_at")
    if (
        params.keys() != {"target", "local_at"}
        or not isinstance(local, str)
        or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}", local)
    ):
        raise ValueError("Expected a target and YYYY-MM-DD HH:MM")
    wall = datetime.fromisoformat(local)
    ws = grant.workspace_id
    # Workspace, accounts, sources and generation locks must precede the
    # media item (including its link/auto flag) and the intent itself.
    context = await source_policy.suitability_context(tx, workspace_id=ws)
    row = await owner_targets.resolve(tx, grant, "stories", params["target"])
    tz = owner_targets.zone(row["tz"])
    first = wall.replace(tzinfo=tz)
    if first.utcoffset() != first.replace(fold=1).utcoffset():
        raise ValueError("Skipped or ambiguous local time")
    at = await command_executors._planned_instant(tx, local_at=local, tz=tz.key)
    if first.astimezone(UTC) != at or at == row["schedule_slot_at"]:
        raise ValueError("Time zone mismatch or unchanged slot")
    args = {"intent_id": str(row["id"]), "local_at": local}
    command = commands.Command(
        "reschedule_item", ws, grant.user_id, grant.client.audience, args
    )
    await command_executors._admit_media(
        tx,
        command,
        row | {"_suitability_context": context},
        require_validation=False,
        at=at,
    )
    facts = await auto_approval.facts(tx, workspace_id=ws, intent_id=args["intent_id"])
    if (
        not facts
        or facts.cancel_requested
        or facts.position not in vocabulary.APPROVAL_POSITIONS
    ):
        raise ValueError("Story unavailable")
    publishing, note = _automation(facts)
    timing = await readers.row(
        tx,
        """
        SELECT clock_timestamp() < :at AS future,
               CAST(CAST(:at AS timestamptz) AT TIME ZONE w.tz AS date) AS day,
               ARRAY(SELECT i.id FROM post_intents i
                      WHERE i.workspace_id = w.id AND i.ig_account_id = :acct
                        AND i.schedule_slot_at = :at AND i.state = 'scheduled'
                        AND NOT i.cancel_requested ORDER BY i.id FOR SHARE) AS conflicts
          FROM workspaces w WHERE w.id = :ws
        """,
        ws=ws,
        acct=row["ig_account_id"],
        at=at,
    )
    if not timing["future"]:
        raise ValueError("Slot already due")
    origin = "workspace" if row["inherited"] else "account"
    position = (
        "item flag"
        if facts.flagged
        else ("source " if row["source_mode"] else "workspace ") + facts.position
    )
    overlaps = len(timing["conflicts"])
    noun = "Story" if overlaps == 1 else "Stories"
    if row["is_paused"]:
        forecast = None
        estimates = "No cadence or repeat estimates while paused. It may run on resume or expire."
    else:
        forecast, estimates = await _estimates(
            tx, ws, row["ig_account_id"], at, timing["day"]
        )
    effects = (
        f"Move this Story only in the {origin} zone. "
        f"This account has {overlaps} other {noun} scheduled at this instant. "
        f"{estimates} Approval follows the {position} rule. {note} Rules are checked again when due."
    )
    if facts.dry_run:
        effects += " Dry run is on now. Publishing is simulated in this mode."
    return dict(
        kind="reschedule_item",
        args=args,
        revision=_revision(
            row,
            facts._asdict(),
            context.past_posts_enabled,
            context.resolved_repost_ttl_days,
            timing["conflicts"],
            forecast,
            at,
        ),
        publishing=publishing,
        target=owner_targets.label(row),
        before=owner_targets.slot(row["schedule_slot_at"], tz.key),
        after=owner_targets.slot(at, tz.key),
        effects=effects,
    )


async def verify(tx, grant, proposal):
    """Read back the exact subject in the command transaction, before receipt."""
    kind, args = proposal["kind"], proposal["args"]
    ws = grant.workspace_id
    if kind == "reschedule_item":
        row = await readers.row(
            tx,
            """
            SELECT i.schedule_slot_at, COALESCE(a.tz, w.tz) AS tz
              FROM post_intents i
              JOIN workspaces w ON w.id = i.workspace_id
              JOIN ig_accounts a ON a.workspace_id = i.workspace_id AND a.id = i.ig_account_id
             WHERE i.workspace_id = :ws AND i.id = :id AND i.origin = 'planned'
               AND i.state = 'scheduled' AND i.repeat_unit IS NULL AND NOT i.cancel_requested
               AND i.schedule_slot_at > clock_timestamp()
            """,
            ws=ws,
            id=args["intent_id"],
        )
        return bool(
            row
            and owner_targets.slot(row["schedule_slot_at"], row["tz"])
            == proposal["after"]
        )
    if kind == "account_settings_change":
        row = await readers.row(
            tx,
            "SELECT tz, posts_per_day, posting_hours_start, posting_hours_end"
            " FROM ig_accounts WHERE workspace_id = :ws AND id = :id",
            ws=ws,
            id=args["ig_account_id"],
        )
    elif kind in ("settings_change", "pause_workspace", "resume_workspace"):
        row = await workspaces.get_workspace(tx, workspace_id=ws)
        if kind != "settings_change":
            return bool(row and row["is_paused"] is (kind == "pause_workspace"))
    else:
        return False
    ((key, value),) = args["settings"].items()
    return bool(row and row[key] == value)

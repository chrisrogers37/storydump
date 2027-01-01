"""Read-only discovery and exact, locked resolution of owner change targets.

The same predicate and revision are used both ways. A reference expires on
rotation, a change of the subject or a change to its inherited defaults.
It is a selector only. Authority always comes from the locked grant.
"""

import hashlib
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.services.target import intent_ledger, owner_reads, readers
from src.services.target.owner_inspection import utc_slot


def _reference(versions):
    # Only fixed identifiers and row versions, never a handle or other free
    # text. Compare in SQL so resolving one reference returns at most one row.
    return (
        "encode(sha256(convert_to(concat_ws('|', CAST(:scope AS text),"
        f" {versions}), 'UTF8')), 'hex')"
    )


_ACCOUNT_REF = _reference("a.id, a.updated_at, w.updated_at")
_ACCOUNT = f"""
    SELECT {_ACCOUNT_REF} AS target, a.id, a.handle, a.state,
           a.tz, a.posts_per_day, a.posting_hours_start, a.posting_hours_end,
           w.tz AS default_tz, w.posts_per_day AS default_posts_per_day,
           w.posting_hours_start AS default_posting_hours_start,
           w.posting_hours_end AS default_posting_hours_end
      FROM ig_accounts a JOIN workspaces w ON w.id = a.workspace_id
     WHERE a.workspace_id = :ws AND {intent_ledger.LIVE_ACCOUNT}
"""

_STORY_REF = _reference(
    "i.id, i.updated_at, i.schedule_slot_at, i.ig_account_id, a.updated_at,"
    " m.id, m.updated_at, m.source_id, s.updated_at, p.revision, w.updated_at"
)
_STORY = f"""
    SELECT {_STORY_REF} AS target, i.id, i.media_item_id, i.ig_account_id,
           i.origin, i.schedule_slot_at, i.entered_state_at, i.approval_mode,
           a.handle, a.state, COALESCE(a.tz, w.tz) AS tz, a.tz IS NULL AS inherited,
           s.approval_mode AS source_mode, w.approval_mode AS workspace_mode,
           w.is_paused, w.dry_run_mode
      FROM media_items m
      JOIN post_intents i ON i.media_item_id = m.id AND i.workspace_id = m.workspace_id
      JOIN workspaces w ON w.id = i.workspace_id
      JOIN ig_accounts a ON a.id = i.ig_account_id AND a.workspace_id = i.workspace_id
      LEFT JOIN media_sources s ON s.id = m.source_id AND s.workspace_id = m.workspace_id
      LEFT JOIN instagram_source_policies p ON p.source_id = s.id AND p.workspace_id = s.workspace_id
     WHERE i.workspace_id = :ws AND i.origin = 'planned' AND i.state = 'scheduled'
       AND NOT i.cancel_requested AND i.repeat_unit IS NULL
       AND {intent_ledger.LIVE_ACCOUNT}
"""


def _binds(grant, kind):
    if kind not in ("accounts", "stories"):
        raise ValueError("Unknown target kind")
    permission = "settings:change" if kind == "accounts" else "stories:reschedule"
    if not {"changes:review", permission} <= grant.scopes:
        raise PermissionError
    key = f"{grant.ref}|{grant.generation}|{grant.workspace_id}|{grant.user_id}|{kind}"
    return dict(ws=grant.workspace_id, scope=hashlib.sha256(key.encode()).hexdigest())


def zone(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9_+./-]{1,128}", value
    ):
        raise ValueError("Invalid zone")
    try:
        return ZoneInfo(value)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown zone") from None


def label(row):
    handle = row["handle"] or ""
    account = (
        f"@{handle}"
        if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.]{0,29}", handle)
        else "Instagram account"
    )
    short = row["target"][:12]
    if "schedule_slot_at" in row:
        return f"Story {short} for {account}"
    return f"{account} ({short})"


def slot(at, tz):
    return f"{at.astimezone(zone(tz)):%Y-%m-%d %H:%M:%S} {tz} ({utc_slot(at)})"


def _summary(row):
    if "schedule_slot_at" in row:
        origin = "workspace" if row["inherited"] else "account"
        return f"{slot(row['schedule_slot_at'], row['tz'])}, {origin} zone"

    def setting(key):
        if row[key] is None:
            return str(row["default_" + key]) + " (inherited)"
        return str(row[key])

    zone(row["tz"] or row["default_tz"])
    return (
        f"{setting('tz')}, {setting('posts_per_day')} per day,"
        f" start {setting('posting_hours_start')}, end {setting('posting_hours_end')}"
    )


async def targets(tx, grant, params):
    """One bounded page. No row locks in the read-only discovery transaction."""
    kind = params.get("kind")
    binds = _binds(grant, kind)
    offset, limit = params.get("offset", 0), params.get("limit", 5)
    if (
        params.keys() - {"kind", "offset", "limit"}
        or type(offset) is not int
        or not 0 <= offset < owner_reads.HORIZON
        or type(limit) is not int
        or not 1 <= limit <= owner_reads.PAGE
    ):
        raise ValueError("Invalid window")
    count = min(limit, owner_reads.HORIZON - offset)
    query = (
        _ACCOUNT + " ORDER BY a.id"
        if kind == "accounts"
        else _STORY + " ORDER BY i.schedule_slot_at, i.id"
    )
    rows = await readers.rows(
        tx, query + " LIMIT :lim OFFSET :off", **binds, lim=count + 1, off=offset
    )
    items = [
        dict(target=row["target"], label=label(row), summary=_summary(row))
        for row in rows[:count]
    ]
    end, more = offset + len(items), len(rows) > count
    return dict(
        items=items,
        next_offset=end if more and end < owner_reads.HORIZON else None,
        truncated=more and end == owner_reads.HORIZON,
    )


async def resolve(tx, grant, kind, target):
    """After the workspace lock and, for Stories, the suitability prefix."""
    binds = _binds(grant, kind)
    if not isinstance(target, str) or not re.fullmatch("[a-f0-9]{64}", target):
        raise ValueError("Invalid target")
    query = (
        _ACCOUNT + f" AND {_ACCOUNT_REF} = :ref FOR UPDATE OF a"
        if kind == "accounts"
        else _STORY + f" AND {_STORY_REF} = :ref FOR UPDATE OF m, i"
    )
    row = await readers.row(tx, query, **binds, ref=target)
    if row is None or row["target"] != target:
        raise ValueError("Stale target")
    return row

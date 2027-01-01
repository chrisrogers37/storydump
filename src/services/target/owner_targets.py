"""Read-only discovery and exact, locked resolution of owner change targets.

The same predicate and revision are used both ways. A reference expires on
rotation, a change of the subject or a change to its inherited defaults.
It is a selector only. Authority always comes from the locked grant.
"""

import hashlib
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.config.defaults import DEFAULT_APPROVAL_TTL_MINUTES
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


_ITEM_REF = _reference("m.id,m.updated_at,s.id,s.updated_at,w.updated_at")
_APPROVAL_REF = _reference(
    "m.id,m.updated_at,s.id,s.updated_at,w.updated_at,a.id,a.updated_at,i.id,i.updated_at"
)
_PHOTO_WHERE = """
     WHERE m.workspace_id=:ws AND m.state='available' AND m.media_kind='image'
       AND m.link_url IS NULL AND NOT m.source_projection_redacted
       AND s.state='active' AND s.provider='gdrive'
       AND NOT coalesce((s.config->>'removed')::boolean,false)
       AND drive.state='active'
"""
_PHOTO = """
       m.id AS item_id, m.source_id, m.provider_file_ref,s.config,
       m.updated_at AS item_revision, s.updated_at AS source_revision,
       drive.id AS drive_id,w.is_paused,w.api_publishing_enabled,w.dry_run_mode
      FROM media_items m
      JOIN workspaces w ON w.id=m.workspace_id
      JOIN media_sources s ON s.id=m.source_id AND s.workspace_id=m.workspace_id
      JOIN oauth_credentials drive ON drive.workspace_id=m.workspace_id AND drive.provider='gdrive'
"""
_ITEMS = f"SELECT {_ITEM_REF} AS target," + _PHOTO + _PHOTO_WHERE
_APPROVALS = (
    f"""SELECT {_APPROVAL_REF} AS target,i.id AS intent_id,i.entered_state_at,
       i.schedule_slot_at,a.handle,a.id AS account_id,i.origin,
       """
    + _PHOTO
    + """
      JOIN post_intents i ON i.workspace_id=m.workspace_id AND i.media_item_id=m.id
      JOIN ig_accounts a ON a.workspace_id=m.workspace_id AND a.id=i.ig_account_id
"""
    + _PHOTO_WHERE
    + """
       AND i.state='awaiting_approval' AND NOT i.cancel_requested
       AND i.schedule_slot_at<=clock_timestamp() AND i.repeat_unit IS NULL
       AND a.state='active' AND a.provider_account_ref=i.provider_account_ref
       AND i.publish_step='none' AND i.transit_asset_ref IS NULL AND i.ig_container_id IS NULL
       AND i.entered_state_at>=clock_timestamp()-COALESCE(w.approval_ttl_minutes,:ttl)*interval '1 minute'
       AND NOT EXISTS (SELECT 1 FROM provider_operations o WHERE o.workspace_id=i.workspace_id AND o.intent_id=i.id)
"""
)
_TARGETS = {
    "accounts": (
        _ACCOUNT,
        _ACCOUNT_REF,
        "a.id",
        "a",
        {"settings:change", "stories:publish"},
    ),
    "stories": (
        _STORY,
        _STORY_REF,
        "i.schedule_slot_at,i.id",
        "m,i",
        {"stories:reschedule"},
    ),
    "items": (_ITEMS, _ITEM_REF, "m.id", "m", {"stories:publish"}),
    "approvals": (
        _APPROVALS,
        _APPROVAL_REF,
        "i.entered_state_at,i.id",
        "m,i",
        {"stories:publish"},
    ),
}


def _binds(grant, kind):
    if kind not in _TARGETS:
        raise ValueError("Unknown target kind")
    if "changes:review" not in grant.scopes or not _TARGETS[kind][-1] & grant.scopes:
        raise PermissionError
    key = f"{grant.ref}|{grant.generation}|{grant.workspace_id}|{grant.user_id}|{kind}"
    return dict(
        ws=grant.workspace_id,
        ttl=DEFAULT_APPROVAL_TTL_MINUTES,
        scope=hashlib.sha256(key.encode()).hexdigest(),
    )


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
    if "item_id" in row and "intent_id" not in row:
        return f"Drive photo {row['target'][:12]}"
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
    if "intent_id" in row:
        return f"Awaiting approval since {utc_slot(row['entered_state_at'])}. Review the photo before deciding."
    if "item_id" in row:
        return "Image candidate. Choose a destination and review the photo before deciding."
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
    base, _, order, _, _ = _TARGETS[kind]
    query = base + " ORDER BY " + order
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
    base, selector, _, lock, _ = _TARGETS[kind]
    query = base + f" AND {selector} = :ref FOR UPDATE OF {lock}"
    row = await readers.row(tx, query, **binds, ref=target)
    if row is None or row["target"] != target:
        raise ValueError("Stale target")
    return row

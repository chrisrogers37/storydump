"""Review one Library edit. The command port alone writes the item or its locks."""

import re
from datetime import date, timedelta

from src.services.target import (
    intent_ledger,
    owner_proposals as proposals,
    owner_targets,
    readers,
    source_policy,
    vocabulary,
    workspaces,
)
from src.services.target.owner_inspection import utc_slot


# A rejection or date can change without touching the item itself.
_REF = owner_targets._reference(
    "m.id,m.updated_at,s.id,s.updated_at,w.updated_at,p.revision,g.updated_at,"
    "r.id,r.updated_at,h.id,h.updated_at"
)
_CATALOG = f"""
 SELECT {_REF} AS target, m.id, m.created_at, m.media_kind, m.auto_approve,
        m.link_url IS NOT NULL AS linked, s.provider, w.tz, w.dry_run_mode, w.is_paused,
        COALESCE(s.approval_mode,w.approval_mode) AS inherited,
        r.id AS rejection, h.id AS hold, h.expires_at AS until
   FROM media_items m
   JOIN workspaces w ON w.id=m.workspace_id
   JOIN media_sources s ON s.workspace_id=m.workspace_id AND s.id=m.source_id
   LEFT JOIN instagram_source_policies p ON p.workspace_id=s.workspace_id AND p.source_id=s.id
   LEFT JOIN instagram_past_posts_generations g ON g.workspace_id=s.workspace_id
         AND g.source_id=s.id AND g.id=s.current_authorization_generation_id
   LEFT JOIN post_locks r ON r.workspace_id=m.workspace_id AND r.media_item_id=m.id
         AND r.kind='reject' AND (r.expires_at IS NULL OR r.expires_at>now())
   LEFT JOIN post_locks h ON h.workspace_id=m.workspace_id AND h.media_item_id=m.id
         AND h.kind='seasonal' AND (h.expires_at IS NULL OR h.expires_at>now())
  WHERE m.workspace_id=:ws AND m.state='available' AND NOT m.source_projection_redacted
    AND {workspaces.CONNECTED_SQL}
    AND (s.provider='gdrive' OR (g.lifecycle='active' AND g.id=m.source_data_generation_id))
"""
_TARGETS = {
    "catalog": (_CATALOG, _REF, "m.created_at DESC,m.id", "m", {"library:change"})
}


def _describe(row):
    source = "Drive" if row["provider"] == "gdrive" else "Instagram"
    parts = [
        f"Added {utc_slot(row['created_at'])}",
        "Auto-approve on" if row["auto_approve"] else f"Inherits {row['inherited']}",
        "Has link" if row["linked"] else "No link",
    ]
    if row["rejection"]:
        parts.append("Rejected")
    if row["hold"]:
        parts.append(f"Held until {utc_slot(row['until'])}" if row["until"] else "Held")
    return dict(
        target=row["target"],
        label=f"{source} {row['media_kind']} {workspaces.library_code(row['id'])}",
        summary=". ".join(parts),
    )


async def targets(tx, grant, params):
    return await owner_targets.targets(
        tx, grant, params, registry=_TARGETS, describe=_describe
    )


_PRIVATE_SUFFIXES = (
    ".arpa",
    ".corp",
    ".example",
    ".home",
    ".internal",
    ".invalid",
    ".lan",
    ".local",
    ".localdomain",
    ".localhost",
    ".onion",
    ".test",
    ".localtest.me",
    ".lvh.me",
    ".nip.io",
    ".sslip.io",
)


def _public_link(value):
    """Accept a plain public page address verbatim. Never resolve or fetch it."""
    bad = ValueError("Expected a public HTTPS page without credentials or parameters")
    match = re.fullmatch(r"https://([A-Za-z0-9.-]+)(/[A-Za-z0-9._~/-]*)?", value)
    if not match or len(value) > vocabulary.LINK_URL_MAX:
        raise bad
    host, path = match.groups("")
    labels = host.lower().split(".")
    if (
        len(host) > 253
        or len(labels) < 2
        or not re.fullmatch("[a-z]{2,63}", labels[-1])
        or ("." + host.lower()).endswith(_PRIVATE_SUFFIXES)
        or any(
            not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            or label.startswith("xn--")
            for label in labels
        )
        or "//" in path
        or {".", ".."} & set(path.split("/"))
        or re.search(
            r"(?:^|[./_-])(?:auth|oauth2?|login|join|invite|reset|password|token|secret|key|"
            r"session|callback|sign-?in|signed|signature|credential|verify|magic|bearer|code)(?:[./_-]|$)"
            r"|[a-z0-9]{32,}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
            host + path,
            re.I,
        )
    ):
        raise bad
    # Keep the destination reviewable without turning the receipt into a link.
    summary = f"HTTPS host {host}" + (f", path {path}" if path else "")
    if len(summary) > 200:
        raise bad
    return summary


async def _date(tx, row, value, stories):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    day = date.fromisoformat(value)
    zone = owner_targets.zone(row["tz"])
    timing = await readers.row(
        tx,
        "SELECT CAST(statement_timestamp() AT TIME ZONE :tz AS date) AS today,"
        " CAST(CAST(:day AS date) AS timestamp) AT TIME ZONE :tz AS at",
        day=day,
        tz=zone.key,
    )
    at = timing["at"]
    last = timing["today"] + timedelta(days=vocabulary.PLAN_HORIZON_DAYS)
    if (
        not timing["today"] < day <= last
        or at.astimezone(zone).date() != day
        or any(story["schedule_slot_at"] < at for story in stories)
    ):
        raise ValueError("Unavailable hold date")
    return at


async def prepare(tx, grant, params):
    if not grant.scopes.issuperset({"changes:review", "library:change"}):
        raise PermissionError
    action = params.get("action")
    keys = {"target", "action"}
    if action in ("hold", "set_link"):
        keys.add("value")
    if params.keys() != keys or not all(isinstance(v, str) for v in params.values()):
        raise ValueError("Invalid Library request")
    value = params.get("value")
    ws = grant.workspace_id
    context = await source_policy.suitability_context(tx, workspace_id=ws)
    row = await owner_targets.resolve(
        tx, grant, "catalog", params["target"], registry=_TARGETS
    )
    if row["provider"] == "instagram_past_posts" and not context.past_posts_enabled:
        raise ValueError("Source unavailable")
    # A manual link can block even an approved job. Bind pending work as well
    # as the current source and item rules, including while paused.
    ids = dict(ws=ws, item=row["id"])
    stories = await readers.rows(
        tx,
        f"""SELECT id, updated_at, state, schedule_slot_at, schedule_slot_at<=now() AS due
              FROM post_intents WHERE workspace_id=:ws AND media_item_id=:item
               AND {intent_ledger.NOT_TERMINAL} ORDER BY id FOR SHARE""",
        **ids,
    )
    locks = await readers.rows(
        tx,
        """SELECT id, kind, updated_at, expires_at FROM post_locks
            WHERE workspace_id=:ws AND media_item_id=:item
              AND (expires_at IS NULL OR expires_at>now()) ORDER BY id FOR UPDATE""",
        **ids,
    )
    # Optional lock joins cannot be row-locked by the selector. Check the
    # projection again after acquiring the locks in deterministic order.
    active = {lock["kind"]: lock for lock in locks}
    if (
        active.get("reject", {}).get("id") != row["rejection"]
        or active.get("seasonal", {}).get("id") != row["hold"]
        or active.get("seasonal", {}).get("expires_at") != row["until"]
    ):
        raise ValueError("Item holds changed")
    args = {"media_item_id": str(row["id"])}
    publishing = action in ("allow", "clear_hold", "clear_link", "auto_approve")
    expected = None
    if action == "allow":
        if not row["rejection"]:
            raise ValueError("Item is not rejected")
        kind = "allow_item"
        before, after = "Rejected", "Rejection lifted"
        effects = (
            "Other holds still apply. Rejected Stories and ended series stay ended."
        )
    elif action in ("hold", "clear_hold"):
        kind = "set_item_not_before"
        args["not_before"] = value
        previous = row["until"]
        before = "No date hold"
        if row["hold"]:
            before = (
                f"Held until {utc_slot(previous)}" if previous else "Held indefinitely"
            )
        if action == "hold":
            at = await _date(tx, row, value, stories)
            if previous == at:
                raise ValueError("Hold unchanged")
            expected = utc_slot(at)
            publishing = bool(row["hold"] and (previous is None or at < previous))
            after = f"Hold until {owner_targets.slot(at, row['tz'])}"
        else:
            if not row["hold"]:
                raise ValueError("No date hold")
            after = "No date hold"
        effects = "Changes when this item can return to rotation across accounts. Other holds still apply."
    elif action in ("set_link", "clear_link"):
        kind = "set_item_link"
        args["link_url"] = value
        before = "Link present" if row["linked"] else "No link"
        if value is None:
            after = "No link"
            effects = (
                "Remove the manual link from this item. API publishing can resume."
            )
        else:
            after = _public_link(value)
            effects = (
                "All Stories of this item need a person to add the link. Pending API posts may be held. "
                "The exact URL is saved in the workspace audit and can appear on cards."
            )
        if await _same_link(tx, ids, value):
            raise ValueError("Link unchanged")
    elif action in ("auto_approve", "require_approval"):
        kind = "set_item_auto_approve"
        on = action == "auto_approve"
        if row["auto_approve"] == on:
            raise ValueError("Item rule unchanged")
        if not on and row["inherited"] != "manual":
            raise ValueError("The inherited rule can still approve automatically")
        args["auto_approve"] = on
        before = f"Inherits {row['inherited']}" if on else "Item auto-approval on"
        after = "Item auto-approval on" if on else "Inherit manual approval"
        effects = (
            "Approve eligible Stories automatically from the next use on any account."
            if on
            else "A person must approve future Stories under the current inherited rule."
        )
        effects += " Existing approvals stay unchanged."
        if row["linked"]:
            effects += " The current link blocks API posting."
    else:
        raise ValueError("Unknown Library action")
    if publishing:
        if "publishing:control" not in grant.scopes:
            raise PermissionError
        effects += " Automatic Instagram posts may start or run sooner when eligible."
        if row["is_paused"]:
            effects += " Scheduling is currently paused."
        if row["dry_run_mode"]:
            effects += " Dry run is currently on."
    return dict(
        kind=kind,
        args=args,
        revision=proposals._revision(row, stories, locks),
        expected=expected,
        publishing=publishing,
        target=_describe(row)["label"],
        before=before,
        after=after,
        effects=f"{effects} This item has {len(stories)} active Stories ({sum(s['due'] for s in stories)} due).",
    )


async def _same_link(tx, ids, value):
    row = await readers.row(
        tx,
        "SELECT link_url IS NOT DISTINCT FROM :value AS same FROM media_items"
        " WHERE workspace_id=:ws AND id=:item",
        **ids,
        value=value,
    )
    return bool(row and row["same"])


async def verify(tx, grant, proposal, result):
    """Read the exact item or lock back inside the command savepoint."""
    kind, args = proposal["kind"], proposal["args"]
    ids = dict(ws=grant.workspace_id, item=args["media_item_id"])
    if result.data.get("media_item_id") != args["media_item_id"]:
        return False
    if kind == "set_item_link":
        return await _same_link(tx, ids, args["link_url"])
    if kind == "set_item_auto_approve":
        row = await readers.row(
            tx,
            "SELECT auto_approve FROM media_items WHERE workspace_id=:ws AND id=:item",
            **ids,
        )
        return bool(row and row["auto_approve"] is args["auto_approve"])
    if kind not in ("allow_item", "set_item_not_before"):
        return False
    lock = await readers.row(
        tx,
        "SELECT expires_at FROM post_locks WHERE workspace_id=:ws AND media_item_id=:item"
        " AND kind=:kind AND (expires_at IS NULL OR expires_at>now())",
        **ids,
        kind="reject" if kind == "allow_item" else "seasonal",
    )
    if kind == "allow_item":
        return lock is None and result.data.get("was_rejected") is True
    if args["not_before"] is None:
        return lock is None
    return bool(
        lock
        and lock["expires_at"]
        and utc_slot(lock["expires_at"]) == proposal["expected"]
    )

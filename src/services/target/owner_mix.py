"""Review a configured share or the set of enabled sources. Never change the mix protocol.

Discovery and review only read product state. Use each resource writer's own
pure allocation rules. The owner decision port replays that review under the
same locks before calling apply, then owns the audit and receipt.
"""

import re
from decimal import Decimal
from fractions import Fraction

from src.exceptions.mix import MixInvalid
from src.services.target import (
    category_mix,
    commands,
    instagram_sources,
    owner_change_contract,
    owner_targets,
    readers,
    source_state,
    versioned_mix,
    vocabulary,
    workspaces,
)
from src.services.target.owner_inspection import utc_slot
from src.services.target.owner_proposals import _revision

_REF = owner_targets._reference(
    "s.id,s.updated_at,w.updated_at,w.source_mix_revision,x.id,x.updated_at"
)
_SOURCES = f"""
    SELECT {_REF} AS target, s.id::text AS source_id, s.created_at, s.state,
           s.provider, s.approval_mode, s.source_use_epoch, x.ratio, w.source_mix_mode,
           w.is_paused, w.dry_run_mode, w.api_publishing_enabled
      FROM media_sources s JOIN workspaces w ON w.id=s.workspace_id
      {category_mix._CURRENT_MIX_JOIN}
     WHERE s.workspace_id=:ws AND {workspaces.CONNECTED_SQL}
"""
_ORDER = "s.created_at,s.id"
_TARGETS = {"mix": (_SOURCES, _REF, _ORDER, "s", {"mix:change"})}
_REFUSALS = (
    MixInvalid,
    instagram_sources.PastPostsRefused,
    category_mix.MixConflict,
    category_mix.MixMembershipChange,
    category_mix.MixProtocolRequired,
)


def _authorize(grant):
    if not {"changes:review", "mix:change", "publishing:control"} <= grant.scopes:
        raise PermissionError


def _weight(value):
    if value is None:
        return "Automatic"
    if not value.is_finite() or not 0 <= value <= 1:
        raise ValueError("Invalid weight")
    if not value:
        return "Off"
    # Decimal formatting keeps even a fifty-place third exact.
    digits = format(value, "%")[:-1]
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    return digits + "%"


def _ratio(row):
    value = row["ratio"]
    if row["source_mix_mode"] is None:
        # Protocol 1 is numeric JSON, as in category_mix.mix_view.
        if row["provider"] != "gdrive":
            raise ValueError("Unsupported source")
        return None if value is None else Decimal(str(float(value)))
    if value is None:
        raise ValueError("Incomplete mix")
    return value


def _describe(row):
    provider = "Drive" if row["provider"] == "gdrive" else "Instagram past posts"
    label = f"{provider} {workspaces.source_code(row['source_id'])} added {utc_slot(row['created_at'])}"
    mode = row["source_mix_mode"] or "legacy"
    return dict(
        target=row["target"],
        label=label,
        summary=f"Configured weight {_weight(_ratio(row))} ({mode} mix). Source {row['state']}. Actual shares vary by account.",
    )


async def targets(tx, grant, params):
    return await owner_targets.targets(
        tx, grant, params, registry=_TARGETS, describe=_describe
    )


def _allocate(weights, selected, points, converted):
    """Keep the requested share exact. Round peers by largest remainder."""
    if weights[selected] == Decimal(points) / 10000:
        raise ValueError("Weight is unchanged")
    if converted and (not weights[selected] or points in (0, 10000)):
        raise ValueError("Use enable or disable for a versioned mix")
    result = dict(weights)
    result[selected] = Decimal(points) / 10000
    others = {k: v for k, v in weights.items() if k != selected}
    if points == 10000:
        result.update(dict.fromkeys(others, Decimal(0)))
        return result, "All other sources turn Off."
    peers = {k: Fraction(v) for k, v in others.items() if v}
    rule = "Other explicit weights scale proportionally, rounded to 0.01%."
    if not peers:
        automatic = [k for k, v in others.items() if v is None]
        if not automatic:
            raise ValueError("No other source can take the remaining share")
        if not points:
            return result, "Other Automatic sources keep sharing by file count."
        peers = dict.fromkeys(automatic, 1)
        rule = "Other Automatic sources become explicit and split the rest equally, rounded to 0.01%."
    elif None in others.values():
        rule += " Automatic sources still share by file count."
    total = sum(peers.values())
    remaining = 10000 - points
    quotas = {k: Fraction(remaining * v, total) for k, v in peers.items()}
    rounded = {k: int(q) for k, q in quotas.items()}
    order = sorted(peers, key=lambda k: rounded[k] - quotas[k])
    for k in order[: remaining - sum(rounded.values())]:
        rounded[k] += 1
    if not all(rounded.values()):
        raise ValueError("Rounding would turn off another source")
    result.update({k: Decimal(v) / 10000 for k, v in rounded.items()})
    return result, rule


def _display(rows, weights, mode):
    if mode == "equal" and weights == versioned_mix.equal(weights):
        # A repeating decimal is exact as a share of the enabled set.
        enabled = [
            workspaces.source_code(r["source_id"])
            for r in rows
            if weights[r["source_id"]]
        ]
        off = [
            workspaces.source_code(r["source_id"])
            for r in rows
            if not weights[r["source_id"]]
        ]
        if not enabled:
            return "All sources Off. " + ", ".join(off)
        return (
            "Equal shares among "
            + ", ".join(enabled)
            + (". Off " + ", ".join(off) if off else "")
        )
    parts = [
        f"{workspaces.source_code(r['source_id'])}={_weight(weights[r['source_id']])}"
        for r in rows
    ]
    return ((mode + " ") if mode else "") + ", ".join(parts)


def _legacy_rows(body):
    return [dict(r, ratio=float(r["ratio"])) for r in body["rows"]]


def _project(saved, rows, body):
    if body["protocol_version"] == 2:
        ratios, mode, changed = versioned_mix.plan(saved, rows, body)
        if not changed:
            raise ValueError("Mix is unchanged")
        return ratios, mode
    mix = category_mix.normalize(_legacy_rows(body))
    explicit = {k: Decimal(str(v)) for k, v in mix}
    return {r["source_id"]: explicit.get(r["source_id"]) for r in rows}, None


async def _save(tx, grant, proposal):
    body = proposal["args"]
    ws = grant.workspace_id
    actor = grant.user_id
    if body["protocol_version"] == 2:
        await category_mix.mutate(
            tx,
            workspace_id=ws,
            body=body,
            by_user_id=grant.user_id,
            capability=tx.info.get("past_posts_capability"),
            destination_projection=False,
        )
        if "past_epoch" in proposal:
            # The Instagram membership writer stamps the epoch and writes the
            # allocation without a user column. The owner decision audits the actor.
            actor = None
            updated = await readers.row(
                tx,
                "SELECT source_use_epoch FROM media_sources WHERE workspace_id=:ws AND id=:sid",
                ws=ws,
                sid=body["source_id"],
            )
            transition = await source_state.past_posts_state(
                tx, workspace_id=ws, source_id=body["source_id"]
            )
            if (
                not updated
                or updated["source_use_epoch"] != proposal["past_epoch"] + 1
                or not transition
                or transition.enabled != body["enabled"]
            ):
                raise ValueError("Missing past-posts transition")
    else:
        await category_mix.set_mix(
            tx,
            workspace_id=ws,
            mix=_legacy_rows(body),
            by_user_id=grant.user_id,
        )
    # Read the stored set independently of the response, including the actor.
    state = await versioned_mix.state(tx, ws)
    converted = body["protocol_version"] == 2
    if converted:
        if (
            not versioned_mix.converted(state)
            or state["source_mix_mode"] != proposal["mode"]
            or state["source_mix_revision"] != body["expected_revision"] + 1
        ):
            raise ValueError("Mix revision mismatch")
    elif not versioned_mix.pending(state):
        raise ValueError("Mix protocol mismatch")
    stored = await readers.rows(
        tx,
        """SELECT source_id::text AS source_id, ratio, created_by_user_id::text AS actor
             FROM category_post_case_mix WHERE workspace_id=:ws AND effective_to IS NULL""",
        ws=ws,
    )
    expected = {sid: Decimal(value) for sid, value in proposal["expected"].items()}
    actual = {
        r["source_id"]: r["ratio"] if converted else Decimal(str(float(r["ratio"])))
        for r in stored
    }
    if (
        len(stored) != len(expected)
        or actual != expected
        or any(r["actor"] != actor for r in stored)
    ):
        raise ValueError("Stored weights differ from the review")


async def prepare(tx, grant, params):
    _authorize(grant)
    raw = params.get("percentage")
    action = params.get("action")
    if params.keys() == {"target", "percentage"}:
        if (
            not isinstance(raw, str)
            or not re.fullmatch(r"(?:0|[1-9][0-9]?|100)(?:\.[0-9]{1,2})?", raw)
            or Decimal(raw) > 100
        ):
            raise ValueError(
                "Expected a percentage from 0 to 100 with up to two decimals"
            )
    elif not (
        params.keys() == {"action"}
        and action == "equal"
        or params.keys() == {"action", "target"}
        and action in ("enable", "disable")
    ):
        raise ValueError("Choose a source percentage, enable, disable or equal")
    ws = grant.workspace_id
    await source_state.lock_all_workspace_sources(tx, workspace_id=ws)
    selected = (
        None
        if action == "equal"
        else await owner_targets.resolve(
            tx, grant, "mix", params["target"], registry=_TARGETS
        )
    )
    saved = await versioned_mix.state(tx, ws)
    converted = versioned_mix.converted(saved)
    if not converted and not versioned_mix.pending(saved):
        raise ValueError("Unsupported mix")
    rows = await readers.rows(
        tx,
        _SOURCES + f" ORDER BY {_ORDER} LIMIT :probe",
        **owner_targets._binds(grant, "mix", _TARGETS),
        probe=category_mix.MAX_SOURCES + 1,
    )
    if len(rows) > category_mix.MAX_SOURCES or len(
        {workspaces.source_code(r["source_id"]) for r in rows}
    ) != len(rows):
        raise ValueError("Cannot identify every source")
    weights = {r["source_id"]: _ratio(r) for r in rows}
    before = _display(rows, weights, saved["source_mix_mode"])
    if not rows or (action and not converted):
        raise ValueError("Action requires a versioned mix")
    extra = {}
    membership = None
    body = dict(protocol_version=2 if converted else 1)
    if converted:
        body.update(
            action="save_custom", expected_revision=saved["source_mix_revision"]
        )
    if action == "equal":
        body.update(action="reset_equal")
        rule = "Reset enabled sources to equal shares. Off sources stay Off."
    elif action:
        sid = selected["source_id"]
        enabled = action == "enable"
        body.update(action="set_enabled", source_id=sid, enabled=enabled)
        rule = f"Turn this source {'On' if enabled else 'Off'} and reset enabled sources to equal shares."
        if selected["provider"] == "instagram_past_posts":
            if enabled and not instagram_sources.is_activated(
                tx.info.get("past_posts_capability")
            ):
                raise ValueError("Past posts unavailable")
            membership = await source_state.past_posts_state(
                tx, workspace_id=ws, source_id=sid
            )
            if not membership or membership.removed or membership.enabled == enabled:
                raise ValueError("Past posts unavailable or unchanged")
            extra["past_epoch"] = selected["source_use_epoch"]
            rule += (
                " This can resume Instagram reads."
                if enabled
                else " Stops new reads. In-flight work may finish."
            )
    else:
        proposed, rule = _allocate(
            weights, selected["source_id"], int(Decimal(raw) * 100), converted
        )
        body["rows"] = [
            dict(source_id=k, ratio=versioned_mix.ratio_string(v))
            for k, v in proposed.items()
            if v is not None
        ]
    accounts = await category_mix.destination_accounts(
        tx, workspace_id=ws, summary_probe=vocabulary.LIST_LIMIT_MAX + 1
    )
    if len(accounts) > vocabulary.LIST_LIMIT_MAX:
        raise ValueError("Incomplete destination summary")
    try:
        projected, mode = _project(saved, rows, body)
    except _REFUSALS:
        raise ValueError("Mix unavailable") from None
    if not action and projected != proposed:
        raise ValueError("Review would lose precision")
    after = _display(rows, projected, mode)
    if before == after:
        raise ValueError("Mix is unchanged")
    if not any(projected.values()) and None not in projected.values():
        rule += " No source will supply new automatic picks."
    if (
        max(len(before), len(after)) > owner_change_contract.MIX_DISPLAY
        or not (before + after).isascii()
    ):
        raise ValueError("Complete weights do not fit this review")
    effects = (
        f"{rule} Future picks across the workspace ({len(accounts)} listed accounts) "
        "use eligible sources per account. Past posts serve their origin only. "
        "Existing plans may need review. Automatic posting is possible."
    )
    if (
        membership
        and action == "enable"
        and not (
            membership.assigned
            and membership.generation_id
            and membership.credential_state == "active"
        )
    ):
        effects += " Connection or assignment incomplete."
    if rows[0]["is_paused"]:
        effects += " Workspace paused."
    if rows[0]["dry_run_mode"]:
        effects += " Dry run on."
    if not rows[0]["api_publishing_enabled"]:
        effects += " API posting off."
    return dict(
        kind="mix_change",
        args=body,
        mode=mode,
        expected={
            k: versioned_mix.ratio_string(v)
            for k, v in projected.items()
            if v is not None
        },
        revision=_revision(saved, rows, accounts, membership),
        **extra,
        publishing=True,
        target=_describe(selected)["label"] if selected else "All enabled sources",
        before=before,
        after=after,
        effects=effects,
    )


async def apply(tx, grant, proposal):
    """Called only after the locked owner decision exactly reproduced the review."""
    _authorize(grant)
    try:
        await _save(tx, grant, proposal)
    except (*_REFUSALS, ValueError):
        raise commands.CommandRefused("invalid_args") from None
    return commands.CommandResult("executed", {})

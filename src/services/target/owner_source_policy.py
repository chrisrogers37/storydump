"""Inspect and review the saved policy for one connected past-posts source."""

import re

from src.services.target import (
    commands,
    instagram_sources,
    intent_ledger,
    owner_targets,
    readers,
    source_policy,
    source_state,
    workspaces,
)
from src.services.target.owner_proposals import _revision

_REF = owner_targets._reference(
    "s.id,s.updated_at,w.updated_at,p.revision,s.current_authorization_generation_id"
)
_POLICY = f"""
    SELECT {_REF} AS target, p.*, w.repost_ttl_days, s.state, w.dry_run_mode,
           w.api_publishing_enabled, w.is_paused
      FROM media_sources s JOIN workspaces w ON w.id=s.workspace_id
      JOIN instagram_source_policies p ON p.workspace_id=s.workspace_id AND p.source_id=s.id
     WHERE s.workspace_id=:ws AND s.provider='instagram_past_posts'
       AND {workspaces.CONNECTED_SQL}
"""
_TARGETS = {"policies": (_POLICY, _REF, "s.created_at,s.id", "s,p", {"sources:change"})}


def _show(result):
    policy = result["policy"]
    age = policy["minimum_age_days"]
    effective = result["effective"]["minimum_age_days"]
    credited = "include" if policy["include_credited"] else "exclude"
    unknown = "include" if policy["include_unknown"] else "exclude"
    return (
        f"Minimum age {age} days ({effective} effective). "
        f"Credited posts {credited}. Unknown attribution {unknown}. "
        f"Carousel slides {policy['carousel_slides']}."
    )


def _describe(row):
    try:
        saved = source_policy.project_policy(row, row["repost_ttl_days"])
    except source_policy.PolicyRefused:
        raise ValueError("Unsupported source policy") from None
    return dict(
        target=row["target"],
        label=f"Instagram past posts {workspaces.source_code(row['source_id'])}",
        summary=_show(saved),
    )


async def targets(tx, grant, params):
    if not instagram_sources.is_activated(tx.info.get("past_posts_capability")):
        raise PermissionError
    return await owner_targets.targets(
        tx, grant, params, registry=_TARGETS, describe=_describe
    )


def _value(key, value):
    if isinstance(value, str):
        if key == "minimum_age_days" and re.fullmatch(r"0|[1-9][0-9]{0,4}", value):
            return int(value)
        if key in ("include_credited", "include_unknown") and value in (
            "true",
            "false",
        ):
            return value == "true"
        if key == "carousel_slides" and value in source_policy.CAROUSEL_SLIDES:
            return value
    raise ValueError("Invalid source policy value")


async def prepare(tx, grant, params):
    if not {"publishing:control", "sources:change", "changes:review"} <= grant.scopes:
        raise PermissionError
    if params.keys() != {"target", "action", "value"}:
        raise ValueError("Expected a source policy change")
    ws, key = grant.workspace_id, params["action"]
    value = _value(key, params["value"])
    await source_state.lock_all_workspace_sources(tx, workspace_id=ws)
    row = await owner_targets.resolve(
        tx, grant, "policies", params["target"], registry=_TARGETS
    )
    sid = str(row["source_id"])
    try:
        current = await source_policy.get_policy(
            tx,
            workspace_id=ws,
            source_id=sid,
            capability=tx.info.get("past_posts_capability"),
        )
        if current["policy"][key] == value:
            raise ValueError("Source rule is unchanged")
        updated = current["policy"] | {key: value}
        body = source_policy.validate_update(
            dict(
                schema_version=2,
                expected_revision=current["revision"],
                **{k: updated[k] for k in source_policy.EDITABLE},
            )
        )
        expected = source_policy.project_policy(
            row | updated | dict(schema_version=2, revision=current["revision"] + 1),
            row["repost_ttl_days"],
        )
    except source_policy.PolicyRefused:
        raise ValueError("Source policy unavailable") from None
    active = await readers.rows(
        tx,
        f"""SELECT i.id,i.state,i.updated_at FROM media_items m
              JOIN post_intents i ON i.workspace_id=m.workspace_id AND i.media_item_id=m.id
            WHERE m.workspace_id=:ws AND m.source_id=:sid
              AND i.{intent_ledger.NOT_TERMINAL}
            ORDER BY m.id,i.id FOR SHARE OF m,i""",
        ws=ws,
        sid=sid,
    )
    return dict(
        kind="source_policy_change",
        args=dict(source_id=sid, body=body),
        revision=_revision(row, active),
        publishing=True,
        target=_describe(row)["label"],
        before=_show(current),
        after=_show(expected),
        expected=expected,
        effects=(
            f"Applies to the source account only. Active Stories from this source ({len(active)}) may become ineligible. "
            "Future automatic posts can change. Review attribution rights before including credited or unknown content. "
            "The effective minimum age is at least one day longer than the workspace reuse period."
        ),
    )


async def apply(tx, grant, proposal):
    if not {"publishing:control", "sources:change", "changes:review"} <= grant.scopes:
        raise PermissionError
    args = proposal["args"]
    keys = dict(
        workspace_id=grant.workspace_id,
        source_id=args["source_id"],
        capability=tx.info.get("past_posts_capability"),
    )
    try:
        result = await source_policy.put_policy(tx, **keys, body=args["body"])
        stored = await source_policy.get_policy(tx, **keys)
    except source_policy.PolicyRefused:
        raise commands.CommandRefused("invalid_args") from None
    if stored != proposal["expected"] or result != stored:
        raise commands.CommandRefused("invalid_args")
    return commands.CommandResult("executed", {})

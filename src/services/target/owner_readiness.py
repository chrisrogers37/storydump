"""Owner-only setup counts in one read-only, repeatable-read snapshot."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.services.target import (
    category_mix,
    destination_readiness,
    instagram_sync,
    readers,
    source_policy,
    versioned_mix,
    vocabulary,
    workspaces,
)


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Remedy(StrEnum):
    CONNECT = "Connect an Instagram account."
    RECONNECT = "Reconnect Instagram."
    ADD_SOURCE = "Add a source in the posting mix."
    ENABLE_HISTORY = "Review past posts in the posting mix."
    REVIEW_POLICY = "Review the source policy."
    RETRY = "Check the source sync."
    CHECK_DRIVE = "Check the Drive connection."
    WAIT = "Check again after indexing."
    UNAVAILABLE = "Past posts are unavailable. Check the posting mix."
    MIX = "Review the posting mix."
    COVERAGE = "Check source coverage in the Library."


Destinations = Annotated[int, Field(ge=0, le=vocabulary.LIST_LIMIT_MAX)]
Sources = Annotated[int, Field(ge=0, le=category_mix.MAX_SOURCES)]
Remedies = Annotated[list[Remedy], Field(max_length=len(Remedy))]


class AccountSummary(Closed):
    total: Destinations
    connected: Destinations
    needs_connection: Destinations
    needs_reconnect: Destinations
    inactive: Destinations
    ready: Destinations
    incomplete: Destinations
    unknown: Destinations
    remedies: Remedies


class SourceSummary(Closed):
    total: Sources
    enabled: Sources
    off: Sources
    paused: Sources
    errors: Sources
    unobserved: Sources
    stale: Sources
    partial_coverage: Sources
    unavailable: Sources
    observed_posts: int | None = Field(
        ge=0,
        le=2**63 - 1,
        description="Current Instagram observations, null if unknown",
    )
    remedies: Remedies


class WorkspaceReadiness(Closed):
    state: Literal["empty", "inactive", "off", "ready", "blocked", "partial", "unknown"]
    active: Destinations
    ready: Destinations
    incomplete: Destinations
    unknown: Destinations
    partial_coverage: Destinations
    remedies: Remedies


async def account_summary(session, workspace, args) -> AccountSummary:
    return (await _destinations(session, str(workspace["id"])))[0]


async def source_summary(session, workspace, args) -> SourceSummary:
    return _summarize(await _sources(session, str(workspace["id"])))


async def workspace_readiness(session, workspace, args) -> WorkspaceReadiness:
    return (await _destinations(session, str(workspace["id"])))[1]


@dataclass(frozen=True)
class _Coverage:
    unobserved: bool = False
    stale: bool = False
    partial: bool = False
    unavailable: bool = False
    observed_posts: int | None = None
    remedy: Remedy | None = None

    @property
    def uncertain(self):
        return self.unobserved or self.stale or self.partial or self.unavailable


@dataclass(frozen=True)
class _Sources:
    context: source_policy.SuitabilityContext
    rows: list[dict]
    past_posts: dict[str, dict]


# Only walk flags reach the reader. A Drive cursor can contain names and tokens.
_SOURCES = f"""
SELECT s.id::text AS source_id, s.provider, s.state, x.ratio,
       s.origin_ig_account_id::text AS origin_account_id,
       s.last_sync_success_at, s.next_sync_at,
       CASE WHEN s.provider = 'gdrive' THEN jsonb_build_object(
           'whole', s.sync_checkpoint->'whole',
           'partial', s.sync_checkpoint->'partial',
           'truncated', s.sync_checkpoint->'truncated',
           'current', length(s.sync_checkpoint->>'current') > 0,
           'page_token', length(s.sync_checkpoint->>'page_token') > 0,
           'queue', (s.sync_checkpoint->'queue') <> '[]'::jsonb
       ) END AS sync_checkpoint
FROM media_sources s {category_mix._CURRENT_MIX_JOIN}
WHERE s.workspace_id = :ws AND {workspaces.CONNECTED_SQL}
ORDER BY s.created_at, s.id LIMIT :probe
"""


def _coverage(
    row, progress, context: source_policy.SuitabilityContext, drive_active: bool
) -> _Coverage:
    if row["provider"] == workspaces.GDRIVE_PROVIDER:
        coverage = workspaces._source_coverage(row)
        # The folder freshness rule in landing/src/lib/conditions.ts. A
        # due or in-progress sync can be the first after reconnecting.
        updated, next_try = row["last_sync_success_at"], row["next_sync_at"]
        stale = (
            row["state"] == "active"
            and updated is not None
            and context.evaluated_at - updated >= timedelta(days=2)
            and next_try is not None
            and next_try > context.evaluated_at
        )
        return _Coverage(
            unobserved=updated is None,
            stale=stale,
            partial=coverage in ("partial", None),
            unavailable=not drive_active,
            remedy=Remedy.CHECK_DRIVE
            if not drive_active or coverage == "paused" or stale
            else None,
        )

    # Retained metadata from an older authorization is never a current count.
    observed = workspaces.observed_count(progress.get("observed"))
    unavailable = not context.past_posts_enabled or not progress.get("connected")
    if not context.past_posts_enabled:
        remedy = Remedy.UNAVAILABLE
    elif progress.get("needs_reconnect"):
        remedy = Remedy.RECONNECT
    elif row["state"] == "paused":
        remedy = Remedy.MIX
    elif progress.get("stalled"):
        remedy = Remedy.RETRY
    elif progress.get("indexing"):
        remedy = Remedy.WAIT
    else:
        remedy = None
    return _Coverage(
        unobserved=observed is None,
        stale=bool(progress.get("awaiting_reobservation")),
        partial=bool(
            progress["partial"] or progress.get("carousel_children_truncated")
        ),
        unavailable=unavailable,
        observed_posts=None if unavailable else observed,
        remedy=remedy,
    )


async def _sources(session, ws: str) -> _Sources:
    # This transaction only displays facts. The dashboard's resource and
    # suitability_context both take write locks, even for an ordinary GET.
    context = await source_policy._read_context(session, ws, None)
    saved = await versioned_mix.state(session, ws)
    converted = versioned_mix.converted(saved)
    if not converted and not versioned_mix.pending(saved):
        raise versioned_mix.MixProtocolRequired()
    rows = await readers.rows(
        session, _SOURCES, ws=ws, probe=category_mix.MAX_SOURCES + 1
    )
    if len(rows) > category_mix.MAX_SOURCES:
        raise ValueError("Source summary unavailable")
    drive_active = False
    if any(r["provider"] == workspaces.GDRIVE_PROVIDER for r in rows):
        drive = await workspaces.drive_status(session, workspace_id=ws)
        drive_active = drive["status"] == "active"
    progress = {}
    for row in rows:
        # A missing legacy ratio means Automatic. A converted mix needs a
        # complete set of rows, just as versioned_mix.resource does.
        if converted and row["ratio"] is None:
            raise ValueError("Incomplete mix")
        row["enabled"] = row["ratio"] is None or row["ratio"] > 0
        sid = row["source_id"]
        if row["provider"] == "instagram_past_posts":
            try:
                progress[sid] = await instagram_sync.status(
                    session,
                    source_id=sid,
                    context=context,
                    capability=session.info.get("past_posts_capability"),
                )
            except instagram_sync.PastPostsCheckpointRefused:
                progress[sid] = {"stalled": True, "partial": True}
        row["coverage"] = _coverage(row, progress.get(sid), context, drive_active)
    return _Sources(context, rows, progress)


def _source_remedies(rows):
    remedies = set()
    for row in rows:
        coverage = row["coverage"]
        if row["state"] == "error":
            remedies.add(Remedy.RETRY)
        if coverage.remedy:
            remedies.add(coverage.remedy)
        elif coverage.uncertain:
            remedies.add(Remedy.COVERAGE)
    return remedies


def _summarize(sources: _Sources) -> SourceSummary:
    rows = sources.rows
    coverage = [r["coverage"] for r in rows]
    observations = [
        r["coverage"].observed_posts
        for r in rows
        if r["provider"] == "instagram_past_posts"
    ]
    enabled = [r for r in rows if r["enabled"]]
    remedies = _source_remedies(enabled)
    if not rows:
        remedies.add(Remedy.ADD_SOURCE)
    return SourceSummary(
        total=len(rows),
        enabled=len(enabled),
        off=len(rows) - len(enabled),
        paused=sum(r["state"] == "paused" for r in rows),
        errors=sum(r["state"] == "error" for r in rows),
        unobserved=sum(c.unobserved for c in coverage),
        stale=sum(c.stale for c in coverage),
        partial_coverage=sum(c.partial for c in coverage),
        unavailable=sum(c.unavailable for c in coverage),
        observed_posts=sum(observations)
        if observations and None not in observations
        else None,
        remedies=sorted(remedies),
    )


def _state(guidance, unknown, partial):
    active, ready = guidance["active"], guidance["ready"]
    if guidance["intentional"] == "all_inactive":
        return "inactive"
    if not active:
        return "empty"
    if guidance["intentional"] == "all_sources_off":
        return "off"
    if ready:
        return "partial" if ready < active or partial else "ready"
    return "unknown" if unknown else "blocked"


async def _destinations(session, ws: str) -> tuple[AccountSummary, WorkspaceReadiness]:
    sources = await _sources(session, ws)
    accounts = await category_mix.destination_accounts(
        session, workspace_id=ws, summary_probe=vocabulary.LIST_LIMIT_MAX + 1
    )
    if len(accounts) > vocabulary.LIST_LIMIT_MAX:
        raise ValueError("Account summary unavailable")
    folders = await category_mix.pool_folders(session, workspace_id=ws)
    # A cached item cannot establish readiness after the source loses access.
    available = {
        r["source_id"]
        for r in sources.rows
        if r["enabled"] and not r["coverage"].unavailable
    }
    folders = [r for r in folders if str(r["source_id"]) in available]
    connections = Counter()
    destinations = []
    remedies = set() if accounts else {Remedy.CONNECT}
    partial = unknown = 0
    for account in accounts:
        # Use the same precedence for account setup alone, before a source
        # reconnect can produce a destination-level needs_reconnect as well.
        drawn = category_mix.Pool({}, {})
        connection = category_mix.destination_facts(account, [], {}, drawn)
        status, _, _ = destination_readiness.readiness(connection)
        connected = status == "no_assignable_source"
        connections["connected" if connected else status] += 1
        if connected and folders:
            drawn = await category_mix.pool(
                session,
                workspace_id=ws,
                ig_account_id=account["account_id"],
                context=sources.context,
                folders=folders,
                candidates_only=True,
            )
        facts = category_mix.destination_facts(
            account, sources.rows, sources.past_posts, drawn
        )
        state, _, remedy = destination_readiness.readiness(facts)
        drawing = [
            row
            for row, source in zip(sources.rows, facts.sources, strict=True)
            if source.drawing
        ]
        if connected:
            remedies.update(_source_remedies(drawing))
            uncertain = any(row["coverage"].uncertain for row in drawing)
            partial += uncertain
            if state == "zero_eligible" and all(
                r["state"] == "paused" or r["coverage"].unavailable for r in drawing
            ):
                remedy = None
            elif state in ("zero_eligible", "indexing") and uncertain:
                # A positive candidate is evidence. An incomplete or absent
                # observation cannot establish that the source is empty.
                unknown += 1
                state, remedy = "unknown", None
        if remedy:
            remedies.add(Remedy[remedy.upper()])
        destinations.append(
            {"account_id": account["account_id"], "state": state, "remedy": remedy}
        )
    guidance = destination_readiness.guidance(destinations, sources.rows)
    common = dict(
        ready=guidance["ready"],
        incomplete=len(guidance["incomplete"]),
        unknown=unknown,
        remedies=sorted(remedies),
    )
    return (
        AccountSummary(
            total=len(accounts),
            connected=connections["connected"],
            needs_connection=connections["needs_connection"],
            needs_reconnect=connections["needs_reconnect"],
            inactive=connections["inactive"],
            **common,
        ),
        WorkspaceReadiness(
            state=_state(guidance, unknown, partial),
            active=guidance["active"],
            partial_coverage=partial,
            **common,
        ),
    )

"""Owner-only workspace defaults and recent Story outcomes.

Read the transition into the current state, never a provider payload. A person
can settle an ambiguous API attempt as posted and dry runs also enter posted.
"""

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.services.target import audit, owner_access, readers, vocabulary


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Period(Closed):
    value: int = Field(ge=0)
    inherited: bool


class WorkspaceSettings(Closed):
    timezone: str = Field(max_length=128, pattern=r"^[A-Za-z0-9_+./-]+$")
    posts_per_day: int = Field(ge=1, le=50)
    posting_hours_start: int = Field(ge=0, le=23)
    posting_hours_end: int = Field(ge=0, le=23)
    approval_mode: Literal["manual", "returning", "auto"]
    approval_ttl_minutes: Period
    repost_ttl_days: Period
    skip_ttl_days: Period
    paused: bool
    dry_run: bool
    api_publishing_enabled: bool


async def settings(session, workspace, args) -> WorkspaceSettings:
    def period(key):
        value = workspace[key]
        # The skip and repost lock writers also default legacy zero days.
        # Approval uses SQL COALESCE and inherits only on NULL.
        inherited = value is None or (key != "approval_ttl_minutes" and value == 0)
        return Period(
            value=workspace["defaults"][key] if inherited else value,
            inherited=inherited,
        )

    return WorkspaceSettings(
        timezone=workspace["tz"],
        posts_per_day=workspace["posts_per_day"],
        posting_hours_start=workspace["posting_hours_start"],
        posting_hours_end=workspace["posting_hours_end"],
        approval_mode=workspace["approval_mode"],
        approval_ttl_minutes=period("approval_ttl_minutes"),
        repost_ttl_days=period("repost_ttl_days"),
        skip_ttl_days=period("skip_ttl_days"),
        paused=workspace["is_paused"],
        dry_run=workspace["dry_run_mode"],
        api_publishing_enabled=workspace["api_publishing_enabled"],
    )


class Evidence(StrEnum):
    PROVIDER = "Instagram confirmation recorded"
    MEMBER = "API post reported by a member"
    MANUAL = "Posted by hand according to a member"
    SIMULATED = "Dry run only"
    REVIEW = "Needs review"
    UNCERTAIN = "Publishing outcome uncertain"
    PENDING = "Pending"
    UNKNOWN = "No confirmed outcome"


def _evidence(row):
    state = row["state"]
    if state == "posted":
        if row["published_via"] == "manual":
            return Evidence.MANUAL
        if row["published_via"] == "dry_run":
            return Evidence.SIMULATED
        if row["published_via"] == "api" and row["publish_step"] == "effect_confirmed":
            if row["actor_kind"] == "user" and row["from_state"] == "review_required":
                return Evidence.MEMBER
            if row["actor_kind"] == "system" and row["from_state"] in (
                "publishing",
                "publishing_ambiguous",
            ):
                return Evidence.PROVIDER
        return Evidence.UNKNOWN
    if state == "review_required":
        return Evidence.REVIEW
    if state == "publishing_ambiguous" or row["publish_step"] == "publish_called":
        return Evidence.UNCERTAIN
    if state in vocabulary.TERMINAL_STATES:
        return Evidence.UNKNOWN
    return Evidence.PENDING


def utc_slot(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Missing time zone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


REVIEW_PAGE = owner_access.WEB_ORIGIN + "/dashboard/story-review#"


def review_link(workspace_ref, story_id):
    # A locator, never authorization. The two clients get distinct links.
    # No account, intent, connection or tenant ID is disclosed.
    prefix = hashlib.sha256(workspace_ref.encode()).hexdigest()[:32]
    story = hashlib.sha256(f"{workspace_ref}|{story_id}".encode()).hexdigest()[:32]
    return REVIEW_PAGE + prefix + story


EVIDENCE_JOIN_SQL = f"""
          LEFT JOIN LATERAL (
            SELECT e.from_state, e.actor_kind, e.to_state FROM audit_events e
             WHERE i.state = 'posted' AND i.published_via = 'api'
               AND e.workspace_id = i.workspace_id
               AND e.entity_kind = 'post_intent' AND e.entity_id = i.id
               AND {audit.moved("e")}
             ORDER BY e.id DESC LIMIT 1
          ) a ON a.to_state = i.state
"""


async def recent_rows(session, workspace_id, *, offset, limit):
    """Internal history with one lookahead row. Only recent projects a response."""
    # Limit before looking up audit evidence. The most recent actual movement
    # is authoritative. A later note or same-state edit is not a transition.
    return await readers.rows(
        session,
        f"""
        SELECT i.id, i.state, i.origin, i.schedule_slot_at, i.entered_state_at,
               i.published_via, i.publish_step, a.from_state, a.actor_kind
          FROM (
            SELECT id, workspace_id, state, origin, schedule_slot_at,
                   entered_state_at, published_via, publish_step
              FROM post_intents
             WHERE workspace_id = :ws
             ORDER BY entered_state_at DESC, id DESC
             LIMIT :lim OFFSET :off
          ) i
          {EVIDENCE_JOIN_SQL}
         ORDER BY i.entered_state_at DESC, i.id DESC
        """,
        ws=str(workspace_id),
        lim=limit + 1,
        off=offset,
    )


async def recent(session, workspace_id, *, workspace_ref, offset, limit):
    rows = await recent_rows(session, workspace_id, offset=offset, limit=limit)
    return [
        dict(
            state=row["state"],
            origin=row["origin"],
            scheduled_at=utc_slot(row["schedule_slot_at"]),
            state_since=utc_slot(row["entered_state_at"]),
            evidence=_evidence(row),
            review_url=review_link(workspace_ref, row["id"]),
        )
        for row in rows[:limit]
    ], len(rows) > limit

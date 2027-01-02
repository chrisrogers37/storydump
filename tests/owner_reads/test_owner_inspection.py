"""Fictional owner answers. No content or private identifiers on either wire."""

import json
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from src.services.target import owner_inspection as inspect
from src.services.target import owner_reads as reads
from src.services.target.owner_inspection import Evidence

WORKSPACE = {
    "id": "private-workspace",
    "name": "private-name",
    "tz": "America/New_York",
    "posts_per_day": 4,
    "posting_hours_start": 20,
    "posting_hours_end": 2,
    "approval_mode": "returning",
    "skip_ttl_days": 3,
    "repost_ttl_days": None,
    "approval_ttl_minutes": 42,
    "defaults": {"skip_ttl_days": 1, "repost_ttl_days": 14, "approval_ttl_minutes": 30},
    "is_paused": False,
    "dry_run_mode": True,
    "api_publishing_enabled": False,
}


async def test_settings_distinguish_inheritance_from_stored_values():
    value = await inspect.settings(None, WORKSPACE, None)
    assert value.model_dump() == {
        "timezone": "America/New_York",
        "posts_per_day": 4,
        "posting_hours_start": 20,
        "posting_hours_end": 2,
        "approval_mode": "returning",
        "skip_ttl_days": {"value": 3, "inherited": False},
        "repost_ttl_days": {"value": 14, "inherited": True},
        "approval_ttl_minutes": {"value": 42, "inherited": False},
        "paused": False,
        "dry_run": True,
        "api_publishing_enabled": False,
    }


async def test_legacy_zero_days_use_lock_defaults_but_zero_minutes_is_explicit():
    value = await inspect.settings(
        None,
        WORKSPACE | dict(skip_ttl_days=0, repost_ttl_days=0, approval_ttl_minutes=0),
        None,
    )
    assert value.skip_ttl_days == inspect.Period(value=1, inherited=True)
    assert value.repost_ttl_days == inspect.Period(value=14, inherited=True)
    assert value.approval_ttl_minutes == inspect.Period(value=0, inherited=False)


@pytest.mark.parametrize(
    "key,value",
    [("tz", "Private\ntext"), ("approval_mode", "unknown"), ("posts_per_day", True)],
)
async def test_bad_settings_cannot_become_free_text(key, value):
    with pytest.raises(ValidationError):
        await inspect.settings(None, WORKSPACE | {key: value}, None)


@pytest.mark.parametrize(
    "state,via,step,actor,source,expected",
    [
        (
            "posted",
            "api",
            "effect_confirmed",
            "system",
            "publishing",
            Evidence.PROVIDER,
        ),
        (
            "posted",
            "api",
            "effect_confirmed",
            "system",
            "publishing_ambiguous",
            Evidence.PROVIDER,
        ),
        (
            "posted",
            "api",
            "effect_confirmed",
            "user",
            "review_required",
            Evidence.MEMBER,
        ),
        ("posted", "api", "effect_confirmed", None, None, Evidence.UNKNOWN),
        ("posted", "api", "effect_confirmed", "user", "publishing", Evidence.UNKNOWN),
        (
            "posted",
            "api",
            "effect_confirmed",
            "system",
            "review_required",
            Evidence.UNKNOWN,
        ),
        ("posted", "api", "publish_called", "system", "publishing", Evidence.UNKNOWN),
        ("posted", None, "effect_confirmed", "system", "publishing", Evidence.UNKNOWN),
        ("posted", "manual", "none", None, None, Evidence.MANUAL),
        ("posted", "dry_run", "effect_confirmed", None, None, Evidence.SIMULATED),
        (
            "publishing_ambiguous",
            None,
            "publish_called",
            None,
            None,
            Evidence.UNCERTAIN,
        ),
        ("review_required", None, "publish_called", None, None, Evidence.REVIEW),
        ("cancelled", None, "publish_called", None, None, Evidence.UNCERTAIN),
        ("cancelled", None, "none", None, None, Evidence.UNKNOWN),
        ("failed", None, "none", None, None, Evidence.UNKNOWN),
        ("scheduled", None, "none", None, None, Evidence.PENDING),
    ],
)
def test_what_the_ledger_proves(state, via, step, actor, source, expected):
    row = dict(
        state=state,
        published_via=via,
        publish_step=step,
        actor_kind=actor,
        from_state=source,
    )
    assert inspect._evidence(row) is expected


@pytest.mark.parametrize(
    "offset,limit,end,more",
    [(0, 10, 10, True), (198, 10, None, True), (198, 1, None, False)],
)
async def test_history_page_limits_and_minimal_projection(
    monkeypatch, offset, limit, end, more
):
    count = min(limit, reads.HORIZON - offset)
    row = dict(
        state="publishing_ambiguous",
        origin="cadence",
        entered_state_at=datetime(
            2027, 1, 2, 0, 1, 2, 345678, tzinfo=timezone(timedelta(hours=2))
        ),
        schedule_slot_at=datetime(2027, 1, 1, 22, 0, 0, 123456, tzinfo=UTC),
        publish_step="publish_called",
        id="private-story",
        last_error="private-error",
        actor_user_id="private-actor",
        caption="private-caption",
    )
    fetch = AsyncMock(return_value=[row] * (count + int(more)))
    monkeypatch.setattr(inspect.readers, "rows", fetch)
    op = reads.INSPECTION_BY_NAME["story_history"]
    value = await op.read(
        None,
        WORKSPACE,
        reads.Window(workspace="ws_selected", offset=offset, limit=limit),
    )
    assert fetch.await_args.kwargs == dict(
        ws=WORKSPACE["id"], lim=count + 1, off=offset
    )
    assert value.next_offset == end
    assert value.truncated is (more and end is None)
    assert len(value.stories) == count
    link = value.stories[0].review_url
    assert link.startswith("https://storydump.app/dashboard/story-review#")
    assert link == inspect.review_link("ws_selected", row["id"])
    assert link != inspect.review_link("ws_selected", "other-story")
    assert link != inspect.review_link("ws_other", row["id"])
    assert value.stories[0].state_since == "2027-01-01T22:01:02.345678Z"
    payload = json.dumps(
        reads.vocabulary.envelope(op.name, value.model_dump(mode="json"))
    )
    assert "private" not in payload and len(payload.encode()) <= reads.MAX_RESULT_BYTES


def test_missing_timezone_is_not_guessed():
    with pytest.raises(ValueError):
        inspect.utc_slot(datetime(2026, 12, 31))

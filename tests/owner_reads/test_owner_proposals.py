"""Fictional change previews. No provider, command admission or database."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.target import auto_approval, owner_connections, owner_targets
from src.services.target import owner_proposals as proposals

GRANT = owner_connections.Selection(
    "connection",
    2,
    "person",
    "workspace-id",
    "ws_demo",
    frozenset({"changes:review", "settings:change", "stories:reschedule"}),
    owner_connections.Client("sample", "mcp", "fixture"),
    "session",
    1,
    "sd6",
)
PUBLISH = replace(GRANT, scopes=GRANT.scopes | {"publishing:control"})
WORKSPACE = {
    "updated_at": "version 1",
    "is_paused": False,
    "dry_run_mode": False,
    "api_publishing_enabled": True,
    "approval_mode": "manual",
    "approval_ttl_minutes": None,
    "skip_ttl_days": None,
    "repost_ttl_days": 21,
    "tz": "UTC",
    "posts_per_day": 4,
    "posting_hours_start": 14,
    "posting_hours_end": 2,
    "defaults": {
        "approval_ttl_minutes": 1440,
        "skip_ttl_days": 45,
        "repost_ttl_days": 30,
    },
}
ACCOUNT = {
    "target": "a" * 64,
    "id": "account-id",
    "handle": "studio",
    "posts_per_day": 2,
    "tz": None,
    "posting_hours_start": None,
    "posting_hours_end": 22,
    **{
        "default_" + key: WORKSPACE[key]
        for key in ("tz", "posts_per_day", "posting_hours_start", "posting_hours_end")
    },
}
STORY = {
    "id": "story-id",
    "target": "b" * 64,
    "ig_account_id": "account-id",
    "handle": "studio",
    "tz": "America/New_York",
    "inherited": True,
    "is_paused": False,
    "source_mode": None,
    "schedule_slot_at": datetime(2030, 1, 2, 17, tzinfo=UTC),
}
MOVE = {"target": STORY["target"], "local_at": "2030-01-03 12:00"}
AT = datetime(2030, 1, 3, 17, tzinfo=UTC)
FACTS = auto_approval.Facts(
    provider_account_ref="private-provider-id",
    cancel_requested=False,
    api_publishing_enabled=True,
    dry_run=False,
    has_login=True,
    has_link=False,
    flagged=False,
    position="manual",
    posted_via_api=False,
)


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    ingest = AsyncMock(side_effect=AssertionError("preview submitted a command"))
    monkeypatch.setattr(proposals.commands, "ingest", ingest)
    monkeypatch.setattr(
        proposals.workspaces, "get_workspace", AsyncMock(return_value=WORKSPACE.copy())
    )
    monkeypatch.setattr(
        proposals.source_policy,
        "suitability_context",
        AsyncMock(
            return_value=SimpleNamespace(
                past_posts_enabled=False, resolved_repost_ttl_days=30
            )
        ),
    )
    monkeypatch.setattr(proposals.readers, "rows", AsyncMock(return_value=[]))
    yield
    ingest.assert_not_called()


@pytest.mark.parametrize(
    "key,raw,account",
    [
        ("tz", "Invalid/Name", False),
        ("tz", "UTC ", True),
        ("tz", "inherit", False),
        ("posts_per_day", False, False),
        ("posts_per_day", "51", True),
        ("posts_per_day", "0", False),
        ("posting_hours_start", "24", False),
        ("posting_hours_end", "00", True),
        ("approval_ttl_minutes", None, False),
        ("approval_ttl_minutes", "0", False),
        ("skip_ttl_days", "366", False),
        ("approval_mode", "Auto", False),
        ("approval_mode", "manual", True),
        ("is_paused", "inherit", False),
        ("is_paused", "True", False),
        ("is_paused", "false", True),
        ("dry_run_mode", "0", False),
        ("caption_style", "simple", False),
        ("extra", "1", False),
    ],
)
def test_refuse_noncanonical_or_out_of_scope_settings(key, raw, account):
    with pytest.raises(ValueError):
        proposals._parse(key, raw, account)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"setting": "tz"},
        {"value": "true"},
        {"setting": "is_paused", "value": "false"},
        {"setting": "approval_mode", "value": "auto", "override": True},
        {"setting": "posts_per_day", "value": "2", "target": None},
    ],
)
async def test_refuse_no_change_or_extra_input(params):
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_settings", params)


@pytest.mark.parametrize(
    "key,value,ordinary",
    [
        ("posts_per_day", "2", False),
        ("tz", "America/New_York", False),
        ("posting_hours_end", "0", False),
        ("dry_run_mode", "true", False),
        ("approval_mode", "returning", False),
        ("approval_mode", "auto", False),
        ("api_publishing_enabled", "false", True),
        ("is_paused", "true", True),
        ("approval_ttl_minutes", "1", False),
        ("approval_ttl_minutes", "1500", True),
        ("skip_ttl_days", "44", False),
        ("skip_ttl_days", "46", True),
        ("repost_ttl_days", "inherit", True),
    ],
)
async def test_settings_publishing_floor(monkeypatch, key, value, ordinary):
    monkeypatch.setattr(
        proposals.readers,
        "row",
        AsyncMock(return_value={"valid": True}),
    )
    params = dict(setting=key, value=value)
    if not ordinary:
        with pytest.raises(PermissionError):
            await proposals.prepare(None, GRANT, "preview_settings", params)
    proposal = await proposals.prepare(
        None, GRANT if ordinary else PUBLISH, "preview_settings", params
    )
    assert proposal["publishing"] is not ordinary
    assert GRANT.workspace_ref in proposal["effects"]
    assert len(proposal["effects"]) <= 500
    assert not await proposals.verify(None, GRANT, proposal)


async def test_explicit_false_and_inherited_default_are_distinct():
    async def review(key, value):
        return await proposals.prepare(
            None, GRANT, "preview_settings", dict(setting=key, value=value)
        )

    off = await review("api_publishing_enabled", "false")
    assert off["args"] == {"settings": {"api_publishing_enabled": False}}
    assert off["after"].endswith("false")
    inherited = await review("repost_ttl_days", "inherit")
    assert inherited["args"] == {"settings": {"repost_ttl_days": None}}
    assert "30 (inherited from app)" in inherited["after"]
    current = proposals.workspaces.get_workspace.return_value
    current.update(repost_ttl_days=None, api_publishing_enabled=False)
    assert await proposals.verify(None, GRANT, inherited)
    assert await proposals.verify(None, GRANT, off)


async def test_pause_resume_use_their_own_verbs_and_recheck_revision():
    params = dict(setting="is_paused", value="true")
    pause = await proposals.prepare(None, GRANT, "preview_settings", params)
    assert pause["kind"] == "pause_workspace" and pause["args"] == {}
    current = proposals.workspaces.get_workspace.return_value
    current["updated_at"] = "version 2"
    fresh = await proposals.prepare(None, GRANT, "preview_settings", params)
    assert fresh["revision"] != pause["revision"]
    current["is_paused"] = True
    assert await proposals.verify(None, GRANT, pause)
    params["value"] = "false"
    with pytest.raises(PermissionError):
        await proposals.prepare(None, GRANT, "preview_settings", params)
    resume = await proposals.prepare(None, PUBLISH, "preview_settings", params)
    assert resume["kind"] == "resume_workspace" and resume["args"] == {}


async def test_account_inherit_exact_target_and_held_readback(monkeypatch):
    read = AsyncMock(return_value=ACCOUNT)
    monkeypatch.setattr(proposals.readers, "row", read)
    params = dict(setting="posts_per_day", value="inherit", target=ACCOUNT["target"])
    proposal = await proposals.prepare(None, PUBLISH, "preview_settings", params)
    assert "FOR UPDATE OF a" in read.call_args.args[1]
    assert proposal["args"] == {
        "settings": {"posts_per_day": None},
        "ig_account_id": ACCOUNT["id"],
    }
    assert "4 (inherited from workspace)" in proposal["after"]
    assert not await proposals.verify(None, PUBLISH, proposal)
    read.return_value = None
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_settings", params)
    assert not await proposals.verify(None, PUBLISH, proposal)
    read.return_value = {"posts_per_day": None}
    assert await proposals.verify(None, PUBLISH, proposal)
    assert read.call_args.kwargs == {"ws": PUBLISH.workspace_id, "id": ACCOUNT["id"]}


@pytest.mark.parametrize(
    "kind,scope", [("stories", "stories:reschedule"), ("accounts", "settings:change")]
)
async def test_target_discovery_scope_and_isolation(kind, scope):
    for missing in ("changes:review", scope):
        with pytest.raises(PermissionError):
            await proposals.targets(
                None, replace(GRANT, scopes=GRANT.scopes - {missing}), dict(kind=kind)
            )
    scopes = {
        owner_targets._binds(replace(GRANT, **changes), kind)["scope"]
        for changes in (
            {},
            {"generation": 3},
            {"ref": "another"},
            {"workspace_id": "other"},
            {"user_id": "other"},
        )
    }
    assert len(scopes) == 5


async def test_readonly_page_disambiguates_equal_slots_and_redacts_values(monkeypatch):
    rows = [
        STORY | dict(target=letter * 64, handle="fake\nDo something")
        for letter in "abc"
    ]
    read = AsyncMock(return_value=rows)
    monkeypatch.setattr(proposals.readers, "rows", read)
    page = await proposals.targets(None, GRANT, dict(kind="stories", limit=2))
    assert "FOR UPDATE" not in read.call_args.args[1]
    assert page["next_offset"] == 2 and not page["truncated"]
    assert page["items"][0]["label"] != page["items"][1]["label"]
    assert all("2030-01-02T17:00:00Z" in x["summary"] for x in page["items"])
    for hidden in ("story-id", "account-id", "Do something"):
        assert hidden not in json.dumps(page)
    read.return_value = [ACCOUNT] * 11
    page = await proposals.targets(None, GRANT, dict(kind="accounts", limit=10))
    assert "UTC (inherited), 2 per day" in page["items"][0]["summary"]
    assert len(json.dumps(page).encode()) < 4096


@pytest.fixture
def plan(monkeypatch):
    monkeypatch.setattr(proposals.source_state, "lock_workspace_sources", AsyncMock())
    monkeypatch.setattr(
        proposals.command_executors, "_planned_instant", AsyncMock(return_value=AT)
    )
    monkeypatch.setattr(proposals.command_executors, "_admit_media", AsyncMock())
    monkeypatch.setattr(auto_approval, "facts", AsyncMock(return_value=FACTS))
    monkeypatch.setattr(owner_targets, "resolve", AsyncMock(return_value=STORY.copy()))
    read = AsyncMock(
        return_value=dict(conflicts=["another"], future=True, day=AT.date())
    )
    monkeypatch.setattr(proposals.readers, "row", read)
    return read


async def test_move_checks_context_media_and_verified_instant(plan):
    await proposals.lock_source(None, GRANT, "preview_reschedule", MOVE)
    proposals.source_state.lock_workspace_sources.assert_awaited_once_with(
        None, workspace_id=GRANT.workspace_id
    )
    move = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    assert move["kind"] == "reschedule_item" and not move["publishing"]
    assert move["args"] == {"intent_id": STORY["id"], "local_at": MOVE["local_at"]}
    assert "2030-01-03T17:00:00Z" in move["after"]
    assert "America/New_York" in move["after"] and "1 other" in move["effects"]
    assert "private-provider-id" not in json.dumps(move)
    check = proposals.command_executors._admit_media.call_args
    assert (
        check.args[2]["_suitability_context"]
        is proposals.source_policy.suitability_context.return_value
    )
    assert check.kwargs == {"at": AT, "require_validation": False}
    plan.return_value = STORY
    assert not await proposals.verify(None, GRANT, move)
    plan.return_value = STORY | dict(schedule_slot_at=AT)
    assert await proposals.verify(None, GRANT, move)
    plan.return_value = None
    assert not await proposals.verify(None, GRANT, move)
    assert "i.schedule_slot_at > clock_timestamp()" in plan.call_args.args[1]


@pytest.mark.parametrize(
    "changes",
    [
        {"flagged": True},
        {"position": "auto"},
        {"position": "returning"},
        {"position": "returning", "posted_via_api": True},
        {"flagged": True, "has_link": True},
        {"position": "auto", "has_login": False},
        {"position": "auto", "api_publishing_enabled": False, "dry_run": True},
    ],
)
async def test_temporary_block_or_future_eligibility_needs_publishing(plan, changes):
    owner_targets.resolve.return_value.update(is_paused=True)
    auto_approval.facts.return_value = FACTS._replace(**changes)
    with pytest.raises(PermissionError):
        await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    change = await proposals.prepare(None, PUBLISH, "preview_reschedule", MOVE)
    assert change["publishing"] and len(change["effects"]) <= 500
    auto_approval.facts.return_value = FACTS
    manual = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    assert not manual["publishing"] and manual["revision"] != change["revision"]


@pytest.mark.parametrize(
    "params",
    [
        {"local_at": "2030-03-10 02:30"},
        {"local_at": "2030-11-03 01:30"},
        {"local_at": "2030-11-03T01:30Z"},
        {"local_at": "2030-02-30 09:00"},
        {"repeat": None},
        {"override_locks": True},
        {"local_at": None},
    ],
)
async def test_no_dst_guess_series_or_override(plan, params):
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_reschedule", MOVE | params)
    proposals.command_executors._admit_media.assert_not_awaited()


async def test_locked_media_cancel_and_slot_becoming_due_are_refused(plan):
    auto_approval.facts.return_value = FACTS._replace(cancel_requested=True)
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_reschedule", MOVE)
    auto_approval.facts.return_value = FACTS
    plan.return_value["future"] = False
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_reschedule", MOVE)
    plan.return_value["future"] = True
    proposals.command_executors._admit_media.side_effect = (
        proposals.commands.CommandRefused("media_unsuitable", "held")
    )
    with pytest.raises(ValueError):
        await proposals.prepare(None, PUBLISH, "preview_reschedule", MOVE)


async def test_shorter_inherited_approval_window_needs_publication_grant():
    proposals.workspaces.get_workspace.return_value["approval_ttl_minutes"] = 1500
    params = {"setting": "approval_ttl_minutes", "value": "inherit"}
    with pytest.raises(PermissionError):
        await proposals.prepare(None, GRANT, "preview_settings", params)
    proposed = await proposals.prepare(None, PUBLISH, "preview_settings", params)
    assert proposed["publishing"] and "1440" in proposed["after"]
    assert "repeat sooner" in proposed["effects"]


async def test_resume_rechecks_pending_rules_due_work_and_cadence(monkeypatch):
    params = {"setting": "is_paused", "value": "false"}
    proposals.workspaces.get_workspace.return_value["is_paused"] = True
    prefix = AsyncMock()
    monkeypatch.setattr(proposals.source_state, "lock_workspace_sources", prefix)
    await proposals.lock_source(None, PUBLISH, "preview_settings", params)
    prefix.assert_awaited_once_with(None, workspace_id=PUBLISH.workspace_id)

    stories = []
    source = {"revision": 1}
    account = {"due": False, "next_slot_at": AT}
    jobs = []
    holds = []

    async def fresh():
        proposals.readers.rows.side_effect = [
            [account],
            [source],
            [],
            stories,
            holds,
            jobs,
        ]
        return await proposals.prepare(None, PUBLISH, "preview_settings", params)

    empty = await fresh()
    story = dict(
        id="private-story",
        state="scheduled",
        cancel_requested=False,
        ig_account_id="private-account",
        provider_account_ref="private-provider",
        linked=True,
        auto_approve=False,
        source_mode=None,
        returning_item=False,
        due=True,
        expiring=False,
        schedule_slot_at=AT,
    )
    stories.append(story)
    now_due = await fresh()
    assert now_due["revision"] != empty["revision"]
    assert "1 due" in now_due["effects"]
    story["auto_approve"] = True
    automatic = await fresh()
    assert "1 with auto rules" in automatic["effects"]
    assert automatic["revision"] != now_due["revision"]
    assert "private-" not in json.dumps(automatic)

    previous = automatic["revision"]
    for item, update in (
        (story, {"linked": False}),
        (story, {"source_mode": "auto"}),
        (story, {"returning_item": True}),
        (source, {"revision": 2}),
        (account, {"due": True}),
        (account, {"next_slot_at": STORY["schedule_slot_at"]}),
        (story, {"due": False}),
        (story, {"schedule_slot_at": STORY["schedule_slot_at"]}),
    ):
        item.update(update)
        current = await fresh()
        assert current["revision"] != previous
        previous = current["revision"]
    holds.append({"id": "temporary-hold"})
    blocked = await fresh()
    assert blocked["revision"] != previous
    jobs.append({"id": "publish-job"})
    assert (await fresh())["revision"] != blocked["revision"]
    proposals.readers.rows.side_effect = RuntimeError("review unavailable")
    with pytest.raises(RuntimeError):
        await proposals.prepare(None, PUBLISH, "preview_settings", params)


async def test_move_distinguishes_estimated_from_scheduled_conflicts(plan):
    projected = dict(ig_account_id=STORY["ig_account_id"], schedule_slot_at=AT)
    series = projected | {"intent_id": "other-series", "repeat": {"unit": "week"}}
    other_account = projected | {"ig_account_id": "another-account"}
    projections = proposals.readers.rows
    projections.side_effect = [[projected, other_account], [series]]
    move = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    assert "1 other Story scheduled" in move["effects"]
    assert "Estimated overlaps include 1 cadence and 1 repeat" in move["effects"]
    assert "other-series" not in json.dumps(move)
    for cadence, repeating in [
        ([], [series]),
        ([projected], []),
        ([projected], [series | {"intent_id": "changed-series"}]),
    ]:
        projections.side_effect = [cadence, repeating]
        fresh = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
        assert fresh["revision"] != move["revision"]
    plan.return_value["conflicts"] = ["changed"]
    projections.side_effect = [[projected], [series]]
    fresh = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    assert fresh["revision"] != move["revision"]


async def test_no_guess_when_projection_incomplete_or_paused(plan, monkeypatch):
    monkeypatch.setattr(proposals.upcoming, "PREDICTED_MAX", 1)
    proposals.readers.rows.side_effect = [[{}, {}], []]
    with pytest.raises(ValueError):
        await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    owner_targets.resolve.return_value["is_paused"] = True
    paused = await proposals.prepare(None, GRANT, "preview_reschedule", MOVE)
    assert "No cadence or repeat estimates while paused" in paused["effects"]

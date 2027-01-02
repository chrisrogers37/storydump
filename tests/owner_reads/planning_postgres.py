"""Fictional future plans on the private owner cluster. No worker or provider."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import text

from src.services.target import owner_actions as actions, vocabulary, workspaces
from tests.owner_reads import actions_postgres as fixture

cluster = fixture.cluster
store = fixture.store
owner = fixture.owner
planned_story = fixture.planned_story
pytestmark = pytest.mark.asyncio


def _edit(cluster, ws, sql, **params):
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        return db.scalar(text(sql), {"ws": ws, **params})


@pytest.fixture
def video(owner, cluster, planned_story):
    # The planned_story fixture restores its workspace and checks all original rows.
    _, person = owner
    return _edit(
        cluster,
        person.studio,
        """INSERT INTO media_items
               (workspace_id, source_id, content_hash, file_name, media_kind, provider_file_ref)
           SELECT workspace_id, id, 'fake-content', 'private.mov', 'video', 'fake-file'
             FROM media_sources WHERE workspace_id=:ws RETURNING id""",
    )


async def _page(access, grant, kind, **params):
    return await actions.perform(
        access, grant, "change_targets", dict(kind=kind, **params)
    )


async def _new(access, grant, at):
    (account,) = (await _page(access, grant, "accounts"))["items"]
    page = await _page(access, grant, "library", limit=1)
    (item,) = page["items"]
    assert page["next_offset"] == 1 and item["label"].startswith("Drive video ")
    assert "private.mov" not in str(page) and "fake-file" not in str(page)
    return dict(item=item["target"], account=account["target"], local_at=_local(at))


def _local(at):
    return at.strftime("%Y-%m-%d %H:%M")


async def _review(access, grant, **params):
    pending = await actions.perform(access, grant, "preview_plan", params)
    assert pending["state"] == "pending"
    return pending


async def _decide(access, grant, pending, state="verified"):
    assert await actions.perform(
        access, grant, "apply_change", fixture.key(pending)
    ) == pending | {"state": state}


def _read(cluster, grant, item):
    with cluster.admin.connect() as db:
        return db.execute(
            text(
                """SELECT state, approval_mode, schedule_slot_at, repeat_unit,
                          repeat_every, repeat_days, repeat_at, scheduled_by_user_id
                     FROM post_intents WHERE workspace_id=:ws AND media_item_id=:item"""
            ),
            {"ws": grant.workspace_id, "item": item},
        ).one_or_none()


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_confirm_series_move_change_and_stop(
    owner, cluster, planned_story, video, audience
):
    access, person = owner
    grant = await fixture.connect(owner, audience, permission="stories:plan")
    _, start = planned_story
    at = start + timedelta(days=1)
    params = await _new(access, grant, at)
    day = vocabulary.WEEKDAYS[at.weekday()]
    pending = await _review(access, grant, **params, repeat="week", every="2", on=day)
    assert not pending["publishing"] and "automatic" in pending["effects"]
    assert "every 2 weeks" in pending["after"] and _local(at) in pending["after"]
    assert (
        workspaces.library_code(video) in pending["target"]
        and params["account"][:12] in pending["target"]
    )
    assert _read(cluster, grant, video) is None
    assert fixture.evidence(cluster, grant) == (None, 0, 0)
    await _decide(access, grant, pending)
    await _decide(access, grant, pending)
    assert fixture.evidence(cluster, grant) == (None, 1, 1)
    saved = _read(cluster, grant, video)
    assert saved[:7] == (
        "scheduled",
        "manual",
        at,
        "week",
        2,
        [at.isoweekday()],
        at.time(),
    )
    assert str(saved.scheduled_by_user_id) == person.actor.user_id
    with pytest.raises(ValueError):
        await _review(access, grant, **params)

    async def edit(**changes):
        _, series = (await _page(access, grant, "plans"))["items"]
        review = await _review(access, grant, target=series["target"], **changes)
        assert review["before"] == series["summary"]
        await _decide(access, grant, review)
        return _read(cluster, grant, video)

    moved = at + timedelta(days=1, minutes=34)
    assert (await edit(local_at=_local(moved)))[2:7] == (
        moved,
        "week",
        2,
        [moved.isoweekday()],
        moved.time(),
    )
    assert (await edit(repeat="day", every="3"))[2:7] == (
        moved,
        "day",
        3,
        None,
        moved.time(),
    )
    assert (await edit(repeat="none"))[:7] == (
        "scheduled",
        "manual",
        moved,
        None,
        None,
        None,
        None,
    )
    assert fixture.evidence(cluster, grant) == (None, 4, 4)


async def test_exact_one_off_browser_decision_and_target_scope(
    owner, cluster, planned_story, video
):
    access, person = owner
    grant = await fixture.connect(owner, permission="stories:plan", chat=False)
    other = await fixture.connect(owner, "cli", permission="stories:plan")
    _, start = planned_story
    params = await _new(access, grant, start)
    with pytest.raises(ValueError):
        await _review(access, other, **params)
    with pytest.raises(PermissionError):
        await _page(access, grant, "items")
    settings = await fixture.connect(owner, permission="settings:change")
    for kind in ("plans", "library"):
        with pytest.raises(PermissionError):
            await _page(access, settings, kind)
    with pytest.raises(PermissionError):
        await _review(access, settings, **params)

    pending = await _review(access, grant, **params)
    assert pending["confirmation"] == "browser" and "once" in pending["after"]
    assert "1 other" in pending["effects"]
    with pytest.raises(PermissionError):
        await _decide(access, grant, pending)
    done = await actions.browser_decide(
        access, person.actor, person.studio, grant.ref, pending["change_ref"], "apply"
    )
    assert done == pending | {"state": "verified"}
    assert _read(cluster, grant, video)[:7] == (
        "scheduled",
        "manual",
        start,
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize("change", ["item", "source", "lock", "zone", "series"])
async def test_changed_selection_or_policy_invalidates_review(
    owner, cluster, planned_story, video, change
):
    access, person = owner
    grant = await fixture.connect(owner, permission="stories:plan")
    _, start = planned_story
    if change == "series":
        (plan,) = (await _page(access, grant, "plans"))["items"]
        pending = await _review(access, grant, target=plan["target"], repeat="week")
    else:
        pending = await _review(access, grant, **await _new(access, grant, start))
    sql = {
        "item": "UPDATE media_items SET provider_file_ref='different' WHERE workspace_id=:ws AND id=:item",
        "source": "UPDATE media_sources SET approval_mode='auto' WHERE workspace_id=:ws",
        # Still eligible then, but the reviewed lock set has changed.
        "lock": """INSERT INTO post_locks (workspace_id,media_item_id,kind,expires_at)
                   VALUES (:ws,:item,'seasonal',now()+interval '1 hour')""",
        "zone": "UPDATE ig_accounts SET tz='Asia/Tokyo' WHERE workspace_id=:ws",
        "series": """UPDATE post_intents SET repeat_unit='day',repeat_every=1,repeat_at='12:00'
                     WHERE workspace_id=:ws AND state='scheduled'""",
    }[change]
    _edit(cluster, person.studio, sql + " RETURNING id", item=video)
    await _decide(access, grant, pending, "stale")
    assert _read(cluster, grant, video) is None
    assert fixture.evidence(cluster, grant) == (None, 0, 0)


@pytest.mark.parametrize("policy", ["item", "auto", "returning"])
async def test_no_unreviewed_automatic_post_even_if_temporarily_blocked(
    owner, cluster, planned_story, video, policy
):
    access, person = owner
    # The fixture is already in dry-run mode with API publishing off.
    sql = (
        "UPDATE media_items SET auto_approve=true WHERE workspace_id=:ws"
        if policy == "item"
        else "UPDATE media_sources SET approval_mode=:policy WHERE workspace_id=:ws"
    )
    _edit(cluster, person.studio, sql + " RETURNING id", policy=policy)
    _edit(
        cluster,
        person.studio,
        """UPDATE post_intents SET repeat_unit='day', repeat_every=1, repeat_at='12:00'
             WHERE workspace_id=:ws AND state='scheduled' RETURNING id""",
    )
    _, at = planned_story
    for publishing in (False, True):
        grant = await fixture.connect(
            owner, permission="stories:plan", publishing=publishing
        )
        (plan,) = (await _page(access, grant, "plans"))["items"]
        forbidden = ValueError if publishing else PermissionError
        for params in (
            await _new(access, grant, at),
            {"target": plan["target"], "local_at": _local(at - timedelta(hours=2))},
            {"target": plan["target"], "repeat": "week"},
        ):
            with pytest.raises(forbidden):
                await _review(access, grant, **params)
        assert fixture.evidence(cluster, grant) == (None, 0, 0)
        if not publishing:
            with pytest.raises(PermissionError):
                await _review(access, grant, target=plan["target"], repeat="none")
    clear = await _review(access, grant, target=plan["target"], repeat="none")
    assert clear["publishing"] and "can still post automatically" in clear["effects"]
    await _decide(access, grant, clear)
    assert _read(cluster, grant, video) is None


async def test_invalid_time_repeat_selection_and_lock_override_refused(
    owner, cluster, planned_story, video
):
    access, person = owner
    grant = await fixture.connect(owner, permission="stories:plan")
    _, at = planned_story
    params = await _new(access, grant, at)
    off_day = vocabulary.WEEKDAYS[(at.weekday() + 1) % 7]
    for bad in (
        {"target": params["item"]},
        {"override_locks": "true"},
        {"local_at": "now"},
        {"local_at": _local(at - timedelta(days=3))},
        {"local_at": _local(at + timedelta(days=366))},
        {"local_at": _local(at) + "Z"},
        {"every": "2"},
        {"repeat": "none"},
        {"repeat": "day", "every": 1},
        {"repeat": "day", "every": "366"},
        {"repeat": "week", "every": "53"},
        {"repeat": "week", "on": off_day},
        {"repeat": "day", "on": "mon"},
        {"repeat": "week", "on": "mon,mon"},
    ):
        with pytest.raises(ValueError):
            await _review(access, grant, **(params | bad))
    _edit(
        cluster,
        person.studio,
        "INSERT INTO post_locks (workspace_id,media_item_id,kind) VALUES (:ws,:item,'skip') RETURNING id",
        item=video,
    )
    with pytest.raises(ValueError):
        await _review(access, grant, **params)
    assert fixture.evidence(cluster, grant) == (None, 0, 0)


async def test_wrong_rule_rolls_back_the_admission(
    owner, cluster, planned_story, video, monkeypatch
):
    access, _ = owner
    grant = await fixture.connect(owner, permission="stories:plan")
    _, at = planned_story
    pending = await _review(
        access, grant, **await _new(access, grant, at), repeat="week"
    )
    ingest = actions.commands.ingest

    async def wrong_rule(tx, command, **kwargs):
        other = replace(command, args=command.args | {"repeat": {"unit": "day"}})
        return await ingest(tx, other, **kwargs)

    monkeypatch.setattr(actions.commands, "ingest", wrong_rule)
    await _decide(access, grant, pending, "refused")
    assert _read(cluster, grant, video) is None
    assert fixture.evidence(cluster, grant) == (None, 0, 0)


async def test_planned_repeat_edit_keeps_existing_warning_locks(
    owner, cluster, planned_story
):
    access, person = owner
    grant = await fixture.connect(owner, permission="stories:plan")
    (plan,) = (await _page(access, grant, "plans"))["items"]
    await _decide(
        access, grant, await _review(access, grant, target=plan["target"], repeat="day")
    )
    lock = _edit(
        cluster,
        person.studio,
        """INSERT INTO post_locks
       (workspace_id,media_item_id,ig_account_id,kind,expires_at)
       SELECT workspace_id,media_item_id,ig_account_id,'recent',now()+interval '7 days'
         FROM post_intents WHERE workspace_id=:ws AND state='scheduled' RETURNING id""",
    )
    try:
        (plan,) = (await _page(access, grant, "plans"))["items"]
        await _decide(
            access,
            grant,
            await _review(access, grant, target=plan["target"], repeat="week"),
        )
        assert (
            _edit(
                cluster,
                person.studio,
                "SELECT kind FROM post_locks WHERE workspace_id=:ws AND id=:lock",
                lock=lock,
            )
            == "recent"
        )
    finally:
        _edit(
            cluster,
            person.studio,
            "DELETE FROM post_locks WHERE workspace_id=:ws AND id=:lock RETURNING id",
            lock=lock,
        )

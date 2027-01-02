"""Explicit socket-only Library tests with fictional items and no providers."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from src.services.target import owner_actions as actions
from tests.owner_reads import actions_postgres as fixture

cluster = fixture.cluster
store = fixture.store
owner = fixture.owner
planned_story = fixture.planned_story
pytestmark = pytest.mark.asyncio


@pytest.fixture
def item(owner, cluster, planned_story):
    # Keep one reviewable item and one removed item in this private workspace.
    _, person = owner
    intent, _ = planned_story
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        params = {"ws": person.studio, "intent": intent}
        params["item"] = db.scalar(
            text(
                "SELECT media_item_id FROM post_intents WHERE workspace_id=:ws AND id=:intent"
            ),
            params,
        )
        db.execute(
            text(
                "UPDATE media_items SET state='removed' WHERE workspace_id=:ws AND id<>:item"
            ),
            params,
        )

    def query(sql):
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            result = db.execute(text(sql), params)
            if result.returns_rows:
                return result.scalar_one_or_none()

    return query


async def _target(access, grant):
    page = await actions.perform(access, grant, "change_targets", {"kind": "catalog"})
    (choice,) = page["items"]
    assert "fixture" not in str(page) and "https:" not in str(page)
    return choice["target"]


async def _preview(access, grant, action, **params):
    target = await _target(access, grant)
    pending = await actions.perform(
        access, grant, "preview_item", dict(target=target, action=action, **params)
    )
    assert pending["state"] == "pending" and pending["target"].startswith("Drive ")
    return pending


async def _apply(access, grant, review, state="verified"):
    assert await actions.perform(
        access, grant, "apply_change", fixture.key(review)
    ) == review | {"state": state}


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_exact_public_link_prior_link_private_and_replay(
    owner, cluster, item, audience
):
    access, _ = owner
    grant = await fixture.connect(
        owner, audience, permission="library:change", publishing=True
    )
    link = "https://example.org/Launch/July-4"
    get_link = "SELECT link_url FROM media_items WHERE workspace_id=:ws AND id=:item"
    item(
        "UPDATE media_items SET link_url='https://example.org/hidden' WHERE workspace_id=:ws AND id=:item"
    )
    pending = await _preview(access, grant, "set_link", value=link)
    assert "hidden" not in str(pending) and "audit" in pending["effects"]
    assert "example.org" in pending["after"] and "/Launch/July-4" in pending["after"]
    assert item(get_link).endswith("/hidden") and not pending["publishing"]
    await _apply(access, grant, pending)
    await _apply(access, grant, pending)
    assert item(get_link) == link and fixture.evidence(cluster, grant) == (None, 1, 1)
    clear = await _preview(access, grant, "clear_link")
    assert clear["publishing"] and "/Launch/" not in str(clear)
    await _apply(access, grant, clear)
    assert item(get_link) is None


async def test_library_scope_reference_and_link_validation(owner, cluster, item):
    access, _ = owner
    with pytest.raises(PermissionError):
        await _target(access, await fixture.connect(owner))
    grant = await fixture.connect(owner, permission="library:change")
    other = await fixture.connect(owner, "cli", permission="library:change")
    target = await _target(access, grant)
    params = {"target": target, "action": "set_link"}
    with pytest.raises(ValueError):
        await actions.perform(
            access, other, "preview_item", params | {"value": "https://example.org"}
        )
    for value in (
        "http://example.org",
        " https://example.org",
        "https://user@example.org",
        "https://127.0.0.1",
        "https://dev.local",
        "https://127.0.0.1.nip.io",
        "https://localhost",
        "https://example.org:8000",
        "https://example.org/?ref=fictional",
        "https://example.org/#fragment",
        "https://example.org/join/fictional",
        "https://example.org/%2F",
        "https://example.org/../private",
    ):
        with pytest.raises(ValueError) as error:
            await actions.perform(
                access, grant, "preview_item", params | {"value": value}
            )
        assert value not in str(error.value)
    for bad in (
        params,
        params | {"action": "clear_link", "value": "unused"},
        params | {"action": "other"},
    ):
        with pytest.raises(ValueError):
            await actions.perform(access, grant, "preview_item", bad)
    assert fixture.evidence(cluster, grant) == (None, 0, 0)


async def test_date_and_rejection_independent_with_no_early_reuse(
    owner, item, planned_story
):
    access, _ = owner
    ordinary = await fixture.connect(owner, permission="library:change")
    grant = await fixture.connect(
        owner, "cli", permission="library:change", publishing=True
    )
    _, start = planned_story
    day = start.date()
    earlier = (day - timedelta(days=1)).isoformat()
    active = (
        "SELECT count(*) FROM post_locks WHERE workspace_id=:ws AND media_item_id=:item"
        " AND (expires_at IS NULL OR expires_at>now())"
    )
    item(
        "INSERT INTO post_locks (workspace_id,media_item_id,kind) VALUES (:ws,:item,'reject')"
    )
    with pytest.raises(ValueError):
        await _preview(
            access, ordinary, "hold", value=(day + timedelta(days=1)).isoformat()
        )
    hold = await _preview(access, ordinary, "hold", value=day.isoformat())
    assert (
        not hold["publishing"]
        and day.isoformat() in hold["after"]
        and item(active) == 1
    )
    await _apply(access, ordinary, hold)
    assert item(active) == 2
    outdated = await _preview(access, grant, "clear_hold")
    item(
        "UPDATE post_locks SET expires_at=expires_at+interval '1 hour'"
        " WHERE workspace_id=:ws AND media_item_id=:item AND kind='seasonal'"
    )
    await _apply(access, grant, outdated, "stale")
    assert item(active) == 2
    for action, params in (
        ("allow", {}),
        ("clear_hold", {}),
        ("hold", {"value": earlier}),
    ):
        with pytest.raises(PermissionError):
            await _preview(access, ordinary, action, **params)
    for action, params, remaining in (
        ("allow", {}, 1),
        ("hold", {"value": earlier}, 1),
        ("clear_hold", {}, 0),
    ):
        review = await _preview(access, grant, action, **params)
        assert review["publishing"]
        await _apply(access, grant, review)
        assert item(active) == remaining


async def test_item_rule_and_stale_inheritance(owner, item, cluster):
    access, _ = owner
    ordinary = await fixture.connect(owner, permission="library:change")
    grant = await fixture.connect(
        owner, "cli", permission="library:change", publishing=True
    )
    read = "SELECT auto_approve FROM media_items WHERE workspace_id=:ws AND id=:item"
    with pytest.raises(PermissionError):
        await _preview(access, ordinary, "auto_approve")
    item(
        "UPDATE media_items SET link_url='https://example.org' WHERE workspace_id=:ws AND id=:item"
    )
    with pytest.raises(PermissionError):
        await _preview(access, ordinary, "clear_link")
    pending = await _preview(access, grant, "auto_approve")
    assert pending["publishing"] and item(read) is False
    item(
        "UPDATE post_intents SET schedule_slot_at=schedule_slot_at+interval '1 hour' WHERE workspace_id=:ws AND id=:intent"
    )
    await _apply(access, grant, pending, "stale")
    assert fixture.evidence(cluster, grant) == (None, 0, 0)
    await _apply(access, grant, await _preview(access, grant, "auto_approve"))
    assert item(read) is True
    off = await _preview(access, ordinary, "require_approval")
    item("UPDATE media_sources SET approval_mode='auto' WHERE workspace_id=:ws")
    await _apply(access, ordinary, off, "stale")
    with pytest.raises(ValueError):
        await _preview(access, ordinary, "require_approval")
    item("UPDATE media_sources SET approval_mode='manual' WHERE workspace_id=:ws")
    await _apply(access, ordinary, await _preview(access, ordinary, "require_approval"))
    assert item(read) is False

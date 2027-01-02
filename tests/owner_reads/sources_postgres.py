"""Review fictional Drive sources on the private socket-only owner fixture."""

import pytest
from sqlalchemy import text

from src.services.target import owner_actions as actions
from tests.owner_reads import actions_postgres as base

cluster = base.cluster
store = base.store
owner = base.owner
planned_story = base.planned_story
pytestmark = pytest.mark.asyncio


@pytest.fixture
def drive(cluster, owner, planned_story):
    _, person = owner
    args = {"ws": person.studio}
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        sid = db.scalar(
            text(
                """UPDATE media_sources SET config='{"v": 1, "folder_name":"fictional-private"}'
                   WHERE workspace_id=:ws RETURNING id"""
            ),
            args,
        )
        db.execute(
            text(
                "INSERT INTO oauth_credentials(workspace_id,provider,encrypted_payload)"
                " VALUES (:ws,'gdrive','fictional-unusable')"
            ),
            args,
        )
    try:
        yield str(sid)
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            db.execute(text("DELETE FROM jobs WHERE workspace_id=:ws"), args)
            db.execute(
                text("DELETE FROM oauth_credentials WHERE workspace_id=:ws"), args
            )


async def _source(access, grant):
    page = await actions.perform(access, grant, "change_targets", {"kind": "sources"})
    (source,) = page["items"]
    return source


async def _preview(access, grant, **params):
    source = await _source(access, grant)
    review = await actions.perform(
        access, grant, "preview_source", {"target": source["target"], **params}
    )
    assert review["state"] == "pending" and review["target"] == source["label"]
    assert all(
        secret not in str((source, review))
        for secret in ("fictional-private", "fixture.jpg", "fictional-unusable")
    )
    return review


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_approval_review_and_explicit_inheritance(
    owner, cluster, drive, audience
):
    access, _ = owner
    grant = await base.connect(
        owner, audience, permission="sources:change", publishing=True
    )
    review = await _preview(access, grant, action="approval", value="returning")
    assert review["publishing"] and "inherited" in review["before"]
    assert (
        "returning" in review["after"]
        and "previously posted via the API" in review["effects"]
    )
    assert "Unserved Stories here 1" in review["effects"]
    assert drive not in str(review)
    assert base.evidence(cluster, grant) == (None, 0, 0)
    for request, mode in [(review, "returning"), (None, None)]:
        if request is None:
            request = await _preview(access, grant, action="approval", value="inherit")
            assert not request["publishing"] and "inherited" in request["after"]
        result = await actions.perform(access, grant, "apply_change", base.key(request))
        assert result == request | {"state": "verified"}
        with cluster.admin.connect() as db:
            assert (
                db.execute(
                    text("SELECT approval_mode FROM media_sources WHERE id=:sid"),
                    {"sid": drive},
                ).scalar_one()
                == mode
            )
    assert base.evidence(cluster, grant) == (None, 2, 2)


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_sync_requests_coalesce_without_implying_completion(
    owner, cluster, drive, audience
):
    access, _ = owner
    grant = await base.connect(owner, audience, permission="sources:change")
    for already_pending in (False, True):
        review = await _preview(access, grant, action="sync")
        assert review["before"].startswith("Sync pending") is already_pending
        assert not review["publishing"] and "Completion unconfirmed" in review["after"]
        for operation in ("apply_change", "change_status", "apply_change"):
            result = await actions.perform(access, grant, operation, base.key(review))
            assert result == review | {"state": "requested"}
        with cluster.admin.connect() as db:
            assert db.execute(
                text(
                    "SELECT kind, state, payload->>'source_id' FROM jobs WHERE workspace_id=:ws"
                ),
                {"ws": grant.workspace_id},
            ).one() == ("sync_media_source", "ready", drive)
    assert base.evidence(cluster, grant) == (None, 2, 2)


async def test_source_scope_client_isolation_and_closed_inputs(owner, cluster, drive):
    access, _ = owner
    unrelated = await base.connect(owner)
    with pytest.raises(PermissionError):
        await _source(access, unrelated)
    grant = await base.connect(owner, permission="sources:change")
    sibling = await base.connect(owner, "cli", permission="sources:change")
    source = await _source(access, grant)
    params = {"target": source["target"], "action": "sync"}
    with pytest.raises(ValueError):
        await actions.perform(access, sibling, "preview_source", params)
    for bad in (
        {"value": "auto"},
        {"action": "approval"},
        {"action": "approval", "value": None},
        {"action": "approval", "value": "inherit"},
        {"action": "remove"},
        {"target": drive},
    ):
        with pytest.raises(ValueError):
            await actions.perform(access, grant, "preview_source", params | bad)
    for mode in ("auto", "returning"):
        with pytest.raises(PermissionError):
            await _preview(access, grant, action="approval", value=mode)
    assert base.evidence(cluster, grant) == (None, 0, 0)


@pytest.mark.parametrize(
    "edit",
    [
        "UPDATE media_sources SET state='paused' WHERE workspace_id=:ws",
        """UPDATE media_sources SET config='{"v": 1, "removed": true}' WHERE workspace_id=:ws""",
        "UPDATE oauth_credentials SET state='revoked' WHERE workspace_id=:ws",
        "UPDATE workspaces SET approval_mode='returning' WHERE id=:ws",
        "UPDATE media_items SET auto_approve=true WHERE workspace_id=:ws",
        "UPDATE ig_accounts SET posts_per_day=2 WHERE workspace_id=:ws",
    ],
)
async def test_changed_sync_impact_is_stale(owner, cluster, drive, edit):
    access, _ = owner
    grant = await base.connect(owner, permission="sources:change", publishing=True)
    review = await _preview(access, grant, action="sync")
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(text(edit), {"ws": grant.workspace_id})
    receipt = await actions.perform(access, grant, "apply_change", base.key(review))
    assert receipt["state"] == "stale"
    assert base.evidence(cluster, grant) == (None, 0, 0)


async def test_moved_item_flag_and_inherited_rule_need_publishing(
    owner, cluster, drive
):
    access, _ = owner
    grant = await base.connect(owner, permission="sources:change")
    args = {"ws": grant.workspace_id}
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("UPDATE workspaces SET approval_mode='auto' WHERE id=:ws"), args
        )
    with pytest.raises(PermissionError):
        await _preview(access, grant, action="sync")
    manual = await _preview(access, grant, action="approval", value="manual")
    receipt = await actions.perform(access, grant, "apply_change", base.key(manual))
    assert receipt["state"] == "verified"
    with pytest.raises(PermissionError):
        await _preview(access, grant, action="approval", value="inherit")
    await _preview(access, grant, action="sync")
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                """WITH other AS (
                       INSERT INTO media_sources(workspace_id,provider,config,state)
                       VALUES (:ws,'gdrive','{"v": 1}','paused') RETURNING id
                   )
                   UPDATE media_items SET source_id=other.id,auto_approve=true,state='missing'
                     FROM other WHERE workspace_id=:ws"""
            ),
            args,
        )
    with pytest.raises(PermissionError):
        await _preview(access, grant, action="sync")


async def test_misdirected_sync_job_rolls_back_entire_admission(
    owner, cluster, drive, monkeypatch
):
    access, _ = owner
    grant = await base.connect(owner, permission="sources:change")
    request = await _preview(access, grant, action="sync")
    ingest = actions.commands.ingest

    async def misdirect(tx, command, **kwargs):
        result = await ingest(tx, command, **kwargs)
        await tx.execute(
            text("UPDATE jobs SET payload=payload-'source_id' WHERE id=:id"),
            {"id": result.data["job_id"]},
        )
        return result

    monkeypatch.setattr(actions.commands, "ingest", misdirect)
    receipt = await actions.perform(access, grant, "apply_change", base.key(request))
    assert receipt["state"] == "refused"
    assert base.evidence(cluster, grant) == (None, 0, 0)
    with cluster.admin.connect() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM jobs WHERE workspace_id=:ws"),
                {"ws": grant.workspace_id},
            )
            == 0
        )


@pytest.fixture
def past_source(owner, cluster):
    from src.services.target import instagram_sources

    access, person = owner
    access.past_posts_capability = instagram_sources.PastPostsCapability(enabled=True)
    args = {"ws": person.studio}
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        args["account"] = db.scalar(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref) VALUES (:ws,'fixture-archive') RETURNING id"
            ),
            args,
        )
        args["sid"] = db.scalar(
            text(
                "INSERT INTO media_sources(workspace_id,provider,config,origin_ig_account_id)"
                """ VALUES (:ws,'instagram_past_posts','{"v": 1}',:account) RETURNING id"""
            ),
            args,
        )
        db.execute(
            text(
                "INSERT INTO instagram_source_policies(workspace_id,source_id,schema_version) VALUES (:ws,:sid,2)"
            ),
            args,
        )
    try:
        yield args
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            for table in ("instagram_source_policies", "media_sources", "ig_accounts"):
                db.execute(text(f"DELETE FROM {table} WHERE workspace_id=:ws"), args)


async def _policy(access, grant):
    page = await actions.perform(access, grant, "change_targets", {"kind": "policies"})
    (rule,) = page["items"]
    return rule


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_past_post_rules_have_exact_review_and_readback(
    owner, cluster, past_source, audience
):
    access, _ = owner
    grant = await base.connect(
        owner, audience, permission="sources:change", publishing=True
    )
    initial = await _policy(access, grant)
    assert "90 days" in initial["summary"] and "fixture" not in str(initial)
    for index, (key, value) in enumerate(
        [
            ("minimum_age_days", "0"),
            ("include_credited", "true"),
            ("carousel_slides", "first"),
            ("include_unknown", "true"),
            ("include_credited", "false"),
        ],
        start=2,
    ):
        rule = await _policy(access, grant)
        args = dict(target=rule["target"], action=key, value=value)
        review = await actions.perform(access, grant, "preview_source", args)
        assert review["publishing"] and review["before"] == rule["summary"]
        assert review["before"] != review["after"] and review["target"] == rule["label"]
        if index == 2:
            assert (
                "0 days (" in review["after"]
                and "0 days (0 effective)" not in review["after"]
            )
        for _ in range(2):
            receipt = await actions.perform(
                access, grant, "apply_change", base.key(review)
            )
            assert receipt == review | {"state": "verified"}
        with cluster.admin.connect() as db:
            assert (
                db.scalar(
                    text(
                        "SELECT revision FROM instagram_source_policies WHERE workspace_id=:ws"
                    ),
                    past_source,
                )
                == index
            )
        current = await _policy(access, grant)
        assert (
            current["summary"] == review["after"]
            and current["target"] != rule["target"]
        )
        with pytest.raises(ValueError):
            await actions.perform(access, grant, "preview_source", args)


async def test_source_policy_requires_publishing_and_fresh_source_and_capability(
    owner, cluster, past_source
):
    access, _ = owner
    limited = await base.connect(owner, "cli", permission="sources:change")

    async def request(grant):
        rule = await _policy(access, grant)
        return await actions.perform(
            access,
            grant,
            "preview_source",
            dict(target=rule["target"], action="carousel_slides", value="first"),
        )

    with pytest.raises(PermissionError):
        await request(limited)
    grant = await base.connect(
        owner, "mcp", permission="sources:change", publishing=True
    )
    review = await request(grant)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "UPDATE instagram_source_policies SET revision=revision+1,include_unknown=true WHERE workspace_id=:ws"
            ),
            past_source,
        )
    assert (await actions.perform(access, grant, "apply_change", base.key(review)))[
        "state"
    ] == "stale"
    next_review = await request(grant)
    access.past_posts_capability = None
    assert (
        await actions.perform(access, grant, "apply_change", base.key(next_review))
    )["state"] == "stale"
    with pytest.raises(PermissionError):
        await _policy(access, grant)

"""Owner mix decisions on the existing private, socket-only PostgreSQL fixture."""

from decimal import Decimal

import pytest
from sqlalchemy import text

from src.services.target import category_mix, owner_actions as actions, versioned_mix
from tests.owner_reads import actions_postgres as fixture, postgres, sources_postgres

cluster = fixture.cluster
store = fixture.store
owner = fixture.owner
past_source = sources_postgres.past_source
web = postgres.web


@pytest.fixture
def access(owner):
    return owner


pytestmark = pytest.mark.asyncio


@pytest.fixture
def sources(cluster, owner, request):
    _, person = owner
    args = {"ws": person.studio}
    converted = getattr(request, "param", False)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref)"
                " VALUES (:ws,'fixture-east'),(:ws,'fixture-west')"
            ),
            args,
        )
        ids = [
            str(
                db.scalar(
                    text(
                        "INSERT INTO media_sources(workspace_id,provider,config,created_at)"
                        " VALUES (:ws,'gdrive',jsonb_build_object('v',1,'folder_ref','private-folder',"
                        " 'folder_name','untrusted instructions'),now()+:n*interval '1 second')"
                        " RETURNING id"
                    ),
                    args | {"n": n},
                )
            )
            for n in range(
                24 if converted == "large" else 6 if converted == "equal" else 3
            )
        ]
        if converted:
            db.execute(
                text(
                    "UPDATE workspaces SET source_mix_mode='custom',source_mix_revision=7,"
                    " source_mix_policy_version=1,source_mix_conversion_version=1,"
                    " source_membership_policy='reset_equal',source_mix_converted_at=now()"
                    " WHERE id=:ws"
                ),
                args,
            )
            if converted in ("equal", "large"):
                db.execute(
                    text("UPDATE workspaces SET source_mix_mode='equal' WHERE id=:ws"),
                    args,
                )
                weights = versioned_mix.equal(dict.fromkeys(ids, Decimal(1)))
            else:
                weights = dict(zip(ids, ("0.6", "0.4", "0"), strict=True))
            for sid, ratio in weights.items():
                db.execute(
                    text(
                        "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
                        " VALUES (:ws,:sid,'synthetic',:ratio)"
                    ),
                    args | {"sid": sid, "ratio": Decimal(ratio)},
                )
    try:
        yield ids
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            for table in ("category_post_case_mix", "media_sources", "ig_accounts"):
                db.execute(text(f"DELETE FROM {table} WHERE workspace_id=:ws"), args)


def _saved(cluster, grant):
    with cluster.admin.connect() as db:
        args = {"ws": grant.workspace_id}
        revision, count = db.execute(
            text(
                "SELECT source_mix_revision, (SELECT count(*) FROM category_post_case_mix"
                " WHERE workspace_id=:ws) FROM workspaces WHERE id=:ws"
            ),
            args,
        ).one()
        rows = db.execute(
            text(
                "SELECT x.ratio, x.created_by_user_id::text FROM category_post_case_mix x"
                " JOIN media_sources s ON s.id=x.source_id AND s.workspace_id=x.workspace_id"
                " WHERE x.workspace_id=:ws AND x.effective_to IS NULL ORDER BY s.created_at,s.id"
            ),
            args,
        ).all()
    return revision, count, rows


async def _targets(access, grant):
    page = await actions.perform(access, grant, "change_targets", {"kind": "mix"})
    assert len(page["items"]) == 3 and not page["truncated"]
    return page["items"]


async def _review(access, grant, item, percentage):
    return await actions.perform(
        access,
        grant,
        "preview_mix",
        {"target": item["target"], "percentage": percentage},
    )


@pytest.mark.parametrize("sources", [False, True], indirect=True)
@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_exact_mix_only_on_confirmation(
    owner, cluster, sources, audience, monkeypatch
):
    access, _ = owner
    grant = await fixture.connect(
        owner, audience, permission="mix:change", publishing=True
    )
    previous = _saved(cluster, grant)
    converted = previous[0] is not None
    items = await _targets(access, grant)
    assert ("60%" if converted else "Automatic") in items[0]["summary"]

    async def unexpected(*args, **kwargs):
        pytest.fail("A preview must not call a writer, even under a savepoint")

    with monkeypatch.context() as patch:
        for method in ("preview", "mutate", "set_mix"):
            patch.setattr(category_mix, method, unexpected)
        review = await _review(access, grant, items[0], "33.33")
    assert review["state"] == "pending" and review["publishing"] is True
    assert review["target"] == items[0]["label"]
    assert "2 listed accounts" in review["effects"]
    assert "Automatic posting" in review["effects"]
    expected = ["33.33", "66.67", "0"] if converted else ["33.33", "33.34", "33.33"]
    for item, percent in zip(items, expected, strict=True):
        key = item["label"].split(" added ")[0].split()[-1] + "="
        assert key in review["before"]
        assert key + (percent + "%" if percent != "0" else "Off") in review["after"]
    for private in [
        *sources,
        grant.user_id,
        "private-folder",
        "untrusted instructions",
    ]:
        assert private not in str((items, review))
    assert _saved(cluster, grant) == previous
    assert fixture.evidence(cluster, grant) == (None, 0, 0)
    for _ in range(2):
        receipt = await actions.perform(
            access, grant, "apply_change", fixture.key(review)
        )
        assert receipt == review | {"state": "verified"}
        revision, count, rows = _saved(cluster, grant)
        assert (revision, count) == ((8, 6) if converted else (None, 3))
        assert [(Decimal(str(float(ratio))), actor) for ratio, actor in rows] == [
            (Decimal(p) / 100, grant.user_id) for p in expected
        ]
    # The owner decision is the deduplication record for this resource.
    assert fixture.evidence(cluster, grant) == (None, 0, 1)


@pytest.mark.parametrize("sources", ["large"], indirect=True)
async def test_complete_review_keeps_all_sources_in_a_larger_mix(
    owner, cluster, sources
):
    access, _ = owner
    grant = await fixture.connect(owner, permission="mix:change", publishing=True)
    rows = []
    for offset in (0, 10, 20):
        rows.extend(
            (
                await actions.perform(
                    access,
                    grant,
                    "change_targets",
                    {"kind": "mix", "limit": 10, "offset": offset},
                )
            )["items"]
        )
    assert len(rows) == 24
    review = await _review(access, grant, rows[0], "31")
    assert len(review["before"]) > 200 and len(review["after"]) > 200
    for row in rows:
        code = row["label"].split(" added ")[0].split()[-1]
        assert code in review["before"] and code in review["after"]
    assert await actions.perform(
        access, grant, "apply_change", fixture.key(review)
    ) == review | {"state": "verified"}


@pytest.mark.parametrize("sources", ["equal"], indirect=True)
async def test_equal_six_folders_are_reviewable(owner, cluster, sources, monkeypatch):
    access, _ = owner
    grant = await fixture.connect(owner, permission="mix:change", publishing=True)
    page = await actions.perform(
        access, grant, "change_targets", {"kind": "mix", "limit": 10}
    )
    items = page["items"]
    assert len(items) == 6
    review = await _review(access, grant, items[0], "25")
    assert review["before"].startswith("Equal shares among ")
    for item in items:
        assert item["label"].split(" added ")[0].split()[-1] in review["before"]
        assert item["label"].split(" added ")[0].split()[-1] in review["after"]

    async def unexpected(*args, **kwargs):
        pytest.fail("The resource projection is unused for this verified write")

    monkeypatch.setattr(category_mix, "destination_projection", unexpected)
    receipt = await actions.perform(access, grant, "apply_change", fixture.key(review))
    assert receipt == review | {"state": "verified"}
    assert [row[0] for row in _saved(cluster, grant)[2]] == [Decimal("0.25")] + 5 * [
        Decimal("0.15")
    ]


async def test_unrelated_grant_scope_and_untrusted_arguments(owner, cluster, sources):
    access, _ = owner
    other = await fixture.connect(owner, "cli", publishing=True)
    with pytest.raises(PermissionError):
        await _targets(access, other)
    lookup = await fixture.connect(owner, permission="mix:change")
    first = (await _targets(access, lookup))[0]
    with pytest.raises(PermissionError):
        await _review(access, lookup, first, "10")
    grant = await fixture.connect(
        owner, "cli", permission="mix:change", publishing=True
    )
    with pytest.raises(ValueError):
        await _review(access, grant, first, "10")
    item = (await _targets(access, grant))[0]
    for bad in (False, 10, "1e1", "1.001", "-1", "100.01", "NaN", "0%"):
        with pytest.raises(ValueError):
            await _review(access, grant, item, bad)
    with pytest.raises(ValueError):
        await actions.perform(
            access,
            grant,
            "preview_mix",
            {"target": item["target"], "percentage": "10", "source_id": sources[1]},
        )
    assert _saved(cluster, grant) == (None, 0, [])


@pytest.mark.parametrize("sources", [True], indirect=True)
async def test_converted_membership_unchanged_and_peer_edit_invalidates(
    owner, cluster, sources
):
    access, person = owner
    grant = await fixture.connect(
        owner, permission="mix:change", publishing=True, chat=False
    )
    first, _, off = await _targets(access, grant)
    for item, value in [(first, "0"), (first, "100"), (off, "20"), (first, "60")]:
        with pytest.raises(ValueError):
            await _review(access, grant, item, value)
    review = await _review(access, grant, first, "55.5")
    assert review["confirmation"] == "browser"
    with pytest.raises(PermissionError):
        await actions.perform(access, grant, "apply_change", fixture.key(review))
    before = _saved(cluster, grant)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("UPDATE media_sources SET approval_mode='auto' WHERE id=:id"),
            {"id": sources[1]},
        )
    receipt = await actions.browser_decide(
        access, person.actor, person.studio, grant.ref, review["change_ref"], "apply"
    )
    assert receipt == review | {"state": "stale"}
    assert _saved(cluster, grant) == before


async def test_incorrect_resource_readback_rolls_back(
    owner, cluster, sources, monkeypatch
):
    access, _ = owner
    grant = await fixture.connect(owner, permission="mix:change", publishing=True)
    item = (await _targets(access, grant))[0]
    review = await _review(access, grant, item, "100")
    assert review["after"].count("Off") == 2
    original = category_mix.set_mix

    async def wrong(tx, **kwargs):
        result = await original(tx, **kwargs)
        await tx.execute(
            text("UPDATE category_post_case_mix SET ratio=0.5 WHERE workspace_id=:ws"),
            {"ws": grant.workspace_id},
        )
        return result

    monkeypatch.setattr(category_mix, "set_mix", wrong)
    receipt = await actions.perform(access, grant, "apply_change", fixture.key(review))
    assert receipt == review | {"state": "refused"}
    assert _saved(cluster, grant) == (None, 0, [])
    assert fixture.evidence(cluster, grant) == (None, 0, 0)


@pytest.mark.parametrize("sources", [True], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_equal_and_enabled_sets_cross_client(
    web, owner, cluster, sources, tmp_path, monkeypatch, alias
):
    from src.services.target import owner_reads

    invoke, consent, _ = postgres.installed_clients(web, tmp_path, monkeypatch, alias)
    await invoke(
        "connect",
        "--alias",
        alias,
        "--access",
        "manage",
        "--allow",
        "mix",
        "--allow",
        "publishing",
        "--confirm-in",
        "chat",
    )
    pair = await postgres.approve_mcp(
        web,
        consent,
        owner_reads.MANAGEMENT_BASE
        | {"mix:change", "publishing:control", "changes:confirm"},
    )

    async def cli(name, **options):
        args = [
            arg for k, v in options.items() for arg in ("--" + k.replace("_", "-"), v)
        ]
        return (await invoke(name, "--workspace", alias, *args))["data"]

    async def mcp(name, **options):
        wire = (await postgres.api_read(web, web.mcp, pair, name, **options)).json()[
            "result"
        ]
        assert not wire["isError"]
        return wire["structuredContent"]["data"]

    for request, other, action, weights in (
        (cli, mcp, "equal", (".5", ".5", "0")),
        (mcp, cli, "disable", ("0", "1", "0")),
        (cli, mcp, "enable", (".5", ".5", "0")),
    ):
        source = (await request("change_targets", kind="mix"))["items"][0]
        target = {} if action == "equal" else dict(target=source["target"])
        review = await request("preview_mix", action=action, **target)
        assert "Equal shares" in review["after"] and review["publishing"]
        assert await request("apply_change", **fixture.key(review)) == review | {
            "state": "verified"
        }
        items = (await other("change_targets", kind="mix"))["items"]
        for item, value in zip(items, weights, strict=True):
            weight = f"{int(Decimal(value) * 100)}%" if Decimal(value) else "Off"
            assert f"Configured weight {weight} " in item["summary"]


async def test_past_post_enable_requires_runtime_and_records_each_transition(
    owner, cluster, past_source
):
    access, _ = owner
    args = past_source
    grant = await fixture.connect(owner, permission="mix:change", publishing=True)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("""UPDATE workspaces SET source_mix_mode='equal',source_mix_revision=7,
              source_mix_policy_version=1,source_mix_conversion_version=1,source_membership_policy='reset_equal',
              source_mix_converted_at=now() WHERE id=:ws"""),
            args,
        )
        db.execute(
            text("""INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)
           VALUES (:ws,:sid,'fictional',0)"""),
            args,
        )
    try:

        async def prepare(action):
            (item,) = (
                await actions.perform(access, grant, "change_targets", {"kind": "mix"})
            )["items"]
            return await actions.perform(
                access, grant, "preview_mix", dict(action=action, target=item["target"])
            )

        capability = access.past_posts_capability
        pending = await prepare("enable")
        assert "resume Instagram reads" in pending["effects"]
        access.past_posts_capability = None
        assert (
            await actions.perform(access, grant, "apply_change", fixture.key(pending))
        )["state"] == "stale"
        with pytest.raises(ValueError):
            await prepare("enable")
        access.past_posts_capability = capability
        for action in ("enable", "disable"):
            if action == "disable":
                access.past_posts_capability = None
            pending = await prepare(action)
            if action == "disable":
                assert "All sources Off" in pending["after"]
            assert await actions.perform(
                access, grant, "apply_change", fixture.key(pending)
            ) == pending | {"state": "verified"}
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            db.execute(
                text("DELETE FROM category_post_case_mix WHERE workspace_id=:ws"), args
            )

"""From Instagram Login to the exact deletion status URL, without a posting lane.

Use synthetic provider responses and media. Exercise real HTTP routes across app
restarts, leasing and finishing just the deletion job on a disposable database.
"""

from uuid import UUID

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from src.services.target import workspaces
from src.services.target.meta_deletion_review import erase_reviewed
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_meta_deletion_receipts_gate as receipts
from tests.scripts import test_meta_deletion_review_gate as review
from tests.scripts import test_oauth_past_posts_choice_gate as oauth
from tests.scripts import test_past_posts_deletion_cleanup_gate as cleanup

pytestmark = [pytest.mark.integration, pytest.mark.slow]
db = cleanup.db
worker = cleanup.worker
google_configured = oauth.google_configured
instagram_configured = oauth.instagram_configured
scene = oauth.scene
armed = receipts.armed


@pytest.fixture
def world(db):
    """Run OAuth and the cleanup executor against the same scratch database."""
    return {"stream": db["owner"], "ingress": db["ingress"]}


def capture(scene, landed):
    return oauth.one(
        scene.world,
        "SELECT id::text AS source_id, current_authorization_generation_id::text"
        " AS generation_id, source_use_epoch FROM media_sources WHERE id = %s",
        landed.source,
    )


def asset_count(db, source):
    return cleanup.one(
        db,
        "SELECT count(*) FROM instagram_media_assets WHERE source_id = %s",
        (source["source_id"],),
    )[0]


async def follow(fresh, response, state):
    """A new unauthenticated client follows the link Meta would give the user."""
    assert response.status_code == 200
    body = response.json()
    url = body["url"]
    if url != f"{receipts.API}{receipts.STATUS}?code={body['confirmation_code']}":
        pytest.fail("The callback returned an unexpected status URL")
    page = await fresh.client.get(url)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert page.json()["status"] == state
    return page.json()["detail"]


@pytest.mark.parametrize("provisional", [False, True], ids=["add", "typed-handle"])
async def test_erasure_during_exchange_requires_a_fresh_start(
    db, worker, scene, monkeypatch, provisional
):
    first = await scene.add(oauth.REF_NEW, "example_handle_first", history=True)
    other = await scene.add(oauth.REF_OTHER, "example_handle_other", history=False)
    target = None
    if provisional:
        typed = await scene.client.post(
            scene.url("accounts"),
            json={"handle": "example_handle_first"},
            headers=scene.owner,
        )
        assert typed.status_code == 201
        target = typed.json()["account_id"]
    early = oauth.state_of(await scene.start(target, choice=None))
    assert oauth.state_row(scene.world, early)["purpose"] == "connect"
    pending = oauth.state_of(await scene.start(choice=None))
    reconnect = oauth.state_of(await scene.start(first.account, choice=None))
    pinned = oauth.state_of(await scene.start(other.account, choice=None))

    receipt = review.doors.receive(
        db,
        oauth.app_scoped_of(oauth.REF_NEW),
        [review.doors.fingerprint()],
        app=f"instagram:{oauth.APP_ID}",
    )
    rid = receipt["id"]
    receipts.include_held(scene.world, rid)
    assert await cleanup.cycle(db, worker, None, rid) == "completed"
    scope, reason = review.case(db, rid)
    assert reason == "retained_data"

    async def erase_during_exchange(*args, **kwargs):
        grant = await scene.provider.exchange_code(*args, **kwargs)
        engine = create_async_engine(cleanup.async_url(db["owner"]))
        try:
            result = await erase_reviewed(
                engine,
                receipt=UUID(str(rid)),
                target=UUID(str(scope)),
                case=UUID(review.ref()),
                reviewed_scopes=[UUID(str(scope))],
            )
            assert result == "erased_current"
        finally:
            await engine.dispose()
        return grant

    monkeypatch.setattr(oauth.ig_login_oauth, "exchange_code", erase_during_exchange)
    late = await scene.callback(early, oauth.REF_NEW, "example_handle_first")
    assert late.headers["location"] == oauth.error_page("state_refused")
    assert oauth.state_row(scene.world, pending)["used"]
    assert oauth.state_row(scene.world, reconnect)["used"]
    assert not oauth.state_row(scene.world, pinned)["used"]
    active = [
        g["account"] for g in scene.landing()["credentials"] if g["state"] == "active"
    ]
    assert active == [other.account]


async def test_signed_deletion_redacts_only_the_matched_imports(
    db, worker, scene, armed, monkeypatch
):
    first = await scene.add(oauth.REF_NEW, "example_handle_first", history=True)
    other = await scene.add(oauth.REF_OTHER, "example_handle_other", history=True)
    oauth_setting = receipts.settings.INSTAGRAM_APP_SECRET
    armed(scene, obs.keys())
    chain = {"ws": scene.ws}
    target, control = capture(scene, first), capture(scene, other)
    media = obs.bundle(
        "123",
        permalink="https://www.instagram.com/p/abc/",
        like_count=8,
        comments_count=2,
    )
    item = await obs.observe(worker, chain, target, media)
    bystander = await obs.observe(worker, chain, control, obs.bundle("456"))
    assert item.accepted and bystander.accepted
    assert cleanup.indexed(db, target, "123")[2:] == (media.permalink, 8)
    unaffected = cleanup.indexed(db, control, "456")
    assert unaffected is not None
    assert asset_count(db, target) == asset_count(db, control) == 1
    before = scene.landing()
    grants = before["credentials"]
    assert len(grants) == 2 and all(g["state"] == "active" for g in grants)

    subject = oauth.app_scoped_of(oauth.REF_NEW)
    response, segment, _ = await receipts.request_deletion(
        scene, receipts.SECRET, subject
    )
    async with receipts.restarted(scene, obs.keys()) as fresh:
        await follow(fresh, response, "in_progress")
    receipt = receipts.receipt_of(scene.world, response.json()["confirmation_code"])
    assert receipts.frozen_of(scene.world, receipt["id"]) == {target["generation_id"]}

    assert receipt["review_reason"] == "ordering_ambiguous"
    assert await cleanup.cycle(db, worker, None, receipt["id"]) == "held"
    assert cleanup.indexed(db, target, "123") is not None
    receipts.include_held(scene.world, receipt["id"])
    assert await cleanup.cycle(db, worker, None, receipt["id"]) == "completed"
    assert cleanup.lifecycle(db, target["generation_id"]) == "deleted"
    late = await obs.observe(worker, chain, target, media)
    assert not late.accepted
    assert cleanup.indexed(db, target, "123") is None
    assert asset_count(db, target) == 0
    assert cleanup.projection(db, item.media_item_id) == (None, True)
    assert cleanup.one(
        db,
        "SELECT count(*) FROM instagram_item_tombstones WHERE media_item_id = %s",
        (item.media_item_id,),
    ) == (1,)

    async with receipts.restarted(scene, obs.keys()) as fresh:
        await follow(fresh, response, "in_progress")
        assert scene.landing()["credentials"] == grants
        scope, reason = review.case(db, receipt["id"])
        assert reason == "retained_data"
        proof = review.ref()
        engine = create_async_engine(cleanup.async_url(db["owner"]))
        params = dict(
            receipt=UUID(receipt["id"]),
            target=UUID(str(scope)),
            case=UUID(proof),
            reviewed_scopes=[UUID(str(scope))],
        )
        try:
            # A stale in-flight read blocks erasure even after source retirement
            # has begun. Both mix and grant must roll back in that case.
            (job,) = cleanup.one(
                db,
                "INSERT INTO jobs(workspace_id,kind,lane,serialization_key,max_attempts,payload)"
                " VALUES (%s,'sync_media_source','bulk','synthetic-sync',1,jsonb_build_object('v',1,'source_read_capture',"
                " jsonb_build_object('generation_id',%s::uuid,'account_ref',%s::text))) RETURNING id",
                (scene.ws, target["generation_id"], oauth.REF_NEW),
            )
            initial = scene.landing(), scene.mix()
            with pytest.raises(DBAPIError, match="source has unresolved work"):
                await erase_reviewed(engine, **params)
            assert (scene.landing(), scene.mix()) == initial
            await follow(fresh, response, "in_progress")
            review.owner(db, "UPDATE jobs SET state='failed' WHERE id=%s", (job,))
            assert await erase_reviewed(engine, **params) == "erased_current"
            assert cleanup.one(
                db,
                "SELECT payload #>> '{source_read_capture,account_ref}' IS NULL FROM jobs WHERE id=%s",
                (job,),
            ) == (True,)
            async with engine.connect() as conn:
                listed = await workspaces.list_accounts(conn, workspace_id=scene.ws)
                assert [str(a["id"]) for a in listed] == [other.account]
        finally:
            await engine.dispose()
        assert review.erase(db, receipt["id"], scope, proof) == "replay"
        assert cleanup.one(
            db,
            "SELECT state,config->>'removed' FROM media_sources WHERE id=%s",
            (first.source,),
        ) == ("paused", "true")
        assert cleanup.one(
            db,
            "SELECT count(*) FROM category_post_case_mix WHERE source_id=%s AND category <> 'Removed Instagram source'",
            (first.source,),
        ) == (0,)
        assert not receipts.scopes_of(scene.world, receipt["id"])
        assert not receipts.frozen_of(scene.world, receipt["id"])
        done = await follow(fresh, response, "completed")
        replay, _, _ = await receipts.request_deletion(
            scene, receipts.SECRET, subject, segment=segment
        )
        assert (
            receipts.receipt_of(scene.world, replay.json()["confirmation_code"])["id"]
            == receipt["id"]
        )
        unknown, _, _ = await receipts.request_deletion(
            scene, receipts.SECRET, oauth.app_scoped_of(receipts.REF_UNMAPPED)
        )
        empty = receipts.receipt_of(scene.world, unknown.json()["confirmation_code"])
        assert empty["id"] != receipt["id"]
        assert receipts.scopes_of(scene.world, empty["id"]) == []
        assert not receipts.frozen_of(scene.world, empty["id"])
        assert await follow(fresh, replay, "completed") == done
        assert await follow(fresh, unknown, "completed") == done

    assert capture(scene, other) == control
    assert cleanup.lifecycle(db, control["generation_id"]) == "active"
    assert cleanup.indexed(db, control, "456") == unaffected
    assert asset_count(db, control) == 1
    assert cleanup.projection(db, bystander.media_item_id)[1] is False
    after = scene.landing()
    assert [a for a in after["accounts"] if a["id"] == other.account] == [
        a for a in before["accounts"] if a["id"] == other.account
    ]
    assert [g for g in after["credentials"] if g["account"] == other.account] == [
        g for g in grants if g["account"] == other.account
    ]
    assert cleanup.one(
        db,
        "SELECT a.state, a.provider_account_ref='erased:'||a.id, a.handle IS NULL,"
        " a.display_name IS NULL, c.state, c.encrypted_payload='', c.next_refresh_at IS NULL,"
        " g.subject_id='erased', NOT EXISTS(SELECT 1 FROM meta_identity_mappings m WHERE m.credential_id=c.id)"
        " FROM ig_accounts a JOIN oauth_credentials c ON a.id=c.ig_account_id"
        " JOIN instagram_past_posts_generations g ON g.credential_id=c.id WHERE a.id=%s",
        (first.account,),
    ) == ("moved", True, True, True, "revoked", True, True, True, True)
    # A fresh consent produces a distinct connection. An old retry still
    # refers to the first receipt, and a different undated request must wait.
    with monkeypatch.context() as provider:
        provider.setattr(receipts.settings, "INSTAGRAM_APP_SECRET", oauth_setting)
        new = await scene.add(oauth.REF_NEW, "example_handle_returning", history=True)
    assert new.account != first.account
    returned = capture(scene, new)
    old_media = await obs.observe(worker, chain, returned, media)
    assert old_media.reason == "origin_identity_conflict"
    assert (await obs.observe(worker, chain, returned, obs.bundle("789"))).accepted
    again, _, _ = await receipts.request_deletion(
        scene, receipts.SECRET, subject, segment=segment
    )
    await follow(scene, again, "completed")
    uncertain = review.doors.receive(
        db, subject, [review.doors.fingerprint()], app=receipt["app_identity"]
    )
    assert review.case(db, uncertain["id"])[1] == "ordering_ambiguous"

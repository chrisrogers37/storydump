"""From Instagram Login to the exact deletion status URL, without a posting lane.

Use synthetic provider responses and media. Exercise real HTTP routes across app
restarts, leasing and finishing just the deletion job on a disposable database.
"""

import re
from functools import partial
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from src.services.target import bindings, meta_callbacks, workspaces
from src.services.target.commands import REGISTRY, Command
from src.services.target.meta_deletion_review import erase_reviewed
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_meta_deletion_receipts_gate as receipts
from tests.scripts import test_meta_deletion_review_gate as review
from tests.scripts import test_oauth_past_posts_choice_gate as oauth
from tests.scripts import test_past_posts_deletion_cleanup_gate as cleanup
from tests.scripts.conftest import reap_as_worker

pytestmark = [pytest.mark.integration, pytest.mark.slow]
db = cleanup.db
worker = cleanup.worker
google_configured = oauth.google_configured
instagram_configured = oauth.instagram_configured
scene = oauth.scene
armed = receipts.armed

RUNBOOK = (
    Path(__file__).resolve().parents[2]
    / "documentation/operations/meta-deletion-review.md"
)


async def runbook(engine, mark, **values):
    """What the runbook's own query with *mark* in it answers, run as written."""
    blocks = re.findall(r"```sql\n(.*?)```", RUNBOOK.read_text(), re.S)
    [query] = [s for b in blocks if mark in b for s in b.split(";") if "SELECT" in s]
    async with engine.connect() as conn:
        return (await conn.execute(text(query), values)).mappings().all()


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


async def test_an_emailed_request_can_end_a_connection_that_still_posts(db):
    """The runbook's calls in its order: record the request, decide it, remove
    the account, let its Story end, erase."""
    w, subject = review.no_history(db)
    workspace, account = w["ws"], w["iga"]
    [(story,)] = review.owner(
        db,
        "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,"
        "provider_account_ref,approval_mode,schedule_slot_at,state) VALUES"
        " (%s,%s,%s,'100','manual',now()+interval '1 day','awaiting_approval')"
        " RETURNING id",
        (workspace, account, w["media"]),
    )
    connection = (
        "SELECT a.state,c.state FROM ig_accounts a"
        " JOIN oauth_credentials c ON c.ig_account_id=a.id WHERE a.id=%s"
    )
    case = uuid4()
    engine = create_async_engine(cleanup.async_url(db["owner"]))
    record = partial(
        meta_callbacks.receive_deletion,
        engine,
        app_identity=review.doors.APP,
        subject=subject,
        issued_at=None,
        fingerprints=[(1, sha256(case.bytes).hexdigest())],
    )
    try:
        receipt = await record()
        rid = receipt.receipt_id
        # The same case is the same request.
        again = await record()
        assert (again.receipt_id, again.replay) == (rid, True)
        # Without a date nothing starts: the request waits for a decision, and
        # the connection works as before.
        target, reason = review.case(db, rid)
        assert reason == "ordering_ambiguous"
        assert cleanup.one(db, connection, (account,)) == ("active", "active")

        # The authorization the lookup gives confirms the target, another doesn't.
        [found] = await runbook(
            engine, "AS connected_at", workspace=workspace, account=account
        )
        assert (found["subject_ref"], found["connected_at"]) == (
            subject,
            review.doors.T0,
        )
        compare = partial(
            runbook, engine, "AS verified_grant", receipt=rid, target=target
        )
        [own] = await compare(authorization=found["authorization_id"])
        [other] = await compare(authorization=uuid4())
        assert (own["verified_grant"], other["verified_grant"]) == (True, False)

        assert review.review(db, rid, target, "include", str(case)) == "recorded"
        assert review.doors.progress(db, rid, w, "completed") == "completed"
        erase = partial(
            erase_reviewed,
            engine,
            receipt=UUID(rid),
            target=UUID(str(target)),
            case=case,
            reviewed_scopes=[UUID(str(target))],
        )
        with pytest.raises(DBAPIError, match="account has unresolved work"):
            await erase()

        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
            await REGISTRY["disable_account"](
                conn,
                Command(
                    kind="disable_account",
                    workspace_id=str(workspace),
                    actor_user_id=review.ref(),
                    channel="operator",
                    args={"ig_account_id": str(account)},
                ),
            )
        assert cleanup.one(db, connection, (account,)) == ("disabled", "revoked")
        # Removed is not over: its Story still has to end.
        with pytest.raises(DBAPIError, match="account has unresolved work"):
            await erase()
        await reap_as_worker(db["owner"])
        assert cleanup.one(
            db, "SELECT state FROM post_intents WHERE id=%s", (story,)
        ) == ("cancelled",)

        # A notice that doesn't name its account keeps the erase waiting as well.
        # While its chat is there it gets sent. When the chat is gone, only the
        # runbook's call ends it.
        [(chat,)] = review.owner(
            db,
            "WITH chat AS (INSERT INTO channel_bindings"
            "(workspace_id,channel,external_ref)"
            " VALUES (%s,'telegram_group',%s) RETURNING id,workspace_id)"
            " INSERT INTO channel_outbox(workspace_id,binding_id,kind,payload)"
            " SELECT workspace_id,id,'notification',jsonb_build_object('v',1,'text',"
            "'⚠️ Instagram connection for 100 needs re-authorization. Posting for this"
            " account is paused until you reconnect it from the dashboard.')"
            " FROM chat RETURNING binding_id",
            (workspace, review.ref()),
        )
        with pytest.raises(DBAPIError, match="account has unresolved work"):
            await erase()
        stuck = partial(runbook, engine, "AS messages", workspace=workspace)
        assert not await stuck()
        review.owner(
            db, "UPDATE channel_bindings SET state='revoked' WHERE id=%s", (chat,)
        )
        [row] = await stuck()
        assert (str(row["binding_id"]), row["messages"]) == (str(chat), 1)
        async with engine.begin() as conn:
            await bindings.retire_unsettled(conn, binding_id=str(chat))

        assert await erase() == "erased_current"
        assert cleanup.one(db, connection, (account,)) == ("moved", "revoked")
        assert await meta_callbacks.deletion_status(engine, receipt.code) == "completed"
    finally:
        await engine.dispose()


async def test_the_runbook_dates_a_connection_by_the_persons_last_connect(db):
    """Where the consent's time is missing. A refresh by the worker doesn't
    count, nor does a connect after the check."""
    w = review.doors.world(db)

    def checked():
        [(now,)] = review.owner(db, "SELECT clock_timestamp()")
        review.doors.map_identity(
            db,
            w,
            review.doors.subject(),
            authorization=review.ref(),
            authorized_at=None,
            verified_at=now,
            current=False,
        )

    def stored_by(actor):
        review.owner(
            db,
            "SELECT set_config('app.actor_kind',%s,true);"
            " UPDATE oauth_credentials SET encrypted_payload=%s WHERE id=%s",
            (actor, review.ref(), w["credential"]),
        )

    checked()
    stored_by("user")
    stored_by("user")
    stored_by("system")
    checked()
    stored_by("user")
    [_, (last,), _] = review.owner(
        db,
        "SELECT created_at FROM audit_events"
        " WHERE entity_id=%s AND actor_kind='user' ORDER BY id",
        (w["credential"],),
    )
    engine = create_async_engine(cleanup.async_url(db["owner"]))
    try:
        rows = await runbook(
            engine, "AS connected_at", workspace=w["ws"], account=w["iga"]
        )
    finally:
        await engine.dispose()
    assert [row["connected_at"] for row in rows] == [None, last]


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

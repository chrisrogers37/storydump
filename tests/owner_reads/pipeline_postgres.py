"""Drive a single synthetic claim through the real checkpoints, with fake effects.

Use --noconftest and the private socket fixture. No worker or provider client.
"""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text

from src.services.target import (
    jobs,
    owner_inspection as history,
    owner_publication,
    publish_pipeline as pipeline,
    unit_of_work as uow,
)
from src.services.target.meta_adapter import StubMetaAdapter
from tests.owner_reads import postgres

cluster = postgres.cluster
pytestmark = pytest.mark.asyncio
PHOTO = b"fictional reviewed photo"


@pytest.fixture(scope="module")
def ledger(cluster):
    # Real permits commit independently. Keep their rows in a copy of the
    # fictional database so the shared read fixture retains its no-change gate.
    # Both databases disappear with this module's private postmaster.
    with cluster.admin.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        assert db.scalar(text("SHOW listen_addresses")) == ""
        db.execute(text("CREATE DATABASE owner_pipeline TEMPLATE postgres"))
    engine = create_engine(
        cluster.admin.url.set(database="owner_pipeline"), hide_parameters=True
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
async def story(cluster, ledger, request):
    person = postgres.seed_readiness(ledger)
    dry_run = getattr(request, "param", False)
    ws = person.studio
    destination = "fixture-" + ws
    with ledger.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "UPDATE workspaces SET api_publishing_enabled=true,dry_run_mode=:dry WHERE id=:ws"
            ),
            dict(ws=ws, dry=dry_run),
        )
        db.execute(
            text(
                "UPDATE ig_accounts SET provider_account_ref=:dest WHERE workspace_id=:ws AND provider_account_ref='fixture-first'"
            ),
            {"dest": destination, "ws": ws},
        )
        row = (
            db.execute(
                text("""
            SELECT a.id AS account, m.id AS item, m.source_id
            FROM ig_accounts a JOIN media_items m ON m.workspace_id=a.workspace_id
            WHERE a.workspace_id=:ws AND a.provider_account_ref=:ref AND m.provider_file_ref='fixture-ref'
        """),
                dict(ws=ws, ref=destination),
            )
            .mappings()
            .one()
        )
        intent = str(
            db.scalar(
                text("""
            INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,
              provider_account_ref,approval_mode,origin,state,schedule_slot_at)
            VALUES (:ws,:account,:item,:ref,'manual','planned','approved',now()) RETURNING id
        """),
                dict(ws=ws, account=row["account"], item=row["item"], ref=destination),
            )
        )

    def role(name):
        return uow.create_engine(
            postgres.database(cluster.root, name).set(database="owner_pipeline")
        )

    ingress, executor = role("svc_ingress"), role("svc_worker")
    principal = uow.unit_of_work(
        ingress,
        ws,
        actor_kind="user",
        actor_user_id=person.actor.user_id,
        channel="cli",
    )

    async def enqueue(tx):
        await jobs.mint_publish_job(
            tx,
            workspace_id=ws,
            intent_id=intent,
            provider_account_ref=destination,
            dry_run=dry_run,
        )

    async def claim():
        async with executor.connect() as conn:
            result = await jobs.claim_job(
                conn, lane="bulk", worker="fixture", lease_seconds=300, ws_lane_cap=1
            )
        assert (
            result
            and result["kind"] == "publish_pipeline"
            and result["payload"]["intent_id"] == intent
        )
        return result

    async def outcome():
        async with principal.begin() as tx:
            recent = await history.recent_rows(tx, ws, offset=0, limit=1)
            assert len(recent) == 1 and str(recent[0]["id"]) == intent
            return history._evidence(recent[0])

    try:
        async with principal.begin() as tx:
            await owner_publication.bind_publication(
                tx,
                workspace_id=ws,
                intent_id=intent,
                account_id=str(row["account"]),
                item_id=str(row["item"]),
                source_id=str(row["source_id"]),
                provider_account_ref=destination,
                provider_file_ref="fixture-ref",
                media_sha256=hashlib.sha256(PHOTO).hexdigest(),
                dry_run=dry_run,
            )
            await enqueue(tx)

        # An older worker uses one of the original function signatures.
        # It must leave this exact job untouched for a capable worker.
        async with executor.begin() as conn:
            for extra in ("", ",true"):
                assert not (
                    await conn.execute(
                        text(
                            f"SELECT * FROM fn_claim_job('bulk','legacy',interval '60 seconds',1{extra})"
                        )
                    )
                ).first()
        meta = StubMetaAdapter()
        transit = SimpleNamespace(
            upload=AsyncMock(return_value="fixture-upload"),
            ready=AsyncMock(return_value=True),
            delivery_url=lambda ref, **kwargs: f"https://frame.invalid/{ref}",
            destroy=AsyncMock(return_value=True),
        )
        fetch = AsyncMock(return_value=PHOTO)

        async def run(job):
            return await pipeline.run_publish_pipeline(
                job,
                engine=executor,
                meta=meta,
                transit=transit,
                media_fetch=fetch,
                sleep=AsyncMock(),
            )

        async def duplicate():
            async with principal.begin() as tx:
                await enqueue(tx)
            return await run(await claim())

        assert await outcome() == history.Evidence.PENDING
        yield SimpleNamespace(
            ws=ws,
            destination=destination,
            intent=intent,
            claim=claim,
            run=run,
            duplicate=duplicate,
            meta=meta,
            fetch=fetch,
            transit=transit,
            outcome=outcome,
        )
    finally:
        await ingress.dispose()
        await executor.dispose()


async def test_one_exact_photo_even_if_another_job_arrives(story, ledger):
    assert await story.run(await story.claim()) == pipeline.POSTED
    assert await story.duplicate() == pipeline.CANCELLED
    assert await story.outcome() == history.Evidence.PROVIDER
    story.transit.upload.assert_awaited_once_with(
        PHOTO, workspace_id=story.ws, media_kind="image"
    )
    assert story.meta.create_calls == [
        dict(
            ref=story.destination,
            media_kind="image",
            caption=None,
            media_url="https://frame.invalid/fixture-upload",
        )
    ]
    assert story.meta.publish_calls == [
        dict(ref=story.destination, container_id="ctr-1")
    ]
    with ledger.connect() as db:
        media, pin = db.execute(
            text("SELECT ig_media_id,owner_publication FROM post_intents WHERE id=:id"),
            dict(id=story.intent),
        ).one()
        assert media == "media-2" and pin is None
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM provider_operations WHERE intent_id=:id AND op_kind='publish' AND state='succeeded'"
                ),
                dict(id=story.intent),
            )
            == 1
        )


@pytest.mark.parametrize("resume", [False, True])
async def test_replacement_at_same_reference_stops_upload_or_reuse(
    story, ledger, resume
):
    job = await story.claim()
    if resume:
        # Simulate interruption immediately after transit commit. Re-claim
        # under a fresh token and reuse the earlier reference only if eligible.
        story.transit.ready.side_effect = RuntimeError("fixture interruption")
        with pytest.raises(RuntimeError, match="fixture interruption"):
            await story.run(job)
        story.transit.ready.side_effect = None
        with ledger.begin() as db:
            assert (
                db.scalar(
                    text("SELECT publish_step FROM post_intents WHERE id=:id"),
                    dict(id=story.intent),
                )
                == "transit_uploaded"
            )
            db.execute(
                text(
                    "UPDATE jobs SET state='ready',lease_token=NULL,locked_by=NULL,locked_until=NULL WHERE id=:id"
                ),
                dict(id=job["id"]),
            )
        renewed = await story.claim()
        assert renewed["lease_token"] != job["lease_token"]
        job = renewed
    story.fetch.return_value = b"different photo"
    assert await story.run(job) == pipeline.PARKED_CHANGED
    assert await story.outcome() == history.Evidence.REVIEW
    assert story.transit.upload.await_count == int(resume)
    assert story.meta.create_calls == story.meta.publish_calls == []


async def test_lost_publish_reply_is_not_retried(story):
    story.meta._publish_outcomes.append("transport")
    assert await story.run(await story.claim()) == pipeline.PARKED_AMBIGUOUS
    assert await story.duplicate() == pipeline.PARKED_AMBIGUOUS
    assert await story.outcome() == history.Evidence.UNCERTAIN
    assert len(story.meta.publish_calls) == 1


@pytest.mark.parametrize("story", [True], indirect=True)
async def test_simulation_never_reaches_an_adapter(story):
    assert await story.run(await story.claim()) == pipeline.POSTED_DRY_RUN
    assert await story.outcome() == history.Evidence.SIMULATED
    story.fetch.assert_not_awaited()
    story.transit.upload.assert_not_awaited()
    assert story.meta.create_calls == story.meta.publish_calls == []


@pytest.mark.parametrize("manual", ["disabled", "removed", "link"])
async def test_manual_resolution_precedes_pin_refusal(story, ledger, manual):
    with ledger.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                {
                    "disabled": "UPDATE workspaces SET api_publishing_enabled=false WHERE id=:ws",
                    "removed": "UPDATE media_items SET state='removed' WHERE workspace_id=:ws",
                    "link": "UPDATE media_items SET link_url='https://example.invalid/help' WHERE workspace_id=:ws",
                }[manual]
            ),
            {"ws": story.ws},
        )
    assert await story.run(await story.claim()) == (
        pipeline.PARKED_REMOVED if manual == "removed" else pipeline.PARKED_MANUAL
    )
    story.fetch.assert_not_awaited()
    story.transit.upload.assert_not_awaited()
    assert not story.meta.publish_calls


async def test_late_cancel_takes_priority_over_manual_review(
    story, ledger, monkeypatch
):
    load = pipeline._load

    async def cancelled(uow, job):
        ctx = await load(uow, job)
        with ledger.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            db.execute(
                text("UPDATE post_intents SET cancel_requested=true WHERE id=:intent"),
                {"intent": story.intent},
            )
            db.execute(
                text("UPDATE media_items SET state='removed' WHERE workspace_id=:ws"),
                {"ws": story.ws},
            )
        return ctx

    monkeypatch.setattr(pipeline, "_load", cancelled)
    assert await story.run(await story.claim()) == pipeline.CANCELLED
    story.fetch.assert_not_awaited()
    story.transit.upload.assert_not_awaited()
    assert not story.meta.publish_calls

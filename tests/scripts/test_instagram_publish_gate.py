"""Past-posts source durable stage/permit ownership under real tenant roles."""

import asyncio
from dataclasses import replace
from functools import partial
import importlib.util
import json
import subprocess
import uuid

import pytest
from sqlalchemy import text

from src.services.target import (
    commands,
    jobs,
    media_validation,
    prompts,
    publish_pipeline,
    provider_ops,
    publish_cap,
    refusal_evidence,
    source_policy,
)
from src.services.target.transit import (
    PastPostsUploadEvidence,
    PastPostsUploadUncertain,
)
from src.services.target.unit_of_work import in_transaction, unit_of_work
from tests.fixtures import fake_providers, validation_proofs
from tests.scripts import test_instagram_preparation_gate as preparation
from tests.scripts import test_instagram_observations_gate as observations
from tests.scripts import test_instagram_sources_gate as foundation
from tests.scripts import test_past_posts_composition_gate as composition

past_posts_engine = foundation.past_posts_engine
origin = foundation.origin
pytestmark = pytest.mark.integration


def module():
    assert importlib.util.find_spec("src.services.target.instagram_publish"), (
        "durable past-posts coordinator missing"
    )
    from src.services.target import instagram_publish

    return instagram_publish


class Transit:
    """The transit store. *landed* is its answer about a file sent before: there
    (True), not there (None), or an error in place of an answer."""

    def __init__(self, *, hold=None, uncertain=False, landed=None):
        self.calls = []
        self.lookups = []
        self.destroyed = []
        self.hold = hold
        self.started = asyncio.Event()
        self.uncertain = uncertain
        self.landed = landed

    def _created(self, ref, media_kind):
        return PastPostsUploadEvidence(
            ref, "a" * 32, 123, media_kind, "authenticated", "b" * 40
        )

    async def past_posts_lookup(self, public_id, *, resource_type):
        assert not in_transaction()
        self.lookups.append(public_id)
        if isinstance(self.landed, Exception):
            raise self.landed
        return self._created(public_id, resource_type) if self.landed else None

    def delivery_url(self, ref, *, media_kind, variant=0):
        return "https://fake-transit.invalid/" + ref

    async def destroy(self, ref, *, media_kind):
        assert not in_transaction()
        self.destroyed.append(ref)
        return True

    async def upload(self, data, *, workspace_id, media_kind, preallocated_ref):
        assert not in_transaction()
        self.calls.append(preallocated_ref)
        self.started.set()
        if self.hold is not None:
            await self.hold.wait()
        if self.uncertain:
            raise PastPostsUploadUncertain("past-posts upload uncertain")
        return self._created(preallocated_ref, media_kind)


async def put_to_approval(conn, chain, intent):
    """The story waits for approval, in a workspace Storydump posts for."""
    await conn.execute(
        text("UPDATE workspaces SET api_publishing_enabled=true WHERE id=:ws"),
        dict(ws=str(chain["ws"])),
    )
    for state in ("prompt_pending", "awaiting_approval"):
        await conn.execute(
            text("UPDATE post_intents SET state=:state WHERE id=:id"),
            dict(state=state, id=intent),
        )


async def ready(engine, chain):
    src, item, intent = await preparation.selected(engine, chain)
    selected, calls = preparation.service(engine, chain)
    await selected.selected_prepare(
        engine=engine, workspace_id=str(chain["ws"]), intent_id=intent
    )
    async with observations.uow(engine, chain) as conn:
        await put_to_approval(conn, chain, intent)
        from src.services.target.unit_of_work import apply_gucs

        await apply_gucs(
            conn,
            tenant_id=str(chain["ws"]),
            actor_kind="user",
            actor_user_id=str(chain["user"]),
        )
        await conn.execute(
            text(
                "UPDATE post_intents SET state='approved',approved_by_user_id=:user WHERE id=:id"
            ),
            dict(user=str(chain["user"]), id=intent),
        )
        await apply_gucs(conn, tenant_id=str(chain["ws"]), actor_kind="system")
        job = await lease_publish_job(conn, chain, intent)
    coordinator = module().PastPostsPipeline(
        capability=foundation.capability(), fetch_selected=selected.fetch_selected
    )
    return src, item, intent, job, coordinator, calls


async def lease_publish_job(conn, chain, intent):
    assert (
        await publish_cap.flip_to_publishing(
            conn,
            workspace_id=str(chain["ws"]),
            intent_id=intent,
            ig_account_id=str(chain["iga"]),
            local_date=await conn.scalar(text("SELECT current_date")),
            effective_cap=3,
        )
        is publish_cap.FlipOutcome.PROCEED
    )
    return await leased_job(conn, chain, intent)


async def leased_job(conn, chain, intent):
    """A claimed publish job of the story, in whatever state the story is."""
    token = str(uuid.uuid4())
    job = dict(
        (
            await conn.execute(
                text(
                    "INSERT INTO jobs(workspace_id,kind,lane,serialization_key,payload,state,lease_token,locked_by,locked_until,attempts,max_attempts) VALUES(:ws,'publish_pipeline','bulk',:key,CAST(:payload AS jsonb),'leased',:token,'past-posts-gate',clock_timestamp()+interval '5 minutes',1,5) RETURNING *"
                ),
                dict(
                    ws=str(chain["ws"]),
                    key="ig:" + str(chain["iga"]),
                    payload='{"v":1,"intent_id":"' + intent + '"}',
                    token=token,
                ),
            )
        )
        .mappings()
        .one()
    )
    return job


async def state(engine, chain, intent):
    async with observations.uow(engine, chain) as conn:
        row = dict(
            (
                await conn.execute(
                    text(
                        "SELECT i.publish_step,i.transit_asset_ref,p.* FROM post_intents i LEFT JOIN instagram_intent_provenance p ON p.workspace_id=i.workspace_id AND p.intent_id=i.id WHERE i.id=:id"
                    ),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        artifacts = [
            dict(x)
            for x in (
                await conn.execute(
                    text("SELECT * FROM instagram_artifacts WHERE intent_id=:id"),
                    dict(id=intent),
                )
            )
            .mappings()
            .all()
        ]
    return row, artifacts


async def off(engine, chain, src):
    async with observations.uow(engine, chain) as conn:
        await conn.execute(
            text(
                "UPDATE category_post_case_mix SET ratio=0 WHERE source_id=:id AND effective_to IS NULL"
            ),
            dict(id=src["source_id"]),
        )


def synthetic_video(tmp_path, color):
    path = tmp_path / f"{color}.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={color}:size=64x112:rate=25",
            "-t",
            "61",
            "-c:v",
            "libx264",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
        timeout=15,
    )
    return path.read_bytes()


async def validate_with_legacy_encoding(validate, source):
    return validation_proofs.legacy_video_validation(await validate(source))


@pytest.mark.parametrize("legacy", [True, False], ids=["legacy-stage", "new-trim"])
async def test_staged_video_preview_and_review_use_the_stored_capture(
    past_posts_engine, origin, monkeypatch, tmp_path, legacy
):
    from src import worker

    engine, ws = past_posts_engine, str(origin["ws"])
    clip = synthetic_video(tmp_path, "red")
    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr(
                media_validation,
                "validate_media",
                partial(validate_with_legacy_encoding, media_validation.validate_media),
            )
        (
            prepared,
            _,
            intent,
            binding,
            card_id,
        ) = await preparation.approved_past_posts_card(
            engine, origin, kind="video", content=clip
        )
        async with observations.uow(engine, origin) as conn:
            job = await lease_publish_job(conn, origin, intent)
        coordinator = module().PastPostsPipeline(
            capability=foundation.capability(), fetch_selected=prepared.fetch_selected
        )
        transit = Transit()
        await coordinator.stage(
            engine=engine, job=job, intent_id=intent, transit=transit
        )

    before = await preparation.proof(engine, origin, intent)
    capture = before["validation_capture"]
    assert before["transit_artifact_ref"] is not None
    assert capture["evidence"]["duration_seconds"] == "61"
    cutoff = "60" if legacy else "59.95"
    assert capture["evidence"]["trimmed_to_seconds"] == cutoff
    if not legacy:
        # Another encoding is now current. The review still reads the stage's cutoff.
        encoding = {**media_validation.story_video_encoding(), "trim_seconds": 58.75}
        monkeypatch.setattr(media_validation, "story_video_encoding", lambda: encoding)

    telegram = fake_providers.FakeTelegram()
    fetch = worker._card_media_fetch(engine, {}, fetch_selected=prepared.fetch_selected)
    poller = preparation.past_posts_card_poller(
        engine, origin, binding, telegram.transport(media_fetch=fetch)
    )
    assert (await poller.tick())["kind"] == "approval_prompt"
    assert (await poller.tick())["kind"] == "prompt_supersede"
    assert [call.method for call in telegram.calls] == [
        "sendMessage",
        "editMessageMedia",
    ]
    (edit,) = telegram.sent("editMessageMedia")
    media = json.loads(fake_providers.multipart_field(edit, "media"))
    assert media["type"] == "video" and clip in edit.body
    assert f"✂️ Trimmed to {cutoff} s" in media["caption"]
    after = await preparation.proof(engine, origin, intent)
    assert after["validation_capture"]["evidence"] == capture["evidence"]
    assert after["validation_fingerprint"] == before["validation_fingerprint"]
    assert after["transit_artifact_ref"] == before["transit_artifact_ref"]

    if legacy:
        altered, _ = preparation.service(
            engine, origin, kind="video", content=synthetic_video(tmp_path, "blue")
        )
        with pytest.raises(
            source_policy.MediaAdmissionPending,
            match="past_posts_revalidation_required",
        ):
            await altered.fetch_selected(
                engine=engine, workspace_id=ws, intent_id=intent
            )

    async with observations.uow(engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT payload->>'sent_as' FROM channel_outbox WHERE id=:id"),
                {"id": card_id},
            )
            == "media"
        )
        assert await publish_pipeline.park_for_review(
            conn,
            workspace_id=ws,
            intent_id=intent,
            from_state="publishing",
            tz="UTC",
            notice="Synthetic review",
        )
        review = await prompts.rerender_prompt(conn, intent_id=intent)
    assert f"✂️ Trimmed to {cutoff} s" in review["text"]
    assert await poller.tick() is not None
    assert await poller.tick() is not None
    assert await poller.tick() is None
    (review_edit,) = telegram.sent("editMessageCaption")
    assert f"✂️ Trimmed to {cutoff} s" in review_edit.json["caption"]
    assert "Needs review" in review_edit.json["caption"]
    assert len(telegram.sent("editMessageMedia")) == 1

    if legacy:
        from src.services.target.source_read_admission import SourceReadRefused

        validate = media_validation.validate_media

        async def source_goes_off(source):
            result = await validate(source)
            await off(engine, origin, before)
            return result

        monkeypatch.setattr(media_validation, "validate_media", source_goes_off)
        with pytest.raises(SourceReadRefused):
            await prepared.fetch_selected(
                engine=engine, workspace_id=ws, intent_id=intent
            )
        assert await preparation.proof(engine, origin, intent) == after


@pytest.mark.parametrize(
    "scenario",
    ["existing-media", "before-admission", "during-upload", "pending-media-edit"],
)
async def test_existing_video_card_restates_the_staged_cutoff(
    past_posts_engine, origin, monkeypatch, tmp_path, scenario
):
    from src import worker
    from src.services.target import intent_ledger, outbox

    engine, ws = past_posts_engine, str(origin["ws"])
    clip = synthetic_video(tmp_path, "red")
    encoding = media_validation.story_video_encoding()
    with monkeypatch.context() as patch:
        patch.setattr(
            media_validation,
            "story_video_encoding",
            lambda: {**encoding, "trim_seconds": 60},
        )
        (
            prepared,
            calls,
            intent,
            binding,
            _,
        ) = await preparation.approved_past_posts_card(
            engine, origin, kind="video", content=clip
        )
        async with observations.uow(engine, origin) as conn:
            approval = await prompts.rerender_prompt(conn, intent_id=intent)
        telegram = fake_providers.FakeTelegram()
        fetch = worker._card_media_fetch(
            engine, {}, fetch_selected=prepared.fetch_selected
        )
        poller = preparation.past_posts_card_poller(
            engine, origin, binding, telegram.transport(media_fetch=fetch)
        )
        assert (await poller.tick())["kind"] == "approval_prompt"
        if scenario != "pending-media-edit":
            assert (await poller.tick())["kind"] == "prompt_supersede"
            (preview,) = telegram.sent("editMessageMedia")
            caption = json.loads(fake_providers.multipart_field(preview, "media"))[
                "caption"
            ]
            assert "✂️ Trimmed to 60 s" in caption

    async with observations.uow(engine, origin) as conn:
        job = await lease_publish_job(conn, origin, intent)
    publishing = module()
    if scenario == "before-admission":

        async def racing_fetch(**kwargs):
            stage_read = await prepared.fetch_selected(**kwargs)
            with monkeypatch.context() as patch:
                patch.setattr(
                    media_validation,
                    "story_video_encoding",
                    lambda: {**encoding, "trim_seconds": 58.75},
                )
                assert (await fetch(approval["media"]))[0] == clip
            return stage_read

        racing = publishing.PastPostsPipeline(
            capability=foundation.capability(), fetch_selected=racing_fetch
        )
        skipped = Transit()
        with pytest.raises(
            publishing.PastPostsEffectRefused, match="past_posts_revalidation_required"
        ):
            await racing.stage(
                engine=engine, job=job, intent_id=intent, transit=skipped
            )
        assert skipped.calls == []
    coordinator = publishing.PastPostsPipeline(
        capability=foundation.capability(), fetch_selected=prepared.fetch_selected
    )
    resume = asyncio.Event()
    transit = Transit(hold=resume)
    stage = asyncio.create_task(
        coordinator.stage(engine=engine, job=job, intent_id=intent, transit=transit)
    )
    try:
        await asyncio.wait_for(transit.started.wait(), timeout=10)
        if scenario == "during-upload":
            with monkeypatch.context() as patch:
                patch.setattr(
                    media_validation,
                    "story_video_encoding",
                    lambda: {**encoding, "trim_seconds": 58.75},
                )
                assert (await fetch(approval["media"]))[0] == clip
    finally:
        resume.set()
        await stage

    proof = await preparation.proof(engine, origin, intent)
    assert proof["validation_capture"]["evidence"]["trimmed_to_seconds"] == "59.95"
    async with observations.uow(engine, origin) as conn:
        assert await publish_pipeline.park_for_review(
            conn,
            workspace_id=ws,
            intent_id=intent,
            from_state="publishing",
            tz="UTC",
            notice="Synthetic review",
        )
    provider_reads = len(calls)
    media_sent = scenario != "pending-media-edit"
    if not media_sent:
        assert await poller.tick() is not None  # the queued first edit
    assert await poller.tick() is not None
    assert await poller.tick() is not None
    assert await poller.tick() is None
    assert len(calls) == provider_reads
    assert len(telegram.sent("editMessageMedia")) == int(media_sent)
    method, field = (
        ("editMessageCaption", "caption") if media_sent else ("editMessageText", "text")
    )
    edits = telegram.sent(method)
    assert any("Needs review" in edit.json[field] for edit in edits)
    assert all("✂️ Trimmed to 59.95 s" in edit.json[field] for edit in edits)

    if scenario == "existing-media":
        async with observations.uow(engine, origin) as conn:
            await intent_ledger.transition(conn, intent, "failed")
            await outbox.restate_cards(
                conn,
                workspace_id=ws,
                binding_id=binding,
                intent_id=intent,
                outcome_text="Synthetic resolution",
            )
        assert await poller.tick() is not None
        resolution = telegram.sent("editMessageCaption")[-1].json["caption"]
        assert "Synthetic resolution" in resolution
        assert "✂️ Trimmed to 59.95 s" in resolution


async def test_video_upload_cannot_reattach_a_replaced_proof(
    past_posts_engine, origin, monkeypatch, tmp_path
):
    engine, ws = past_posts_engine, str(origin["ws"])
    prepared, _, intent, _, _ = await preparation.approved_past_posts_card(
        engine, origin, kind="video", content=synthetic_video(tmp_path, "red")
    )
    async with observations.uow(engine, origin) as conn:
        job = await lease_publish_job(conn, origin, intent)
    publishing = module()
    coordinator = publishing.PastPostsPipeline(
        capability=foundation.capability(), fetch_selected=prepared.fetch_selected
    )
    resume = asyncio.Event()
    transit = Transit(hold=resume)
    stage = asyncio.create_task(
        coordinator.stage(engine=engine, job=job, intent_id=intent, transit=transit)
    )
    try:
        await asyncio.wait_for(transit.started.wait(), timeout=10)
        changed, _ = preparation.service(
            engine, origin, kind="video", content=synthetic_video(tmp_path, "blue")
        )
        new_proof = await changed.fetch_selected(
            engine=engine, workspace_id=ws, intent_id=intent
        )
        encoding = {**media_validation.story_video_encoding(), "trim_seconds": 58.75}
        monkeypatch.setattr(media_validation, "story_video_encoding", lambda: encoding)
        with pytest.raises(
            source_policy.MediaAdmissionPending,
            match="past_posts_revalidation_required",
        ):
            await prepared.fetch_selected(
                engine=engine, workspace_id=ws, intent_id=intent
            )
    finally:
        resume.set()
        (completion,) = await asyncio.gather(stage, return_exceptions=True)
    assert isinstance(completion, publishing.PastPostsEffectRefused)
    assert completion.reason == "past_posts_revalidation_required"
    proof = await preparation.proof(engine, origin, intent)
    assert proof["validation_fingerprint"] == new_proof.validation.fingerprint
    assert proof["transit_artifact_ref"] is None
    with pytest.raises(
        source_policy.MediaAdmissionPending, match="past_posts_revalidation_required"
    ):
        await coordinator.stage(
            engine=engine, job=job, intent_id=intent, transit=transit
        )
    assert len(transit.calls) == 1


async def test_past_posts_admission_stage_and_permit_copy_are_atomic(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    transit = Transit()
    ref = await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=transit
    )
    row, artifacts = await state(past_posts_engine, origin, intent)
    assert row["publish_step"] == "transit_uploaded" and row["transit_asset_ref"] == ref
    assert (
        row["transit_artifact_ref"] == artifacts[0]["artifact_ref"]
        and artifacts[0]["outcome"] == "settled"
    )
    assert artifacts[0]["admitted_asset_ref"] == ref and len(transit.calls) == 1
    async with past_posts_engine.connect() as conn:
        from src.services.target.unit_of_work import apply_gucs

        await apply_gucs(conn, tenant_id=str(origin["ws"]), actor_kind="system")
        permit = await provider_ops.acquire_permit(
            conn,
            workspace_id=str(origin["ws"]),
            intent_id=intent,
            job_id=job["id"],
            lease_token=job["lease_token"],
            op_kind="container_create",
            past_posts_capability=foundation.capability(),
        )
    async with observations.uow(past_posts_engine, origin) as conn:
        copy = (
            (
                await conn.execute(
                    text(
                        "SELECT * FROM instagram_operation_provenance WHERE operation_id=:id"
                    ),
                    dict(id=permit["id"]),
                )
            )
            .mappings()
            .one()
        )
        assert (
            copy["transit_artifact_ref"] == row["transit_artifact_ref"]
            and copy["validation_fingerprint"] == row["validation_fingerprint"]
        )


async def unfinished(c, engine, job, intent, *, cut_off=False):
    """The name of an upload whose record stays open: its answer proved nothing,
    or it was cut off with its worker."""
    m = module()
    transit = Transit(hold=asyncio.Event() if cut_off else None, uncertain=True)
    first = asyncio.create_task(
        c.stage(engine=engine, job=job, intent_id=intent, transit=transit)
    )
    if cut_off:
        await transit.started.wait()
        for send in tuple(c._completions):
            send.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    else:
        with pytest.raises(
            m.PastPostsEffectRefused, match="past_posts_upload_uncertain"
        ):
            await first
    [ref] = transit.calls
    return ref


@pytest.mark.parametrize("landed", [None, True], ids=["not-there", "there"])
@pytest.mark.parametrize("cut_off", [False, True], ids=["refused", "cut-off"])
async def test_an_unfinished_upload_is_finished_under_its_own_name(
    past_posts_engine, origin, cut_off, landed
):
    """The next try asks the store for the name the record holds, and sends the
    file under it again only when it is not there. So the story goes on, and no
    file exists that no record names."""
    m = module()
    _, _, intent, job, c, _ = await ready(past_posts_engine, origin)
    ref = await unfinished(c, past_posts_engine, job, intent, cut_off=cut_off)
    _, [record] = await state(past_posts_engine, origin, intent)
    assert record["outcome"] == ("unsettled" if cut_off else "uncertain")
    restarted = m.PastPostsPipeline(
        capability=foundation.capability(), fetch_selected=c.fetch_selected
    )
    transit = Transit(landed=landed)
    staged = await restarted.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=transit
    )
    row, [record] = await state(past_posts_engine, origin, intent)
    assert staged == row["transit_asset_ref"] == record["admitted_asset_ref"] == ref
    assert row["transit_artifact_ref"] == record["artifact_ref"]
    assert record["outcome"] == "settled"
    assert transit.lookups == [ref] and transit.calls == ([] if landed else [ref])


async def test_a_store_that_answers_neither_yes_nor_no_is_sent_nothing(
    past_posts_engine, origin
):
    m = module()
    _, _, intent, job, c, _ = await ready(past_posts_engine, origin)
    ref = await unfinished(c, past_posts_engine, job, intent)
    transit = Transit(landed=TimeoutError("no answer"))
    with pytest.raises(m.PastPostsEffectRefused, match="past_posts_upload_uncertain"):
        await c.stage(
            engine=past_posts_engine, job=job, intent_id=intent, transit=transit
        )
    row, [record] = await state(past_posts_engine, origin, intent)
    assert transit.lookups == [ref] and transit.calls == []
    assert record["outcome"] == "uncertain" and row["transit_asset_ref"] is None


async def test_a_first_send_that_still_lands_settles_the_same_record(
    past_posts_engine, origin
):
    """Two sends of one name, the first of them slow: one file, one record."""
    module()
    _, _, intent, job, c, _ = await ready(past_posts_engine, origin)
    first = Transit(hold=asyncio.Event())
    waiter = asyncio.create_task(
        c.stage(engine=past_posts_engine, job=job, intent_id=intent, transit=first)
    )
    await first.started.wait()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    second = Transit()
    ref = await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=second
    )
    first.hold.set()
    await c.wait_completions()
    row, [record] = await state(past_posts_engine, origin, intent)
    assert first.calls == second.calls == [ref] == [row["transit_asset_ref"]]
    assert record["outcome"] == "settled" and record["cleanup_state"] == "pending"


async def test_an_unfinished_upload_without_a_name_is_never_sent_again(
    past_posts_engine, origin
):
    """A record that names no file: nothing can be asked for, so nothing is sent."""
    m = module()
    _, _, intent, job, c, _ = await ready(past_posts_engine, origin)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "INSERT INTO instagram_artifacts(workspace_id,source_id,data_generation_id,"
                "observation_revision,media_item_id,intent_id,kind,capture_epoch,"
                "policy_revision,selected_asset_identity,validation_fingerprint,"
                "upload_attempt_id,admitted_at,outcome) SELECT workspace_id,source_id,"
                "capture_generation_id,capture_observation_revision,media_item_id,"
                "intent_id,'transit',capture_epoch,last_authorized_policy_revision,"
                "selected_asset_identity,validation_fingerprint,gen_random_uuid(),now(),"
                "'uncertain' FROM instagram_intent_provenance WHERE intent_id=:id"
            ),
            dict(id=intent),
        )
    transit = Transit()
    with pytest.raises(m.PastPostsEffectRefused, match="past_posts_upload_uncertain"):
        await c.stage(
            engine=past_posts_engine, job=job, intent_id=intent, transit=transit
        )
    assert transit.lookups == [] and transit.calls == []


async def test_cancelled_waiter_late_success_after_off_records_cleanup_only(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    release = asyncio.Event()
    transit = Transit(hold=release)
    waiter = asyncio.create_task(
        c.stage(engine=past_posts_engine, job=job, intent_id=intent, transit=transit)
    )
    await transit.started.wait()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await off(past_posts_engine, origin, src)
    release.set()
    await c.wait_completions()
    row, artifacts = await state(past_posts_engine, origin, intent)
    assert row["publish_step"] == "none" and row["transit_asset_ref"] is None
    assert (
        len(artifacts) == 1
        and artifacts[0]["outcome"] == "settled"
        and artifacts[0]["cleanup_state"] == "pending"
    )
    assert len(transit.calls) == 1


async def test_off_before_admission_denies_upload(past_posts_engine, origin):
    m = module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    await off(past_posts_engine, origin, src)
    transit = Transit()
    with pytest.raises(m.PastPostsEffectRefused, match="source_off"):
        await c.stage(
            engine=past_posts_engine, job=job, intent_id=intent, transit=transit
        )
    assert (
        transit.calls == []
        and (await state(past_posts_engine, origin, intent))[1] == []
    )


async def test_stage_failure_rolls_back_bundle_but_keeps_created_owner(
    past_posts_engine, origin, monkeypatch
):
    m = module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    original = m._write_stage

    async def fault(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("stage transaction fault")

    monkeypatch.setattr(m, "_write_stage", fault)
    with pytest.raises(RuntimeError, match="stage transaction fault"):
        await c.stage(
            engine=past_posts_engine, job=job, intent_id=intent, transit=Transit()
        )
    row, artifacts = await state(past_posts_engine, origin, intent)
    assert row["publish_step"] == "none" and row["transit_artifact_ref"] is None
    assert (
        artifacts[0]["outcome"] == "settled"
        and artifacts[0]["cleanup_state"] == "pending"
    )


async def test_stale_lease_completion_cannot_stage(past_posts_engine, origin):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    release = asyncio.Event()
    transit = Transit(hold=release)
    waiter = asyncio.create_task(
        c.stage(engine=past_posts_engine, job=job, intent_id=intent, transit=transit)
    )
    await transit.started.wait()
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "UPDATE jobs SET locked_until=clock_timestamp()-interval '1 second' WHERE id=:id"
            ),
            dict(id=job["id"]),
        )
    release.set()
    with pytest.raises(jobs.JobFenced):
        await waiter
    row, artifacts = await state(past_posts_engine, origin, intent)
    assert (
        row["publish_step"] == "none"
        and row["transit_artifact_ref"] is None
        and artifacts[0]["outcome"] == "settled"
    )


async def permit(engine, chain, intent, job, *, kind="container_create"):
    from src.services.target.unit_of_work import apply_gucs

    async with engine.connect() as conn:
        await apply_gucs(conn, tenant_id=str(chain["ws"]), actor_kind="system")
        return await provider_ops.acquire_permit(
            conn,
            workspace_id=str(chain["ws"]),
            intent_id=intent,
            job_id=job["id"],
            lease_token=job["lease_token"],
            op_kind=kind,
            past_posts_capability=foundation.capability(),
        )


async def test_off_on_renewal_keeps_created_proof_and_does_not_fetch(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    transit = Transit()
    await c.stage(engine=past_posts_engine, job=job, intent_id=intent, transit=transit)
    before, artifacts = await state(past_posts_engine, origin, intent)
    reads = len(calls)
    await off(past_posts_engine, origin, src)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "UPDATE category_post_case_mix SET ratio=1 WHERE source_id=:id AND effective_to IS NULL"
            ),
            dict(id=src["source_id"]),
        )
        await conn.execute(
            text(
                "UPDATE media_sources SET source_use_epoch=source_use_epoch+2 WHERE id=:id"
            ),
            dict(id=src["source_id"]),
        )
    issued = await permit(past_posts_engine, origin, intent, job)
    after, retained = await state(past_posts_engine, origin, intent)
    assert len(calls) == reads and len(transit.calls) == 1 and retained == artifacts
    assert after["capture_epoch"] == before["capture_epoch"] + 2
    async with observations.uow(past_posts_engine, origin) as conn:
        copied = (
            await conn.execute(
                text(
                    "SELECT capture_epoch FROM instagram_operation_provenance WHERE operation_id=:id"
                ),
                dict(id=issued["id"]),
            )
        ).scalar_one()
        audit = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM audit_events WHERE entity_id=:id AND detail->>'reason'='past_posts_authorization_renewed'"
                ),
                dict(id=intent),
            )
        ).scalar_one()
        assert copied == after["capture_epoch"] and audit == 1


async def test_deleted_stage_never_authorizes_new_permit(past_posts_engine, origin):
    m = module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=Transit()
    )
    row, artifacts = await state(past_posts_engine, origin, intent)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "UPDATE instagram_past_posts_generations SET lifecycle='deletion_pending' WHERE id=:id"
            ),
            dict(id=str(row["staged_generation_id"])),
        )
    with pytest.raises(m.PastPostsEffectRefused, match="past_posts_generation_deleted"):
        await permit(past_posts_engine, origin, intent, job)
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT count(*) FROM provider_operations WHERE intent_id=:id"),
                dict(id=intent),
            )
            == 0
        )
    assert (await state(past_posts_engine, origin, intent))[1] == artifacts


async def test_permit_and_copy_rollback_on_final_lease_failure(
    past_posts_engine, origin, monkeypatch
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=Transit()
    )

    async def expired(*args, **kwargs):
        return False

    monkeypatch.setattr(provider_ops, "_lease_is_live", expired)
    with pytest.raises(provider_ops.PermitRefused):
        await permit(past_posts_engine, origin, intent, job)
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT count(*) FROM provider_operations WHERE intent_id=:id"),
                dict(id=intent),
            )
            == 0
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM instagram_operation_provenance WHERE intent_id=:id"
                ),
                dict(id=intent),
            )
            == 0
        )


async def test_an_unfinished_upload_does_not_refuse_a_release(
    past_posts_engine, origin
):
    module()
    _, _, intent, job, c, _ = await ready(past_posts_engine, origin)
    ref = await unfinished(c, past_posts_engine, job, intent)
    assert not await c.release_stale_stage(
        engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
    )
    _, [record] = await state(past_posts_engine, origin, intent)
    assert (record["admitted_asset_ref"], record["outcome"]) == (ref, "uncertain")


async def test_restaging_releases_whole_bundle_and_retains_old_owner(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    transit = Transit()
    old = await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=transit
    )
    before, artifacts = await state(past_posts_engine, origin, intent)
    await observations.observe(
        past_posts_engine, origin, src, observations.bundle(attribution="not_detected")
    )
    assert await c.release_stale_stage(
        engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
    )
    released, retained = await state(past_posts_engine, origin, intent)
    assert (
        released["transit_artifact_ref"] is None
        and released["staged_generation_id"] is None
        and released["staged_observation_revision"] is None
    )
    assert (
        released["publish_step"] == "none"
        and released["transit_asset_ref"] is None
        and retained == artifacts
    )
    new = await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=transit
    )
    after, retained = await state(past_posts_engine, origin, intent)
    assert new != old and len(transit.calls) == 2 and len(retained) == 2
    assert (
        after["capture_observation_revision"] > before["capture_observation_revision"]
    )
    assert all(a["cleanup_state"] == "pending" for a in retained)


async def no_sleep(seconds):
    return None


async def test_actual_past_posts_pipeline_never_uses_drive_fetch_and_copies_both_permits(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    from src.services.target import publish_pipeline
    from src.services.target.meta_adapter import StubMetaAdapter

    async def drive_forbidden(*args):
        raise AssertionError("past-posts source used Drive fetch")

    transit = Transit()
    meta = StubMetaAdapter()
    result = await publish_pipeline.run_publish_pipeline(
        job,
        engine=past_posts_engine,
        meta=meta,
        transit=transit,
        media_fetch=drive_forbidden,
        past_posts=c,
        sleep=no_sleep,
    )
    assert (
        result == publish_pipeline.POSTED
        and len(transit.calls) == 1
        and len(meta.create_calls) == len(meta.publish_calls) == 1
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM instagram_operation_provenance WHERE intent_id=:id"
                ),
                dict(id=intent),
            )
            == 2
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM instagram_artifacts WHERE intent_id=:id AND outcome='settled' AND cleanup_state='pending'"
                ),
                dict(id=intent),
            )
            == 1
        )


async def run_and_tell(engine, job, *, past_posts, transit, meta=None):
    """How the pipeline ends *job*, and the causes it told the operators."""
    from src.services.target.meta_adapter import StubMetaAdapter

    told = []

    async def notice(given_up):
        told.append(given_up.key)

    outcome = await publish_pipeline.run_publish_pipeline(
        job,
        engine=engine,
        meta=meta or StubMetaAdapter(),
        transit=transit,
        media_fetch=None,
        past_posts=past_posts,
        ops_notice=notice,
        sleep=no_sleep,
    )
    return outcome, told


async def waited(engine, chain, intent, waits):
    """The story as *waits* earlier tries left it."""
    async with observations.uow(engine, chain) as conn:
        await conn.execute(
            text(
                "UPDATE post_intents SET attempts_by_step=jsonb_build_object("
                "'v',1,'past_posts_waits',CAST(:waits AS integer)) WHERE id=:id"
            ),
            dict(waits=waits, id=intent),
        )


@pytest.mark.parametrize(
    "waits,ended,state_after",
    [
        (3, (publish_pipeline.RETRY_SCHEDULED, []), "approved"),
        (4, (publish_pipeline.POISONED, ["storage"]), "review_required"),
    ],
    ids=["fourth-try", "fifth-try"],
)
async def test_an_upload_the_storage_never_confirmed_is_tried_five_times_then_told(
    past_posts_engine, origin, waits, ended, state_after
):
    """A past post whose upload brought no answer that proves it waits for its
    next try, as a file from Google Drive does. After the last one the story is
    in review and the operators hear that the media storage did not carry it."""
    _, _, intent, job, coordinator, _ = await ready(past_posts_engine, origin)
    await waited(past_posts_engine, origin, intent, waits)
    assert (
        await run_and_tell(
            past_posts_engine,
            job,
            past_posts=coordinator,
            transit=Transit(uncertain=True),
        )
        == ended
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT state FROM post_intents WHERE id=:id"), dict(id=intent)
            )
            == state_after
        )


async def test_post_again_posts_a_story_whose_upload_was_never_confirmed(
    past_posts_engine, origin
):
    """Post again, on a story in review whose post a sync has read again in
    between. A record belongs to the reading of the post it was admitted for, so
    the unfinished upload is finished first, then the story's file goes up for
    the new reading. The story is posted once, and no file stays."""
    from src.services.target.meta_adapter import StubMetaAdapter

    src, _, intent, job, coordinator, _ = await ready(past_posts_engine, origin)
    await waited(past_posts_engine, origin, intent, 4)
    refused = Transit(uncertain=True)
    assert await run_and_tell(
        past_posts_engine, job, past_posts=coordinator, transit=refused
    ) == (publish_pipeline.POISONED, ["storage"])
    await observations.observe(
        past_posts_engine, origin, src, observations.bundle(attribution="not_detected")
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        assert await publish_cap.resolve_retry(
            conn,
            intent_id=intent,
            workspace_id=str(origin["ws"]),
            ig_account_id=str(origin["iga"]),
            attempts_by_step={"v": 1, "retries": 1},
        )
        again = await leased_job(conn, origin, intent)
    transit, meta = Transit(), StubMetaAdapter()
    assert await run_and_tell(
        past_posts_engine, again, past_posts=coordinator, transit=transit, meta=meta
    ) == (publish_pipeline.POSTED, [])
    [old] = refused.calls
    row, records = await state(past_posts_engine, origin, intent)
    new = row["transit_asset_ref"]
    assert new != old and transit.lookups == [old] and transit.calls == [old, new]
    assert {r["admitted_asset_ref"]: r["outcome"] for r in records} == {
        old: "settled",
        new: "settled",
    }
    assert sorted(transit.destroyed) == sorted((old, new))
    assert len(meta.create_calls) == len(meta.publish_calls) == 1


async def waiting(engine, chain):
    """A past-posts story whose file was checked and that waits for approval."""
    src, _, intent = await preparation.selected(engine, chain)
    selected, calls = preparation.service(engine, chain)
    await selected.selected_prepare(
        engine=engine, workspace_id=str(chain["ws"]), intent_id=intent
    )
    async with observations.uow(engine, chain) as conn:
        await put_to_approval(conn, chain, intent)
    coordinator = module().PastPostsPipeline(
        capability=foundation.capability(), fetch_selected=selected.fetch_selected
    )
    return src, intent, coordinator, calls


class TakenBack(Exception):
    """Ends the unit of work of an approval that is not to stay."""


async def approve(engine, chain, intent, *, channel="web", keep=True):
    """Approve through the command port, as its buttons on the web and on the
    Telegram card do: None, or why it is refused. Without *keep* an approval is
    rolled back."""
    command = commands.Command(
        kind="approve",
        workspace_id=str(chain["ws"]),
        actor_user_id=str(chain["user"]),
        channel=channel,
        args={"intent_id": str(intent)},
    )
    try:
        async with unit_of_work(
            engine,
            str(chain["ws"]),
            actor_kind="user",
            actor_user_id=str(chain["user"]),
            channel=channel,
        ).begin() as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            result = await commands.execute(conn, command)
            assert result.outcome == "enqueued"
            if not keep:
                raise TakenBack
    except TakenBack:
        return None
    except commands.CommandRefused as refused:
        assert refused.reason == "media_unsuitable"
        return refused.facts["source_reason"]


async def read_again(engine, chain, src, parent="123"):
    """A sync reads the post once more, with nothing changed in it."""
    await observations.observe(
        engine, chain, src, observations.bundle(parent, attribution="not_detected")
    )


@pytest.mark.parametrize(
    "how,channel", [("read_again", "telegram"), ("reconnected", "web")]
)
async def test_a_waiting_story_is_approved_and_posted_after_its_post_is_read_again(
    past_posts_engine, origin, how, channel
):
    """The read ends the check of the story's file, and so does the first read
    after a reconnect. The story was checked before, so Approve still takes it,
    and the publish fetches and checks the file before the story is posted."""
    src, intent, coordinator, calls = await waiting(past_posts_engine, origin)
    if how == "reconnected":
        src = await foundation.ensure(
            past_posts_engine, origin, foundation.authorization()
        )
        assert (
            await approve(past_posts_engine, origin, intent) == "awaiting_reobservation"
        )
    await read_again(past_posts_engine, origin, src)
    before = await preparation.proof(past_posts_engine, origin, intent)
    assert before["validation_state"] == "pending"
    fetched = len(calls)

    assert await approve(past_posts_engine, origin, intent, channel=channel) is None

    assert len(calls) == fetched
    async with observations.uow(past_posts_engine, origin) as conn:
        job = dict(
            (
                await conn.execute(
                    text(
                        "UPDATE jobs SET state='leased',lease_token=gen_random_uuid(),"
                        "locked_by='past-posts-gate',attempts=1,"
                        "locked_until=clock_timestamp()+interval '5 minutes'"
                        " WHERE kind='publish_pipeline' AND payload->>'intent_id'=:id"
                        " RETURNING *"
                    ),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
    transit = Transit()
    assert await run_and_tell(
        past_posts_engine, job, past_posts=coordinator, transit=transit
    ) == (publish_pipeline.POSTED, [])
    assert len(calls) > fetched and len(transit.calls) == 1
    after = await preparation.proof(past_posts_engine, origin, intent)
    assert after["validation_state"] == "supported"


#: Examples of what still keeps a story whose file was checked before from being
#: approved: the reason Approve gives, the edit that causes it, and the edit that
#: takes it back.
STILL_REFUSED = {
    "too_recent": (
        "UPDATE instagram_source_policies SET minimum_age_days=36500",
        "UPDATE instagram_source_policies SET minimum_age_days=90",
    ),
    "source_off": (
        "UPDATE category_post_case_mix SET ratio=0 WHERE category='Instagram past posts'",
        "UPDATE category_post_case_mix SET ratio=1 WHERE category='Instagram past posts'",
    ),
    "unavailable": (
        "UPDATE instagram_media_index SET availability='unavailable'",
        "UPDATE instagram_media_index SET availability='available'",
    ),
    "selected_asset_changed": (
        "UPDATE instagram_media_assets SET asset_media_id='777'",
        "UPDATE instagram_media_assets SET asset_media_id='123'",
    ),
    # A dry run fetches nothing, so nothing would check the file again.
    "validation_pending": (
        "UPDATE workspaces SET dry_run_mode=true",
        "UPDATE workspaces SET dry_run_mode=false",
    ),
}


async def test_a_file_checked_before_opens_nothing_else(
    past_posts_engine, origin, sync_conn
):
    """The reasons in `STILL_REFUSED` still stand, each by its own name, and a
    file that was never checked is never admitted."""
    src, intent, _, _ = await waiting(past_posts_engine, origin)
    await read_again(past_posts_engine, origin, src)

    def edit(sql, *params):
        with sync_conn.cursor() as cur:
            cur.execute(sql, params)
            assert cur.rowcount
        sync_conn.commit()

    for reason, (change, back) in STILL_REFUSED.items():
        edit(change)
        assert await approve(past_posts_engine, origin, intent) == reason
        edit(back)
    assert await approve(past_posts_engine, origin, intent, keep=False) is None
    edit(
        "UPDATE instagram_intent_provenance SET validation_fingerprint=NULL"
        " WHERE intent_id=%s",
        intent,
    )
    assert await approve(past_posts_engine, origin, intent) == "validation_pending"


async def test_a_sign_in_that_does_not_show_the_post_opens_nothing(
    past_posts_engine, origin
):
    """Another Instagram account lists other posts. The check of a file the
    earlier sign-in showed admits nothing under the new one."""
    _, intent, _, _ = await waiting(past_posts_engine, origin)
    src = await foundation.ensure(
        past_posts_engine,
        origin,
        replace(foundation.authorization(), subject_id="another-subject"),
    )
    await read_again(past_posts_engine, origin, src, parent="999")
    assert await approve(past_posts_engine, origin, intent) == "awaiting_reobservation"


async def test_a_drive_story_is_approved_for_a_working_account_alone(
    past_posts_engine, origin, sync_conn
):
    """A Drive story has no such check to lose, so Approve asks for it as ever:
    an account whose login must be renewed is refused."""
    intent = str(origin["intent"])
    async with observations.uow(past_posts_engine, origin) as conn:
        await put_to_approval(conn, origin, intent)
    assert await approve(past_posts_engine, origin, intent, keep=False) is None
    with sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE ig_accounts SET state='reauth_required' WHERE id=%s",
            (str(origin["iga"]),),
        )
    sync_conn.commit()
    assert await approve(past_posts_engine, origin, intent) == "destination_not_allowed"


async def test_an_approved_past_post_this_worker_cannot_read_is_told_too(
    past_posts_engine, origin
):
    _, _, intent, job, _, _ = await ready(past_posts_engine, origin)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text("UPDATE post_intents SET state='approved' WHERE id=:id"),
            dict(id=intent),
        )
    transit = Transit()
    assert await run_and_tell(
        past_posts_engine, job, past_posts=None, transit=transit
    ) == (
        publish_pipeline.POISONED,
        ["error:past_posts_pipeline_not_configured"],
    )
    assert transit.lookups == [] and transit.calls == []


async def test_container_ready_restaging_recreates_container_with_new_generation(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    transit = Transit()
    oldref = await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=transit
    )
    first = await permit(past_posts_engine, origin, intent, job)
    async with observations.uow(past_posts_engine, origin) as conn:
        await provider_ops.resolve_permit(
            conn,
            op_id=first["id"],
            outcome="succeeded",
            response_ref={"v": 1, "container_id": "old-confirmed"},
        )
        await conn.execute(
            text(
                "UPDATE post_intents SET ig_container_id='old-confirmed',publish_step='container_ready' WHERE id=:id"
            ),
            dict(id=intent),
        )
        before = dict(
            (
                await conn.execute(
                    text(
                        "SELECT * FROM instagram_operation_provenance WHERE operation_id=:id"
                    ),
                    dict(id=first["id"]),
                )
            )
            .mappings()
            .one()
        )
    await observations.observe(
        past_posts_engine, origin, src, observations.bundle(attribution="not_detected")
    )
    from src.services.target import publish_pipeline
    from src.services.target.meta_adapter import StubMetaAdapter

    async def drive_forbidden(*args):
        raise AssertionError("past-posts source used Drive fetch")

    meta = StubMetaAdapter()
    assert (
        await publish_pipeline.run_publish_pipeline(
            job,
            engine=past_posts_engine,
            meta=meta,
            transit=transit,
            media_fetch=drive_forbidden,
            past_posts=c,
            sleep=no_sleep,
        )
        == publish_pipeline.POSTED
    )
    assert (
        len(transit.calls) == 2
        and transit.calls[-1] != oldref
        and len(meta.create_calls) == 1
    )
    assert meta.publish_calls[0]["container_id"] != "old-confirmed"
    async with observations.uow(past_posts_engine, origin) as conn:
        generations = list(
            (
                await conn.execute(
                    text(
                        "SELECT generation FROM provider_operations WHERE intent_id=:id AND op_kind='container_create' ORDER BY generation"
                    ),
                    dict(id=intent),
                )
            ).scalars()
        )
        retained = dict(
            (
                await conn.execute(
                    text(
                        "SELECT * FROM instagram_operation_provenance WHERE operation_id=:id"
                    ),
                    dict(id=first["id"]),
                )
            )
            .mappings()
            .one()
        )
        assert generations == [1, 2] and retained == before


async def test_caught_permit_refusal_then_outer_commit_cannot_keep_effect_rows(
    past_posts_engine, origin, monkeypatch
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    await c.stage(
        engine=past_posts_engine, job=job, intent_id=intent, transit=Transit()
    )

    async def expired(*args, **kwargs):
        return False

    monkeypatch.setattr(provider_ops, "_lease_is_live", expired)
    from src.services.target.unit_of_work import apply_gucs

    async with past_posts_engine.connect() as conn:
        await apply_gucs(conn, tenant_id=str(origin["ws"]), actor_kind="system")
        with pytest.raises(provider_ops.PermitRefused):
            await provider_ops.acquire_permit(
                conn,
                workspace_id=str(origin["ws"]),
                intent_id=intent,
                job_id=job["id"],
                lease_token=job["lease_token"],
                op_kind="container_create",
                past_posts_capability=foundation.capability(),
            )
        await conn.commit()
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT count(*) FROM provider_operations WHERE intent_id=:id"),
                dict(id=intent),
            )
            == 0
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM instagram_operation_provenance WHERE intent_id=:id"
                ),
                dict(id=intent),
            )
            == 0
        )


async def test_past_posts_pipeline_missing_coordinator_fails_closed(
    past_posts_engine, origin
):
    module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    from src.services.target import publish_pipeline
    from src.services.target.meta_adapter import StubMetaAdapter

    async def forbidden(*args):
        raise AssertionError("uncomposed past-posts source made a media request")

    transit = Transit()
    meta = StubMetaAdapter()
    assert (
        await publish_pipeline.run_publish_pipeline(
            job,
            engine=past_posts_engine,
            meta=meta,
            transit=transit,
            media_fetch=forbidden,
            sleep=no_sleep,
        )
        == publish_pipeline.POISONED
    )
    assert not transit.calls and not meta.create_calls and not meta.publish_calls


async def test_committed_publish_prevents_restaging_and_another_upload(
    past_posts_engine, origin
):
    m = module()
    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    transit = Transit()
    await c.stage(engine=past_posts_engine, job=job, intent_id=intent, transit=transit)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "UPDATE post_intents SET ig_container_id='confirmed',publish_step='container_ready' WHERE id=:id"
            ),
            dict(id=intent),
        )
    await permit(past_posts_engine, origin, intent, job, kind="publish")
    with pytest.raises(
        m.PastPostsEffectRefused, match="past_posts_operation_unresolved"
    ):
        await c.release_stale_stage(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    with pytest.raises(
        m.PastPostsEffectRefused, match="past_posts_operation_unresolved"
    ):
        await c.stage(
            engine=past_posts_engine, job=job, intent_id=intent, transit=transit
        )
    assert transit.lookups == [] and len(transit.calls) == 1


@pytest.mark.parametrize(
    "live_state", ["scheduled", "prompt_pending", "awaiting_approval"]
)
@pytest.mark.parametrize("failure", ["gone", "unsupported"])
async def test_bound_early_card_content_failure_parks_review(
    past_posts_engine, origin, live_state, failure
):
    # A gone slide is proved against the indexed slide count: a carousel.
    src, item, intent = await preparation.selected(
        past_posts_engine, origin, carousel=failure == "gone"
    )
    selected, calls = preparation.service(
        past_posts_engine,
        origin,
        changed_child="456" if failure == "gone" else None,
        content=b"unsupported" if failure == "unsupported" else None,
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        for state_name in ("prompt_pending", "awaiting_approval"):
            if live_state == "scheduled" or (
                live_state == "prompt_pending" and state_name == "awaiting_approval"
            ):
                break
            await conn.execute(
                text("UPDATE post_intents SET state=:state WHERE id=:id"),
                dict(state=state_name, id=intent),
            )
    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=selected.selected_prepare,
    )
    await c.selected_prepare(
        engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        row = (
            (
                await conn.execute(
                    text("SELECT state,last_error FROM post_intents WHERE id=:id"),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        assert row["state"] == "review_required"
        assert row["last_error"]["error"]["reason"] == "past_posts_content_unavailable"
        p = (
            (
                await conn.execute(
                    text(
                        "SELECT selected_asset_identity,selection_observation_revision FROM instagram_intent_provenance WHERE intent_id=:id"
                    ),
                    {"id": intent},
                )
            )
            .mappings()
            .one()
        )
        assert (
            p["selected_asset_identity"] == "123"
            and p["selection_observation_revision"] == 1
        )
        if failure == "gone":
            assert (
                await conn.scalar(
                    text("SELECT state FROM media_items WHERE id=:id"),
                    {"id": item.media_item_id},
                )
                == "removed"
            )
    assert "scontent.cdninstagram.com" not in calls if failure == "gone" else True


async def test_a_story_whose_slide_a_complete_read_lacked_parks_with_proof(
    past_posts_engine, origin
):
    """A complete read that lacked the story's slide leaves the slide to the
    story's own fetch, so the story is parked for review with the slide's
    evidence, never left to expire unnoticed."""
    src, item, intent = await preparation.selected(
        past_posts_engine, origin, carousel=True
    )
    await observations.observe(
        past_posts_engine, origin, src, preparation.lacking_123("456")
    )
    selected, calls = preparation.service(
        past_posts_engine, origin, changed_child="456"
    )
    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=selected.selected_prepare,
    )
    await c.selected_prepare(
        engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        row = await observations.row(
            conn, "SELECT state,last_error FROM post_intents WHERE id=:id", id=intent
        )
    assert row["state"] == "review_required"
    error = row["last_error"]["error"]
    assert error["reason"] == "past_posts_content_unavailable"
    refusal = error["refusal"]
    assert (
        refusal["kind"],
        refusal["slide_count"],
        refusal["expected_slide_count"],
    ) == ("slide_gone", 1, 2)
    assert calls == ["graph.instagram.com"] * 4


#: A slide judged gone as the preparation raises it: the adapter's facts, the
#: turn's counters, the slide count the index recorded and the count the slide
#: was judged against.
REFUSAL = {
    "v": 1,
    "kind": "slide_gone",
    "children": 1,
    "complete": True,
    "counters": {
        "graph_attempts": 2,
        "observed_parents": 1,
        "source_fence_drop": 3,
        "listed_parents": 4,
        "cdn_attempts": 5,
    },
    "slide_count": 2,
    "expected_slide_count": 2,
}


async def parked_after(engine, chain, pending):
    """A bound card parked by a preparation that raises `pending`: the story's
    row, with whether its `last_error` holds an `evidence` key, and the details
    of the audit rows that carry the park's reason."""
    src, item, intent = await preparation.selected(engine, chain)
    selected, _ = preparation.service(engine, chain)
    await selected.selected_prepare(
        engine=engine, workspace_id=str(chain["ws"]), intent_id=intent
    )

    async def refuse(**kwargs):
        raise pending

    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=refuse,
    )
    await c.selected_prepare(
        engine=engine, workspace_id=str(chain["ws"]), intent_id=intent
    )
    async with observations.uow(engine, chain) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT state,last_error,last_error ? 'evidence' AS has_evidence FROM post_intents WHERE id=:id"
                    ),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        details = list(
            (
                await conn.execute(
                    text(
                        "SELECT detail FROM audit_events WHERE entity_id=:id AND detail->>'reason'='past_posts_content_unavailable'"
                    ),
                    dict(id=intent),
                )
            ).scalars()
        )
    return row, details


async def test_park_records_the_refusal_evidence_on_the_story_and_in_the_audit(
    past_posts_engine, origin
):
    """The park keeps the evidence the preparation's refusal carried beside its
    reason: the story's `last_error -> 'error' -> 'refusal'` and the audit
    detail's `refusal` are that evidence. Nothing is written under
    `last_error -> 'evidence'`; the gate's workspace has no push binding, so the
    customer-notified latch that shares that key is not written either."""
    row, details = await parked_after(
        past_posts_engine,
        origin,
        source_policy.MediaAdmissionPending("asset_unavailable", evidence=REFUSAL),
    )
    assert row["state"] == "review_required"
    assert row["last_error"] == {
        "v": 1,
        "error": {
            "type": "PastPostsEffectRefused",
            "reason": "past_posts_content_unavailable",
            "message": "past_posts_content_unavailable",
            "refusal": REFUSAL,
        },
    }
    assert row["has_evidence"] is False
    assert details == [{"reason": "past_posts_content_unavailable", "refusal": REFUSAL}]


async def test_park_without_refusal_evidence_records_why_it_was_not_admitted(
    past_posts_engine, origin
):
    """A preparation that raises a pending carrying no evidence parks the story
    on a `not_admitted` refusal, its reason and the item's state, in the
    story's `last_error -> 'error'` and the audit detail alike."""
    row, details = await parked_after(
        past_posts_engine,
        origin,
        source_policy.MediaAdmissionPending("asset_unavailable"),
    )
    not_admitted = refusal_evidence.evidence(
        "not_admitted", reason="asset_unavailable", item_state="available"
    )
    assert row["state"] == "review_required"
    assert row["last_error"] == {
        "v": 1,
        "error": {
            "type": "PastPostsEffectRefused",
            "reason": "past_posts_content_unavailable",
            "message": "past_posts_content_unavailable",
            "refusal": not_admitted,
        },
    }
    assert row["has_evidence"] is False
    assert details == [
        {"reason": "past_posts_content_unavailable", "refusal": not_admitted}
    ]


async def test_a_latched_slide_parks_the_publish_job_at_once_with_its_refusal(
    past_posts_engine, origin
):
    """A slide a refused fetch parked is refused by `authorize` with the refusal
    that parked it, and the publish job that meets it parks its story at once,
    saying what refused the file."""
    from src.services.target import publish_pipeline
    from src.services.target.meta_adapter import StubMetaAdapter

    m = module()
    _, _, intent = await preparation.selected(past_posts_engine, origin)
    prepared = preparation.refusing(
        preparation.refused("cdn_refused", **preparation.CDN_404)
    )
    with pytest.raises(source_policy.MediaAdmissionPending) as latching:
        await prepared.selected_prepare(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    refusal = {
        "v": 1,
        "kind": "cdn_refused",
        **preparation.CDN_404,
        "counters": preparation.TURN,
    }
    capture = await preparation.capture_of(past_posts_engine, origin, intent)
    assert latching.value.reason == "asset_unavailable"
    assert (capture["state"], capture["reason"], capture["refusal"]) == (
        "validation_pending",
        "asset_unavailable",
        refusal,
    )
    job = await composition.approved_job(past_posts_engine, origin, intent)

    async with observations.uow(past_posts_engine, origin) as conn:
        with pytest.raises(m.PastPostsEffectRefused) as refused:
            await m.authorize(
                conn,
                workspace_id=str(origin["ws"]),
                intent_id=intent,
                capability=foundation.capability(),
            )
    assert refused.value.reason == "past_posts_content_unavailable"
    assert refusal_evidence.of(refused.value) == refusal

    async def forbidden(*args):
        raise AssertionError("a parked slide reached a media request")

    transit, meta = Transit(), StubMetaAdapter()
    outcome = await publish_pipeline.run_publish_pipeline(
        job,
        engine=past_posts_engine,
        meta=meta,
        transit=transit,
        media_fetch=forbidden,
        past_posts=m.PastPostsPipeline(
            capability=foundation.capability(), fetch_selected=prepared.fetch_selected
        ),
        sleep=no_sleep,
    )
    assert outcome == publish_pipeline.POISONED
    assert not transit.calls and not meta.create_calls and not meta.publish_calls
    async with observations.uow(past_posts_engine, origin) as conn:
        story = (
            (
                await conn.execute(
                    text(
                        "SELECT state,last_error->'error'->>'reason' AS reason,"
                        "last_error->'error'->'refusal' AS refusal,"
                        "attempts_by_step->'past_posts_waits' AS waits"
                        " FROM post_intents WHERE id=:id"
                    ),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        job_state = await conn.scalar(
            text("SELECT state FROM jobs WHERE id=:id"), dict(id=job["id"])
        )
    assert dict(story) == {
        "state": "review_required",
        "reason": "past_posts_content_unavailable",
        "refusal": refusal,
        "waits": 1,
    }
    assert job_state == "review_required"


async def test_truncated_missing_slide_defers_early_card_without_review(
    past_posts_engine, origin
):
    src, item, intent = await preparation.selected(past_posts_engine, origin)
    selected, calls = preparation.service(
        past_posts_engine,
        origin,
        changed_child="456",
        truncated=True,
        retry=preparation.RETRY,
    )
    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=selected.selected_prepare,
    )
    with pytest.raises(source_policy.MediaAdmissionPending) as error:
        await c.selected_prepare(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    assert error.value.reason == "past_posts_revalidation_required"
    async with observations.uow(past_posts_engine, origin) as conn:
        row = (
            (
                await conn.execute(
                    text("SELECT state FROM post_intents WHERE id=:id"), {"id": intent}
                )
            )
            .mappings()
            .one()
        )
    assert row["state"] == "scheduled"
    assert calls == ["graph.instagram.com"] * 2


async def test_early_card_source_off_is_deferred_without_review(
    past_posts_engine, origin
):
    from src.services.target import source_read_admission as admission

    src, item, intent = await preparation.selected(past_posts_engine, origin)
    selected, calls = preparation.service(past_posts_engine, origin)
    await off(past_posts_engine, origin, src)
    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=selected.selected_prepare,
    )
    with pytest.raises(admission.SourceReadRefused, match="source_off"):
        await c.selected_prepare(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT state FROM post_intents WHERE id=:id"), dict(id=intent)
            )
            == "scheduled"
        )
    assert not calls


async def test_early_card_cancel_overlay_never_parks_review(past_posts_engine, origin):
    from src.services.target import source_policy

    src, item, intent = await preparation.selected(past_posts_engine, origin)
    selected, calls = preparation.service(past_posts_engine, origin)
    await selected.selected_prepare(
        engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text("UPDATE post_intents SET cancel_requested=true WHERE id=:id"),
            dict(id=intent),
        )
    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=selected.selected_prepare,
    )
    with pytest.raises(source_policy.MediaAdmissionPending, match="asset_unavailable"):
        await c.selected_prepare(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    async with observations.uow(past_posts_engine, origin) as conn:
        assert (
            await conn.scalar(
                text("SELECT state FROM post_intents WHERE id=:id"), dict(id=intent)
            )
            == "scheduled"
        )


@pytest.mark.parametrize("race", ["reobserve", "generation", "off_on"])
async def test_early_card_failure_cannot_cross_captured_version(
    past_posts_engine, origin, race
):
    from src.services.target import source_policy
    from src.services.target.source_read_admission import SourceReadRefused

    # A carousel, so the slide the reads lack is proved gone: a content failure.
    src, item, intent = await preparation.selected(
        past_posts_engine, origin, carousel=True
    )
    selected, calls = preparation.service(
        past_posts_engine, origin, changed_child="456"
    )

    async def fail_then_change(**kwargs):
        try:
            await selected.selected_prepare(**kwargs)
        except source_policy.MediaAdmissionPending:
            if race == "reobserve":
                await observations.observe(
                    past_posts_engine,
                    origin,
                    src,
                    observations.bundle(attribution="not_detected"),
                )
            elif race == "generation":
                await foundation.ensure(
                    past_posts_engine, origin, foundation.authorization()
                )
            else:
                await off(past_posts_engine, origin, src)
                async with observations.uow(past_posts_engine, origin) as conn:
                    await conn.execute(
                        text(
                            "UPDATE category_post_case_mix SET ratio=1 WHERE source_id=:id AND effective_to IS NULL"
                        ),
                        dict(id=src["source_id"]),
                    )
                    await conn.execute(
                        text(
                            "UPDATE media_sources SET source_use_epoch=source_use_epoch+2 WHERE id=:id"
                        ),
                        dict(id=src["source_id"]),
                    )
            raise

    c = module().PastPostsPipeline(
        capability=foundation.capability(),
        fetch_selected=selected.fetch_selected,
        prepare_selected=fail_then_change,
    )
    with pytest.raises((SourceReadRefused, source_policy.MediaAdmissionPending)):
        await c.selected_prepare(
            engine=past_posts_engine, workspace_id=str(origin["ws"]), intent_id=intent
        )
    async with observations.uow(past_posts_engine, origin) as conn:
        row = (
            (
                await conn.execute(
                    text("SELECT state,last_error FROM post_intents WHERE id=:id"),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        assert row["state"] == "scheduled" and row["last_error"] is None
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM audit_events WHERE entity_id=:id AND detail->>'reason' IN ('past_posts_content_changed','past_posts_content_unavailable')"
                ),
                dict(id=intent),
            )
            == 0
        )
    p = await preparation.proof(past_posts_engine, origin, intent)
    assert (
        p["selected_asset_identity"] == "123"
        and str(p["selection_generation_id"]) == src["generation_id"]
        and p["selection_observation_revision"] == 1
    )
    assert calls == ["graph.instagram.com"] * 4


@pytest.mark.parametrize("during_preparation", [False, True])
async def test_approved_past_posts_cancel_refunds_before_content_review(
    past_posts_engine, origin, during_preparation
):
    from src.services.target import publish_pipeline
    from src.services.target.meta_adapter import StubMetaAdapter

    src, item, intent, job, c, calls = await ready(past_posts_engine, origin)
    async with observations.uow(past_posts_engine, origin) as conn:
        await conn.execute(
            text(
                "UPDATE post_intents SET state='approved',cancel_requested=:flag WHERE id=:id"
            ),
            dict(id=intent, flag=not during_preparation),
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count FROM daily_post_counts WHERE workspace_id=:ws AND ig_account_id=:account AND local_date=current_date"
                ),
                dict(ws=str(origin["ws"]), account=str(origin["iga"])),
            )
            == 1
        )
    async with observations.uow(past_posts_engine, origin) as conn:
        cap_date = await conn.scalar(
            text("SELECT cap_consumed_on FROM post_intents WHERE id=:id"),
            dict(id=intent),
        )
    entered = []
    actual_prepare = c.prepare_capture

    async def prepare_then_cancel(**kwargs):
        entered.append(True)
        assert during_preparation, (
            "pre-existing cancellation must skip selected preparation"
        )
        async with observations.uow(past_posts_engine, origin) as conn:
            await conn.execute(
                text("UPDATE post_intents SET cancel_requested=true WHERE id=:id"),
                dict(id=intent),
            )
        await actual_prepare(**kwargs)

    c.prepare_capture = prepare_then_cancel

    async def forbidden_fetch(subject):
        pytest.fail("cancelled past-posts intent cannot fetch media")

    transit = Transit()
    meta = StubMetaAdapter()
    assert (
        await publish_pipeline.run_publish_pipeline(
            job,
            engine=past_posts_engine,
            meta=meta,
            transit=transit,
            media_fetch=forbidden_fetch,
            past_posts=c,
        )
        == publish_pipeline.CANCELLED
    )
    async with observations.uow(past_posts_engine, origin) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT state,cap_consumed_on,last_error FROM post_intents WHERE id=:id"
                    ),
                    dict(id=intent),
                )
            )
            .mappings()
            .one()
        )
        assert (
            row["state"] == "cancelled"
            and row["cap_consumed_on"] == cap_date
            and row["last_error"] is None
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count FROM daily_post_counts WHERE workspace_id=:ws AND ig_account_id=:account AND local_date=current_date"
                ),
                dict(ws=str(origin["ws"]), account=str(origin["iga"])),
            )
            == 0
        )
        assert (
            await conn.scalar(
                text("SELECT state FROM jobs WHERE id=:id"), dict(id=job["id"])
            )
            == "cancelled"
        )
        assert (
            await conn.scalar(
                text("SELECT count(*) FROM provider_operations WHERE intent_id=:id"),
                dict(id=intent),
            )
            == 0
        )
    assert (
        bool(entered) == during_preparation
        and not transit.calls
        and not meta.create_calls
        and not meta.publish_calls
    )

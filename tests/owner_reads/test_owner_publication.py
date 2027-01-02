"""Fictional reviewed Story at the provider boundaries. No database or network."""

import hashlib
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.target import instagram_publish, owner_publication as publication
from src.services.target import publish_pipeline as pipeline
from src.services.target.meta_adapter import StubMetaAdapter

IMAGE = b"fictional reviewed image"
REVIEW = dict(
    workspace_id="workspace",
    intent_id="story",
    account_id="account",
    item_id="item",
    source_id="folder",
    provider_account_ref="original-account",
    provider_file_ref="same-file",
    media_sha256=hashlib.sha256(IMAGE).hexdigest(),
    dry_run=False,
)


@pytest.fixture
def subject(monkeypatch):
    row = dict(
        id="story",
        workspace_id="workspace",
        state="approved",
        publish_step="none",
        media_item_id="item",
        ig_account_id="account",
        source_id="folder",
        provider_file_ref="same-file",
        provider_account_ref="original-account",
        source_config={"v": 1},
        provider="gdrive",
        media_kind="image",
        ig_container_id=None,
        transit_asset_ref=None,
        dry_run_mode=False,
        cancel_requested=False,
        owner_publication=None,
        reviewed="locked selection",
    )

    async def read(session, sql, **params):
        if sql.startswith("UPDATE post_intents"):
            assert params["intent"] == row["id"] and params["ws"] == row["workspace_id"]
            row["owner_publication"] = json.loads(params["pin"])
        if sql == publication._SUBJECT and row.get("withdrawn"):
            return None
        return row.copy()

    monkeypatch.setattr(publication.readers, "row", read)
    return row


@pytest.mark.parametrize(
    "change",
    [
        {"account_id": "other"},
        {"item_id": "other"},
        {"source_id": "other"},
        {"provider_account_ref": "other"},
        {"provider_file_ref": "other"},
        {"media_sha256": "not-a-digest"},
        {"media_sha256": None},
        {"dry_run": True},
    ],
)
async def test_only_matching_review_can_bind(subject, change):
    with pytest.raises(publication.PublicationChanged):
        await publication.bind_publication(None, **(REVIEW | change))
    assert subject["owner_publication"] is None


async def test_no_raw_reference_or_rebinding(subject):
    await publication.bind_publication(None, **REVIEW)
    encoded = json.dumps(subject["owner_publication"])
    assert not any(
        REVIEW[key] in encoded
        for key in ("provider_account_ref", "provider_file_ref", "media_sha256")
    )
    with pytest.raises(publication.PublicationChanged):
        await publication.bind_publication(None, **REVIEW)


@pytest.fixture
async def story(subject, monkeypatch):
    await publication.bind_publication(None, **REVIEW)
    subject["state"] = "publishing"
    job = dict(
        id="job",
        workspace_id="workspace",
        lease_token="lease",
        attempts=1,
        max_attempts=5,
        serialization_key="ig:original-account",
        payload={"v": 1, "intent_id": "story", "dry_run": False},
    )
    meta = StubMetaAdapter()
    fetch = AsyncMock(return_value=IMAGE)
    upload = AsyncMock(return_value="upload")
    transit = SimpleNamespace(upload=upload, delivery_url=lambda ref, **kw: ref)
    ops = []

    async def execute(sql, params=None):
        if params and "pin" in params:
            subject["owner_publication"] = (
                json.loads(params["pin"]) if params["pin"] else None
            )
            if "ref" in params:
                subject.update(
                    transit_asset_ref=params["ref"], publish_step="transit_uploaded"
                )
            else:
                subject.update(
                    ig_container_id=params["cid"], publish_step="container_created"
                )
        return SimpleNamespace(fetchone=lambda: ("story",))

    @asynccontextmanager
    async def transaction():
        yield SimpleNamespace(execute=execute)

    engine = SimpleNamespace(connect=transaction, begin=transaction)

    async def load(uow, claimed):
        ctx = pipeline._Ctx(claimed, subject.copy(), ops)
        ctx.dry_run = bool(claimed["payload"].get("dry_run"))
        return ctx

    monkeypatch.setattr(pipeline, "unit_of_work", lambda *a, **kw: engine)
    monkeypatch.setattr(pipeline, "_load", load)
    monkeypatch.setattr(pipeline, "apply_gucs", AsyncMock())
    monkeypatch.setattr(pipeline, "assert_lease", AsyncMock())
    monkeypatch.setattr(pipeline, "finalize_job", AsyncMock())
    monkeypatch.setattr(pipeline, "park_for_review", AsyncMock(return_value=True))
    monkeypatch.setattr(pipeline, "_confirm", AsyncMock(return_value=pipeline.POSTED))
    monkeypatch.setattr(instagram_publish, "lock_pipeline", AsyncMock())
    monkeypatch.setattr(
        pipeline.provider_ops,
        "acquire_permit",
        AsyncMock(return_value={"id": "permit"}),
    )
    monkeypatch.setattr(pipeline.provider_ops, "resolve_permit", AsyncMock())
    monkeypatch.setattr(
        pipeline.provider_ops, "resume_unresolved", AsyncMock(return_value="parked")
    )

    async def run():
        return await pipeline.run_publish_pipeline(
            job,
            engine=engine,
            meta=meta,
            transit=transit,
            media_fetch=fetch,
        )

    def resume(step):
        pin = publication.checkpoint(
            subject["owner_publication"], "transit", "upload", "original-account"
        )
        subject.update(publish_step=step, transit_asset_ref="upload")
        if step != "transit_uploaded":
            pin = publication.checkpoint(
                pin, "container", "container", "original-account"
            )
            subject["ig_container_id"] = "container"
        subject["owner_publication"] = pin

    return SimpleNamespace(
        run=run,
        resume=resume,
        row=subject,
        fetch=fetch,
        upload=upload,
        meta=meta,
        job=job,
        ops=ops,
    )


async def test_exact_download_reaches_the_reviewed_destination_once(story):
    assert await story.run() == pipeline.POSTED
    story.upload.assert_awaited_once_with(
        IMAGE, workspace_id="workspace", media_kind="image"
    )
    assert "owner_publication" not in story.fetch.await_args.args[0]
    assert story.meta.create_calls == [
        dict(
            ref="original-account", media_url="upload", media_kind="image", caption=None
        )
    ]
    assert story.meta.publish_calls == [
        dict(ref="original-account", container_id="ctr-1")
    ]


@pytest.mark.parametrize(
    "step",
    [
        "none",
        "transit_uploaded",
        "container_created",
        "container_ready",
        "publish_called",
    ],
)
async def test_same_file_ref_with_changed_bytes_never_publishes(story, step):
    if step != "none":
        story.resume(step)
    if step == "publish_called":
        story.ops.append(
            dict(op_kind="publish", id="first", generation=1, state="failed")
        )
    story.fetch.return_value = b"same file reference, different image"
    assert await story.run() == pipeline.PARKED_CHANGED
    story.fetch.assert_awaited_once()
    story.upload.assert_not_awaited()
    assert not story.meta.create_calls and not story.meta.publish_calls
    pipeline.park_for_review.assert_awaited_once()


async def test_fresh_url_retry_rechecks_the_same_file(story):
    story.meta._create_outcomes = ["terminal"]  # Meta's refused-fetch retry
    story.fetch.side_effect = [IMAGE, b"changed between attempts"]
    assert await story.run() == pipeline.PARKED_CHANGED
    assert len(story.meta.create_calls) == 1 and not story.meta.publish_calls


@pytest.mark.parametrize("media", [b"", None, bytearray(IMAGE)])
async def test_missing_or_mutable_download_is_not_uploaded(story, media):
    story.fetch.return_value = media
    assert await story.run() == pipeline.PARKED_CHANGED
    story.upload.assert_not_awaited()


@pytest.mark.parametrize("field", ["transit_asset_ref", "ig_container_id", "reviewed"])
async def test_resume_requires_matching_checkpoint_and_policy(story, field):
    story.resume("container_ready")
    story.row[field] = "changed"
    assert await story.run() == pipeline.PARKED_CHANGED
    assert not story.meta.publish_calls
    story.fetch.assert_not_awaited()


@pytest.mark.parametrize("payload", [{}, {"dry_run": 0}, {"dry_run": True}])
async def test_reviewed_dry_run_decision_must_be_explicit_and_unchanged(story, payload):
    story.job["payload"] = {"intent_id": "story", **payload}
    assert await story.run() == pipeline.PARKED_CHANGED
    story.fetch.assert_not_awaited()


async def test_source_withdrawn_during_transfer_blocks_upload(story):
    async def withdraw(_):
        story.row["withdrawn"] = True
        return IMAGE

    story.fetch.side_effect = withdraw
    assert await story.run() == pipeline.PARKED_CHANGED
    story.upload.assert_not_awaited()


async def test_destination_changed_after_create_blocks_publish_permit(story):
    async def reassign(*args, **kwargs):
        story.row["provider_account_ref"] = "different-account"
        return "FINISHED"

    story.meta.container_status = reassign
    assert await story.run() == pipeline.PARKED_CHANGED
    assert not story.meta.publish_calls
    assert pipeline.provider_ops.acquire_permit.await_count == 1


@pytest.mark.parametrize(
    "state,expected",
    [("permitted", pipeline.PARKED_AMBIGUOUS), ("ambiguous", pipeline.POSTED)],
)
async def test_reconcile_outstanding_call_before_examining_withdrawn_source(
    story, state, expected
):
    story.resume("publish_called")
    story.row["withdrawn"] = True
    story.ops.append(dict(op_kind="publish", id="first", generation=1, state=state))
    story.meta._status_script = ["PUBLISHED"]
    assert await story.run() == expected
    story.fetch.assert_not_awaited()
    assert not story.meta.publish_calls


async def test_ordinary_approval_keeps_the_existing_pipeline(story):
    story.row["owner_publication"] = None
    story.fetch.return_value = b"ordinary content"
    assert await story.run() == pipeline.POSTED
    assert len(story.meta.publish_calls) == 1


@pytest.mark.parametrize("field", ["ig_container_id", "provider_account_ref"])
async def test_unclear_call_never_checks_a_substituted_target(story, field):
    story.resume("publish_called")
    story.ops.append(
        dict(op_kind="publish", id="first", generation=1, state="ambiguous")
    )
    story.row[field] = "substituted"
    assert await story.run() == pipeline.PARKED_CHANGED
    assert not story.meta.status_calls and not story.meta.publish_calls
    assert (
        pipeline.park_for_review.await_args.kwargs["notice"] == pipeline.UNCLEAR_NOTICE
    )

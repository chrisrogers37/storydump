"""MCP preview against the real receipt, RLS and source gates on the private socket."""

import base64
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import text

from src.services.target import (
    instagram_sources,
    past_posts_composition,
    past_posts_preview,
    source_state,
)
from src.services.target.instagram_catalog import TombstoneKeys
from src.services.target.unit_of_work import unit_of_work
from tests.owner_reads import postgres

cluster = postgres.cluster
store = postgres.store
web = postgres.web


@pytest.fixture
def receipt(cluster):
    """A published copy of the Drive item on the second fictional destination."""
    args = {"ws": cluster.ready.studio}
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        args["account"] = db.scalar(
            text(
                "SELECT id FROM ig_accounts WHERE workspace_id=:ws AND provider_account_ref='fixture-second'"
            ),
            args,
        )
        args["credential"] = db.scalar(
            text(
                "INSERT INTO oauth_credentials(workspace_id,ig_account_id,provider,encrypted_payload)"
                " VALUES (:ws,:account,'ig_login','fictional-unusable') RETURNING id"
            ),
            args,
        )
        args["intent"] = db.scalar(
            text(
                "INSERT INTO post_intents (workspace_id,ig_account_id,media_item_id,"
                " provider_account_ref,approval_mode,origin,state,schedule_slot_at,"
                " cap_consumed_on,published_via,publish_step,ig_container_id,ig_media_id)"
                " SELECT :ws,:account,id,'fixture-second','manual','cadence','posted',now(),"
                " current_date,'api','effect_confirmed','111','456'"
                " FROM media_items WHERE workspace_id=:ws AND provider_file_ref='fixture-ref'"
                " RETURNING id"
            ),
            args,
        )
        db.execute(
            text(
                "INSERT INTO audit_events (workspace_id,entity_kind,entity_id,actor_kind,from_state,to_state)"
                " VALUES (:ws,'post_intent',:intent,'system','publishing','posted')"
            ),
            args,
        )
    try:
        yield args
    finally:
        # Leave the shared fixture's whole-catalog no-mutation check in force.
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            db.execute(
                text("DELETE FROM post_intents WHERE workspace_id=:ws AND id=:intent"),
                args,
            )
            if "sid" in args:
                db.execute(
                    text(
                        "UPDATE media_sources SET current_authorization_generation_id=NULL WHERE workspace_id=:ws AND id=:sid"
                    ),
                    args,
                )
                for table in (
                    "instagram_past_posts_generations",
                    "media_source_destinations",
                    "instagram_source_policies",
                    "category_post_case_mix",
                ):
                    db.execute(
                        text(
                            f"DELETE FROM {table} WHERE workspace_id=:ws AND source_id=:sid"
                        ),
                        args,
                    )
                db.execute(
                    text(
                        "DELETE FROM media_sources WHERE workspace_id=:ws AND id=:sid"
                    ),
                    args,
                )
            db.execute(
                text(
                    "DELETE FROM oauth_credentials WHERE workspace_id=:ws AND id=:credential"
                ),
                args,
            )


@pytest.fixture
async def access(store, cluster, receipt, monkeypatch):
    """Inject only an in-memory preview provider. All admission is real."""
    capability = instagram_sources.PastPostsCapability(enabled=True)
    ws = receipt["ws"]

    def transaction():
        return unit_of_work(store.engine, ws, actor_kind="system").begin()

    async with transaction() as tx:
        source = await instagram_sources.ensure_past_posts_source(
            tx,
            workspace_id=ws,
            origin_ig_account_id=str(receipt["account"]),
            authorization=instagram_sources.PastPostsAuthorization(
                str(uuid4()), "fictional-app", "fictional-origin", datetime.now(UTC)
            ),
            capability=capability,
        )
        sid = receipt["sid"] = source["source_id"]

    async def switch(ratio):
        async with transaction() as tx:
            await source_state.lock_all_workspace_sources(tx, workspace_id=ws)
            before = await source_state.past_posts_state(
                tx, workspace_id=ws, source_id=sid
            )
            await tx.execute(
                text(
                    "UPDATE category_post_case_mix SET ratio=:ratio WHERE workspace_id=:ws AND source_id=:sid"
                ),
                {"ratio": ratio, "ws": ws, "sid": sid},
            )
            await source_state.apply_past_posts_transition(
                tx, workspace_id=ws, source_id=sid, before=before, reason="test"
            )

    await switch(1)
    calls = receipt["calls"] = []
    jpeg = BytesIO()
    Image.new("RGB", (8, 8), (45, 70, 90)).save(jpeg, format="JPEG")

    async def prepare(capture, provide):
        assert capture.source_id == sid and capture.workspace_id == ws
        assert capture.generation_id == source["generation_id"]
        assert capture.credential_id == str(receipt["credential"])
        guard = await provide(
            sid,
            workspace_id=ws,
            access=SimpleNamespace(
                captured_authorization=capture, account_ref="fixture-second"
            ),
        )

        async def fetch(mid, *, selected_asset_id, source_id, workspace_id):
            assert mid == selected_asset_id == "456"
            assert workspace_id == ws and source_id == sid
            for step in ("graph", "download"):
                ticket = await guard.before_dispatch()
                calls.append(step)
                await guard.after_return(ticket)
            if receipt.get("disable_after_download"):
                await switch(0)
            return jpeg.getvalue()

        return SimpleNamespace(fetch_preview=fetch)

    ports = past_posts_preview.PastPostsPreviewPorts(
        capability, prepare, TombstoneKeys(1, {1: b"x" * 32})
    )
    monkeypatch.setattr(
        past_posts_composition,
        "build_api",
        lambda **kwargs: past_posts_composition.ApiPastPosts(
            capability, past_posts_preview.PastPostsPreview(ports), client=None
        ),
    )
    return store, cluster.ready


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_confirmed_copy_requires_current_source_through_delivery(
    web, receipt, tmp_path, monkeypatch, alias
):
    _, consent, _ = postgres.installed_clients(web, tmp_path, monkeypatch, alias)
    pair = await postgres.approve_mcp(
        web, consent, {"stories:history", "stories:media"}
    )

    async def call(operation, **arguments):
        response = await postgres.api_read(web, web.mcp, pair, operation, **arguments)
        assert response.status_code == 200
        return response.json()["result"]

    history = await call("story_history")
    (story,) = history["structuredContent"]["data"]["stories"]
    assert story["evidence"] == "Instagram confirmation recorded"
    url = story["review_url"]
    assert receipt["calls"] == []
    result = await call("story_preview", review_url=url)
    assert result["structuredContent"]["data"] == {
        "review_url": url,
        "status": "attached",
        "caption": "not_sent",
    }
    _, image = result["content"]
    assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
    assert past_posts_preview.preview_jpeg(
        base64.b64decode(image["data"], validate=True)
    )
    assert receipt["calls"] == ["graph", "download"]

    receipt["disable_after_download"] = True
    for _ in range(2):
        answer = await call("story_preview", review_url=url)
        assert answer["structuredContent"]["data"] == {
            "review_url": url,
            "status": "unavailable",
            "caption": "not_sent",
        }
        assert len(answer["content"]) == 1
        assert receipt["calls"] == ["graph", "download"] * 2

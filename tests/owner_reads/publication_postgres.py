"""Approved fictional Drive photos, one isolated grant per client. No real I/O."""

import base64
import hashlib
import io
import json

import pytest
from PIL import Image
from sqlalchemy import text

from src.services.target import owner_publish_review as photos, owner_reads
from tests.owner_reads import postgres

cluster = postgres.cluster
store = postgres.store
web = postgres.web


@pytest.fixture
def access(cluster, store):
    p = postgres.seed(cluster.admin, owner=True)
    args = {"ws": p.studio}
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        args["account"] = db.scalar(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref,handle) VALUES (:ws,'fixture-account','example') RETURNING id"
            ),
            args,
        )
        args["source"] = db.scalar(
            text(
                """INSERT INTO media_sources(workspace_id,provider,config) VALUES (:ws,'gdrive','{"v": 1, "folder_ref":"FOLDER123"}') RETURNING id"""
            ),
            args,
        )
        db.execute(
            text(
                "INSERT INTO oauth_credentials(workspace_id,provider,ig_account_id,encrypted_payload,expires_at) VALUES"
                " (:ws,'ig_login',:account,'fictional-unusable',now()+interval '1 day'),"
                " (:ws,'gdrive',NULL,'fictional-unusable',now()+interval '1 day')"
            ),
            args,
        )
        args["photo"] = db.scalar(
            text(
                "INSERT INTO media_items(workspace_id,source_id,provider_file_ref,content_hash,media_kind,file_name,mime_type)"
                " VALUES (:ws,:source,'fixture-file','fixture-index','image','fixture.jpg','image/jpeg') RETURNING id"
            ),
            args,
        )
        db.execute(
            text("UPDATE workspaces SET api_publishing_enabled=true WHERE id=:ws"), args
        )
    try:
        yield store, p
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind = 'migration'"))
            db.execute(
                text(
                    "DELETE FROM command_dedup d USING owner_read_connections c WHERE c.workspace_id=:ws AND d.principal='owner:'||c.audience||':'||c.id::text"
                ),
                args,
            )
            for table in (
                "channel_outbox",
                "jobs",
                "post_locks",
                "post_intents",
                "oauth_credentials",
                "media_items",
                "media_sources",
                "ig_accounts",
            ):
                db.execute(text(f"DELETE FROM {table} WHERE workspace_id=:ws"), args)
            db.execute(
                text("UPDATE workspaces SET api_publishing_enabled=false WHERE id=:ws"),
                args,
            )


def photo(color):
    output = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(output, format="JPEG")
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
@pytest.mark.parametrize(
    "client,chat,awaiting",
    [
        ("cli", True, False),
        ("mcp", True, True),
        ("cli", False, True),
        ("mcp", False, False),
    ],
)
async def test_publication_review_and_receipt(
    web, cluster, alias, tmp_path, monkeypatch, client, chat, awaiting
):
    ws = web.p.studio
    if awaiting:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind = 'migration'"))
            db.execute(
                text(
                    "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,provider_account_ref,approval_mode,origin,state,schedule_slot_at)"
                    " SELECT :ws,a.id,m.id,a.provider_account_ref,'manual','planned','awaiting_approval',now()-interval '1 minute' FROM ig_accounts a JOIN media_items m ON m.workspace_id=a.workspace_id WHERE a.workspace_id=:ws"
                ),
                {"ws": ws},
            )
    current = original = photo((90, 130, 72))

    async def fetch(engine, subject, admission):
        ticket = await admission.before_dispatch()
        await admission.after_return(ticket)
        assert engine is web.store.engine and subject.workspace_id == ws
        assert subject.item["provider_file_ref"] == "fixture-file"
        return current

    monkeypatch.setattr(photos, "_fetch", fetch)
    invoke, consent, receipts = postgres.installed_clients(
        web, tmp_path, monkeypatch, alias
    )
    scopes = owner_reads.MANAGEMENT_BASE | {"stories:publish", "changes:confirm"}
    scopes |= {"sources:change", "settings:change"}
    flags = [
        "--confirm-in",
        "chat",
        "--allow",
        "publish",
        "--allow",
        "sources",
        "--allow",
        "settings",
    ]
    if chat:
        flags += ["--allow", "review-media"]
        scopes |= {"stories:review-media"}
    await invoke("connect", "--alias", alias, "--access", "manage", *flags)
    pair = await postgres.approve_mcp(web, consent, scopes)
    output = tmp_path / "decision.jpg"

    async def call(name, **options):
        if client == "cli":
            args = [
                part
                for key, value in options.items()
                for part in ("--" + key.replace("_", "-"), value)
            ]
            if name == "review_image":
                args.extend(["--output", str(output)])
            reply = await invoke(name, "--workspace", alias, *args)
        else:
            response = await postgres.api_read(web, web.mcp, pair, name, **options)
            result = response.json()["result"]
            reply = result["structuredContent"]
            assert not result["isError"], reply["error"]
            assert reply == json.loads(result["content"][0]["text"])
            if name == "review_image" and reply["data"]["status"] == "attached":
                assert base64.b64decode(result["content"][1]["data"]).startswith(
                    b"\xff\xd8"
                )
        return reply["data"]

    async def choose(kind):
        options = await call("change_targets", kind=kind)
        (only,) = options["items"]
        return only["target"]

    params = (
        {"target": await choose("approvals")}
        if awaiting
        else {"account": await choose("accounts"), "item": await choose("items")}
    )
    # The same raw approval rule is part of the photo the worker may publish.
    source_review = await call(
        "preview_source",
        target=await choose("sources"),
        action="approval",
        value="manual",
    )
    disable = {"setting": "api_publishing_enabled", "value": "false"}
    settings_review = await call("preview_settings", **disable)
    assert "Reviewed photos affected" not in settings_review["effects"]
    review = await call("preview_publish", **params)
    assert review["confirmation"] == ("chat" if chat else "browser")
    assert (
        review["state"] == "pending"
        and review["publishing"]
        and "@example" in review["target"]
    )
    assert "dry run" in review["after"].lower()
    ref = {"change_ref": review["change_ref"]}
    binding = ref | {
        "workspace_id": ws,
        "connection_ref": receipts[client]["connection_ref"],
    }
    image_path = postgres.MANAGE + "/changes/image"
    decision_path = postgres.MANAGE + "/changes/decision"
    assert (
        await web.http.post(image_path, headers=web.peer, json=binding)
    ).status_code != 200
    assert (
        await web.http.post(
            image_path,
            headers=web.actor,
            json=binding | {"workspace_id": web.p.gallery},
        )
    ).status_code != 200
    assert (
        await web.http.post(
            decision_path,
            headers=web.actor,
            json=binding | {"decision": "apply", "review_code": "0" * 64},
        )
    ).status_code != 200
    assert (await call("change_status", **ref)) == review
    with cluster.admin.connect() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM jobs WHERE workspace_id=:ws"), {"ws": ws}
            )
            == 0
        )
    current = photo((180, 12, 20))
    if chat:
        unavailable = await call("review_image", **ref)
        assert unavailable == ref | {"status": "unavailable", "review_code": None}
        assert not output.exists()
    else:
        assert (
            await postgres.api_read(web, web.mcp, pair, "review_image", **ref)
        ).status_code == 403
        assert (
            await web.http.post(image_path, headers=web.actor, json=binding)
        ).status_code != 200
    current = original
    if chat:
        picture = await call("review_image", **ref)
        assert picture["status"] == "attached"
        if client == "cli":
            assert output.read_bytes().startswith(b"\xff\xd8")
    else:
        browser = await web.http.post(image_path, headers=web.actor, json=binding)
        assert browser.status_code == 200
        picture = browser.json()
        assert (
            picture["change_ref"] == ref["change_ref"]
            and picture["image"]["mimeType"] == "image/jpeg"
        )
    digest = picture["review_code"]
    assert digest != hashlib.sha256(original).hexdigest()
    # A second request for identical bytes still requires its own approval.
    second = await call("preview_publish", **params)
    crossed = binding | {
        "change_ref": second["change_ref"],
        "decision": "apply",
        "review_code": digest,
    }
    assert (
        await web.http.post(decision_path, headers=web.actor, json=crossed)
    ).status_code != 200
    assert (await call("change_status", change_ref=second["change_ref"]))[
        "state"
    ] == "pending"
    for _ in range(2):
        if chat:
            receipt = await call("apply_change", review_code=digest, **ref)
        else:
            response = await web.http.post(
                decision_path,
                headers=web.actor,
                json=binding | {"decision": "apply", "review_code": digest},
            )
            assert response.status_code == 200
            receipt = response.json()
        assert receipt["state"] == "queued", receipt
        assert await call("change_status", **ref) == receipt
    assert (await call("apply_change", change_ref=source_review["change_ref"]))[
        "state"
    ] == "stale"
    assert (await call("apply_change", change_ref=settings_review["change_ref"]))[
        "state"
    ] == "stale"
    revised = await call("preview_settings", **disable)
    assert "Reviewed photos affected (1)" in revised["effects"]
    history = await call("story_history")
    assert history["stories"][0]["review_url"] == receipt["review_url"]
    assert history["stories"][0]["evidence"] == "Pending"
    assert (
        await web.http.post(image_path, headers=web.actor, json=binding)
    ).status_code != 200
    with cluster.admin.connect() as db:
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM jobs WHERE kind='publish_pipeline' AND workspace_id=:ws"
                ),
                {"ws": ws},
            )
            == 1
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_full_discovery_and_withdrawal_between_drive_requests(
    web, tmp_path, alias, monkeypatch
):
    import httpx
    from src.services.target import egress
    from tests.fixtures.egress import policy_without

    invoke, consent, receipts = postgres.installed_clients(
        web, tmp_path, monkeypatch, alias
    )
    flags = [
        word
        for allow in (
            "settings",
            "reschedule",
            "plan",
            "moderate",
            "mix",
            "rename",
            "team",
            "destinations",
            "insights",
            "controls",
            "library",
            "sources",
            "publishing",
            "media",
            "publish",
            "review-media",
        )
        for word in ("--allow", allow)
    ]
    linked = await invoke(
        "connect",
        "--alias",
        alias,
        "--access",
        "manage",
        "--confirm-in",
        "chat",
        *flags,
    )
    scopes = (
        owner_reads.MANAGEMENT_BASE
        | owner_reads.changes.PERMISSIONS
        | {"stories:media", "workspace:insights", "workspace:controls"}
    )
    pair = await postgres.approve_mcp(web, consent, scopes)
    listed = (await invoke("list", "--workspace", alias))["data"]["tools"]
    wire = await postgres.api_read(web, web.mcp, pair, "tools/list")
    assert wire.status_code == 200 and len(wire.content) <= 131072
    tools = wire.json()["result"]["tools"]
    for catalog, ref in (
        (listed, linked["data"]["workspace_ref"]),
        (tools, pair["workspace_ref"]),
    ):
        for tool in catalog:
            assert tool["inputSchema"]["properties"]["workspace"].pop("const") == ref
    assert listed == tools and len(tools) == 31
    assert {t["name"] for t in tools if t["annotations"].get("openWorldHint")} == {
        "apply_change",
        "preview_publish",
        "story_preview",
        "review_image",
    }

    async def select(kind):
        page = await postgres.api_read(web, web.mcp, pair, "change_targets", kind=kind)
        return page.json()["result"]["structuredContent"]["data"]["items"][0]["target"]

    params = {"item": await select("items"), "account": await select("accounts")}
    calls = []

    async def metadata(request):
        assert "alt=media" not in str(request.url)
        calls.append("metadata")
        withdrawn = await web.http.post(
            postgres.MANAGE + "/revoke",
            headers=web.actor,
            json={
                "workspace_id": web.p.studio,
                "connection_ref": receipts["mcp"]["connection_ref"],
            },
        )
        assert withdrawn.status_code == 200
        return httpx.Response(
            200, json={"size": "200", "mimeType": "image/jpeg", "name": "fictional.jpg"}
        )

    async def token(*args, **kwargs):
        return "fictional"

    original = photos.google_drive_adapter.GoogleDriveAdapter
    async with httpx.AsyncClient(transport=httpx.MockTransport(metadata)) as client:
        monkeypatch.setattr(
            photos.drive_credentials, "provider_from_engine", lambda engine: token
        )
        monkeypatch.setattr(
            photos.google_drive_adapter,
            "GoogleDriveAdapter",
            lambda **kwargs: original(
                client=client,
                policy=policy_without(
                    egress.EgressPolicy(), enforce_private_address_block=False
                ),
                **kwargs,
            ),
        )
        result = await postgres.api_read(
            web, web.mcp, pair, "preview_publish", **params
        )
    assert calls == ["metadata"]
    assert result.status_code == 401 and b"change_ref" not in result.content
    assert len((await invoke("list", "--workspace", alias))["data"]["tools"]) == 31

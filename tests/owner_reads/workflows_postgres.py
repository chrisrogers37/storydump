"""Exercise actual consent, CLI parsing, MCP tools, and receipts without a worker."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from src.services.target import owner_reads, workspaces
from tests.owner_reads import postgres, publication_postgres

cluster = postgres.cluster
store = postgres.store
web = postgres.web
access = publication_postgres.access


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
@pytest.mark.parametrize("client", ["cli", "mcp"])
async def test_scheduling_and_queue_workflow(
    web, cluster, tmp_path, monkeypatch, client, alias
):
    invoke, consent, _ = postgres.installed_clients(web, tmp_path, monkeypatch, alias)
    scopes = owner_reads.MANAGEMENT_BASE | {
        "stories:plan",
        "stories:moderate",
        "mix:change",
        "library:change",
        "sources:change",
        "workspace:rename",
        "destinations:create",
        "stories:publish",
        "changes:confirm",
    }
    await invoke(
        "connect",
        "--alias",
        alias,
        "--access",
        "manage",
        "--allow",
        "plan",
        "--allow",
        "moderate",
        "--allow",
        "mix",
        "--allow",
        "library",
        "--allow",
        "sources",
        "--allow",
        "rename",
        "--allow",
        "destinations",
        "--allow",
        "publish",
        "--confirm-in",
        "chat",
    )
    pair = await postgres.approve_mcp(web, consent, scopes)

    async def call(name, /, **options):
        if client == "cli":
            args = [
                arg
                for k, v in options.items()
                for arg in ("--" + k.replace("_", "-"), v)
            ]
            reply = await invoke(name, "--workspace", alias, *args)
        else:
            wire = (
                await postgres.api_read(web, web.mcp, pair, name, **options)
            ).json()["result"]
            reply = wire["structuredContent"]
            assert not wire["isError"] and reply == json.loads(
                wire["content"][0]["text"]
            ), reply.get("error")
        return reply["data"]

    async def choose(kind):
        (item,) = (await call("change_targets", kind=kind))["items"]
        return item["target"]

    async def confirm(name, /, state="verified", **params):
        pending = await call(name, **params)
        assert pending["state"] == "pending" and pending["confirmation"] == "chat"
        ref = {"change_ref": pending["change_ref"]}
        assert await call("change_status", **ref) == pending
        outcome = pending | {"state": state}
        for _ in range(2):
            assert await call("apply_change", **ref) == outcome
        assert await call("change_status", **ref) == outcome
        return outcome

    # A batch of photos can share an import time. Match the card without
    # disclosing the original filename, provider reference or item id.
    async with web.store.engine.begin() as db:
        await db.execute(
            text("SELECT set_config('app.tenant_id',:ws,true)"), {"ws": web.p.studio}
        )
        page = await workspaces.library_page(db, workspace_id=web.p.studio)
        (card,) = page["items"]
    codes = set()
    for kind in ("library", "catalog", "items"):
        (choice,) = (await call("change_targets", kind=kind))["items"]
        assert card["library_code"] in choice["label"]
        match = await call("change_targets", kind=kind, item_code=card["library_code"])
        assert match["items"] == [choice]
        missing = await call("change_targets", kind=kind, item_code="000000000000")
        assert missing["items"] == []
        codes.add(choice["target"])
    assert len(codes) == 3
    (folder,) = (await call("change_targets", kind="sources"))["items"]
    (weight,) = (await call("change_targets", kind="mix"))["items"]
    assert weight["label"] == folder["label"]
    assert weight["target"] != folder["target"]
    await confirm("preview_workspace", name="Northern studio")
    await confirm(
        "preview_source",
        target=await choose("sources"),
        action="approval",
        value="manual",
    )
    await confirm(
        "preview_source",
        state="requested",
        target=await choose("sources"),
        action="sync",
    )
    await confirm(
        "preview_item",
        target=await choose("catalog"),
        action="set_link",
        value="https://example.org/show",
    )

    async def check_item():
        result = await call(
            "change_targets",
            kind="library",
            account=await choose("accounts"),
            item_code=card["library_code"],
        )
        return result["items"][0]["summary"]

    assert "Eligible for this account" in await check_item()
    at = datetime.now(UTC) + timedelta(days=3)
    await confirm(
        "preview_plan",
        account=await choose("accounts"),
        item=await choose("library"),
        local_at=at.strftime("%Y-%m-%d 12:00"),
        repeat="day",
        every="2",
    )
    await confirm(
        "preview_plan", target=await choose("plans"), repeat="week", every="1"
    )
    assert "Already waiting" in await check_item()
    for kind in ("plans", "queue"):
        item = await call("change_targets", kind=kind, item_code=card["library_code"])
        assert item["items"][0]["target"] == await choose(kind)
    result = await confirm(
        "preview_story",
        state="requested",
        target=await choose("queue"),
        action="cancel_series",
    )
    assert "still pending" in result["after"]
    parked = await confirm("preview_destination", handle="NewStudio", schedule="park")
    assert parked["target"] == "@NewStudio" and not parked["publishing"]
    assert len((await call("change_targets", kind="accounts"))["items"]) == 2
    with cluster.admin.connect() as db:
        ws = {"ws": web.p.studio}
        assert db.execute(
            text(
                "SELECT state, repeat_unit, cancel_requested FROM post_intents WHERE workspace_id=:ws"
            ),
            ws,
        ).one() == ("scheduled", None, True)
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM jobs WHERE workspace_id=:ws AND kind='publish_pipeline'"
                ),
                ws,
            )
            == 0
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_inspecting_mix_only_cannot_confirm_or_change_it(
    web, tmp_path, monkeypatch, alias
):
    invoke, consent, _ = postgres.installed_clients(web, tmp_path, monkeypatch, alias)
    await invoke(
        "connect",
        "--alias",
        alias,
        "--access",
        "manage",
        "--allow",
        "mix",
        "--confirm-in",
        "chat",
    )
    scopes = owner_reads.MANAGEMENT_BASE | {"mix:change", "changes:confirm"}
    pair = await postgres.approve_mcp(web, consent, scopes)
    listed = (await invoke("list", "--workspace", alias))["data"]["tools"]
    wire = await postgres.api_read(web, web.mcp, pair, "tools/list")
    tools = wire.json()["result"]["tools"]
    page = await postgres.api_read(
        web, web.mcp, pair, "change_targets", kind="mix", item_code=None
    )
    assert len(page.json()["result"]["structuredContent"]["data"]["items"]) == 1
    names = {t["name"] for t in tools}
    assert names == {t["name"] for t in listed}
    assert "change_targets" in names
    assert not names & {"preview_mix", "apply_change"}
    response = await postgres.api_read(
        web, web.mcp, pair, "preview_mix", target="opaque", percentage="50"
    )
    assert response.status_code == 403
    assert (
        response.headers["www-authenticate"]
        == 'Bearer error="insufficient_scope", scope="mix:change publishing:control", '
        'resource_metadata="https://api.storydump.app/.well-known/oauth-protected-resource/mcp"'
    )

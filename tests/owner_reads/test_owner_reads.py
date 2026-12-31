"""No services or listeners. Exercise both HTTP paths, including the actual CLI parser."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src.api.routes import owner_reads as http
from src.services.target import owner_reads as reads, vocabulary
from storydump_cli.main import cli as installed
from tests.owner_reads.demo import cli, proof
from tests.owner_reads.fixture import Fixture, ORIGIN, PRIVATE, PROFILES


@pytest.fixture
def f():
    return Fixture()


def call(f, name="planned_stories", **args):
    return f.rpc(
        "tools/call",
        {"name": name, "arguments": {"workspace": PROFILES["studio"], **args}},
    )


def document(response):
    body = response.json()
    if "error" in body:
        return body["error"]["data"]
    result = body["result"]
    doc = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == doc
    assert result["isError"] == (doc["error"] is not None)
    vocabulary.check_envelope(doc)
    return doc


def run(f, capsys, *args, code=0):
    assert cli(f, ["owner", *args, "--json"]) == code
    output = capsys.readouterr()
    assert not output.err
    doc = json.loads(output.out)
    vocabulary.check_envelope(doc)
    return doc


def test_proof_uses_real_gate_and_readers(f):
    result = proof(f)
    assert result["studio"]["workspace_status"]["data"] == {
        "paused": False,
        "dry_run": True,
    }
    assert result["gallery"]["workspace_status"]["data"]["paused"]
    assert result["gallery"]["planned_stories"]["data"] == {
        "stories": [],
        "next_offset": None,
        "truncated": False,
    }
    assert result["studio"]["planned_stories"]["data"]["stories"] == [
        {"state": "scheduled", "at": "2026-12-27T12:00:00Z"},
        {"state": "awaiting_approval", "at": "2026-12-27T13:00:00Z"},
    ]
    for ws in f.workspaces:
        events = [event for event, tenant in f.trace if tenant == ws]
        assert events.count("planned") == 6
        for i, event in enumerate(events):
            if event == "planned":
                assert events[i - 2 : i] == ["membership", "workspace"]
                assert events[i + 1 : i + 3] == ["membership", "workspace"]
    assert len(f.verified) == 4


def test_discovery_scopes_and_closed_schemas(f, capsys, monkeypatch):
    available = f.rpc("tools/list").json()["result"]
    assert run(f, capsys, "list", "--workspace", "studio")["data"] == available
    assert not f.verified
    assert set(reads.BY_NAME) == {"workspace_status", "planned_stories"}
    assert set(f.operations) == {
        "workspace_status",
        "planned_stories",
        "planning_calendar",
        "planned_reviews",
    }
    assert set(f.operations).isdisjoint(vocabulary.COMMANDS)
    assert "owner" in installed.commands
    monkeypatch.setattr("storydump_cli.main.installed_owner_profile", lambda: None)
    assert (
        installed.main(
            args=["owner", "list", "--workspace", "studio", "--json"],
            standalone_mode=False,
        )
        == vocabulary.EXIT_NOT_AUTHORIZED
    )
    assert json.loads(capsys.readouterr().out)["error"]["reason"] == "not_authorized"
    for tool in available["tools"]:
        assert tool["annotations"]["readOnlyHint"]
        assert not tool["inputSchema"]["additionalProperties"]
        assert (
            tool["inputSchema"]["properties"]["workspace"]["const"]
            == PROFILES["studio"]
        )
        assert not tool["outputSchema"]["additionalProperties"]
    grant = f.connections["mcp-0"]
    grant.grant = replace(grant.grant, scopes=frozenset({"workspace:status"}))
    f.rotate("mcp-0")
    assert [t["name"] for t in f.rpc("tools/list").json()["result"]["tools"]] == [
        "workspace_status"
    ]
    denied = call(f)
    assert document(denied)["error"]["reason"] == "not_authorized"
    assert denied.status_code == 403
    assert denied.headers["www-authenticate"] == (
        'Bearer error="insufficient_scope", scope="stories:planned", '
        f'resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource/mcp"'
    )
    assert f.history[-1][-2:] == ("planned_stories", "not_authorized")
    assert not f.verified


@pytest.mark.parametrize(("path", "audience"), [("/mcp", "mcp"), ("/owner", "cli")])
def test_challenge_requires_current_grant_before_requesting_more_scope(
    f, monkeypatch, path, audience
):
    initial = f.client.post(path, json={})
    assert initial.status_code == 401
    challenge = (
        f'Bearer resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource{path}", '
        'scope="workspace:status"'
    )
    assert initial.headers["www-authenticate"] == challenge
    ref = f"{audience}-0"
    conn = f.connections[ref]
    conn.grant = replace(conn.grant, scopes=frozenset({"workspace:status"}))
    f.rotate(ref)
    payload = {
        "name": "planned_stories",
        "arguments": {"workspace": PROFILES["studio"]},
    }

    def attempt():
        if audience == "cli":
            return f.post(PROFILES["studio"], payload)
        return f.rpc("tools/call", payload)

    denied = attempt()
    assert denied.status_code == 403
    assert (
        'error="insufficient_scope", scope="stories:planned"'
        in denied.headers["www-authenticate"]
    )
    finish = f.finish

    async def withdrawn(*args):
        f.stop("actor")
        return await finish(*args)

    monkeypatch.setattr(f, "finish", withdrawn)
    stale = attempt()
    assert stale.status_code == 401 and stale.headers["www-authenticate"] == challenge
    assert not f.verified and len(f.history) == 1


@pytest.mark.parametrize("role", ["member", "admin", "owner"])
def test_each_member_can_read(f, role):
    f.members["tenant-0", "actor"] = role
    assert document(call(f))["error"] is None


def test_wrong_role_at_existing_gate(f, monkeypatch):
    # Prove the operation floor is honored even when the reader itself has none.
    op = reads.BY_NAME["planned_stories"]
    monkeypatch.setitem(f.operations, op.name, replace(op, floor="admin"))
    assert document(call(f))["error"]["reason"] == "not_found"
    assert f.trace == [("membership", "tenant-0")]


def test_absent_denied_suspended_and_cross_workspace_are_indistinguishable(f, capsys):
    want = document(call(f, workspace=PROFILES["gallery"]))
    assert want["error"]["reason"] == "not_found"
    assert not f.trace
    assert document(call(f, workspace="ws_missing")) == want
    assert run(f, capsys, "planned_stories", "--workspace", "missing", code=1) == want
    f.workspaces["tenant-0"]["state"] = "suspended"
    assert document(call(f)) == want
    del f.workspaces["tenant-0"]
    assert document(call(f)) == want
    del f.members["tenant-0", "actor"]
    assert document(call(f)) == want
    assert (
        f.post(
            PROFILES["studio"],
            {"name": "planned_stories", "arguments": {"workspace": PROFILES["studio"]}},
        ).status_code
        == 404
    )
    assert "planned" not in [event for event, _ in f.trace]


def test_pagination_parity_horizon_and_help(f, capsys):
    assert cli(f, ["owner", "planned_stories", "--help"]) == 0
    help_text = capsys.readouterr().out
    assert all(
        flag in help_text for flag in ("--workspace", "--limit", "--offset", "--json")
    )
    page = run(
        f, capsys, "planned_stories", "--workspace", PROFILES["studio"], "--limit", "1"
    )
    assert document(call(f, limit=1)) == page
    assert page["data"]["next_offset"] == 1
    assert (
        document(call(f, offset=1))["data"]["stories"][0]["state"]
        == "awaiting_approval"
    )
    assert document(call(f, offset=2))["data"]["stories"] == []
    f.stories["tenant-0"] *= 110
    last = document(call(f, offset=reads.HORIZON - 1))["data"]
    assert (
        len(last["stories"]) == 1 and last["truncated"] and last["next_offset"] is None
    )
    assert run(
        f, capsys, "planned_stories", "--workspace", "studio", "--limit", "11", code=64
    ) == document(call(f, limit=11))


def planning_page(f, capsys, name, *, code=0, **window):
    args = [item for key, value in window.items() for item in ("--" + key, str(value))]
    answer = run(f, capsys, name, "--workspace", "studio", *args, code=code)
    assert answer == document(call(f, name, **window))
    return answer


def test_planning_pages_group_utc_days_before_paging_and_keep_tied_slots(f, capsys):
    early, waiting = f.stories["tenant-0"]
    # A local date can differ from its UTC day. Tied instants are separate reviews.
    late = dict(
        waiting,
        schedule_slot_at=datetime(
            2026, 12, 27, 19, tzinfo=timezone(timedelta(hours=-5))
        ),
    )
    f.stories["tenant-0"] = [early, waiting, late, late]

    def page(name, offset):
        return planning_page(f, capsys, name, limit=1, offset=offset)["data"]

    assert page("planning_calendar", 0) == {
        "days": [
            {
                "date": "2026-12-27",
                "scheduled": 1,
                "awaiting_approval": 1,
                "complete": True,
            }
        ],
        "next_offset": 1,
        "truncated": False,
    }
    assert page("planning_calendar", 1) == {
        "days": [
            {
                "date": "2026-12-28",
                "scheduled": 0,
                "awaiting_approval": 2,
                "complete": True,
            }
        ],
        "next_offset": None,
        "truncated": False,
    }
    for offset, slot in enumerate(
        ["2026-12-27T13:00:00Z", "2026-12-28T00:00:00Z", "2026-12-28T00:00:00Z"]
    ):
        data = page("planned_reviews", offset)
        assert data["slots"] == [slot] and data["total"] == 3
        assert data["next_offset"] == (offset + 1 if offset < 2 else None)
    beyond = page("planned_reviews", 3)
    assert beyond["slots"] == [] and beyond["total"] == 3
    assert PRIVATE not in str(f.history)


def test_planning_limit_never_turns_hidden_reviews_into_zero(f, capsys):
    early, waiting = f.stories["tenant-0"]
    following = dict(
        early, schedule_slot_at=early["schedule_slot_at"] + timedelta(days=1)
    )
    f.stories["tenant-0"] = [early] + [following] * (reads.HORIZON - 1)
    known = planning_page(f, capsys, "planned_reviews")["data"]
    assert known["total"] == 0 and known["slots"] == [] and not known["truncated"]
    assert planning_page(f, capsys, "planning_calendar")["data"]["days"][-1]["complete"]
    f.stories["tenant-0"].append(
        dict(waiting, schedule_slot_at=following["schedule_slot_at"])
    )
    unknown = planning_page(f, capsys, "planned_reviews")["data"]
    assert unknown == {
        "slots": [],
        "total": None,
        "next_offset": None,
        "truncated": True,
        "explanation": "More planned Stories exist. The review total is unknown.",
    }
    days = planning_page(f, capsys, "planning_calendar")["data"]
    assert days["truncated"] and days["next_offset"] is None
    assert [day["complete"] for day in days["days"]] == [True, False]
    assert days["days"][-1]["scheduled"] == reads.HORIZON - 1
    assert days["days"][-1]["awaiting_approval"] == 0


@pytest.mark.parametrize("name", ["planning_calendar", "planned_reviews"])
def test_planning_bounds_private_fields_and_reader_failure(f, capsys, name):
    for args in (
        {"limit": 0},
        {"limit": 11},
        {"offset": -1},
        {"offset": reads.HORIZON},
    ):
        assert planning_page(f, capsys, name, code=64, **args) == reads.failure(
            "invalid_args", name
        )
    for args in ({"offset": True}, {"account": PRIVATE}, {"limit": "1"}):
        assert document(call(f, name, **args)) == reads.failure("invalid_args", name)
    assert document(call(f, name, workspace=PROFILES["gallery"])) == reads.failure(
        "not_found", name
    )
    assert not f.trace
    f.stories["tenant-0"][-1]["schedule_slot_at"] = None
    assert planning_page(f, capsys, name, code=4) == reads.failure(
        "api_unreachable", name
    )
    assert not f.verified and PRIVATE not in str(f.history)


def test_planning_scope_discovery_matches_call_and_generated_grammar(f, capsys):
    from storydump_cli.owner_catalog import TOOLS

    for ref in ("cli-0", "mcp-0"):
        conn = f.connections[ref]
        conn.grant = replace(conn.grant, scopes=frozenset({"stories:planned"}))
        f.rotate(ref)
    available = run(f, capsys, "list", "--workspace", "studio")["data"]
    assert available == f.rpc("tools/list").json()["result"]
    assert [t["name"] for t in available["tools"]] == [
        "planned_stories",
        "planning_calendar",
        "planned_reviews",
    ]
    for tool in available["tools"]:
        name = tool["name"]
        schema = deepcopy(tool["inputSchema"])
        assert schema["properties"]["workspace"].pop("const") == PROFILES["studio"]
        assert next(t for t in TOOLS if t["name"] == name) == {
            "name": name,
            "description": tool["description"],
            "scope": "stories:planned",
            "inputSchema": schema,
        }
        assert tool["_meta"]["storydump.app/contract"]["scope"] == "stories:planned"
        assert planning_page(f, capsys, name)["error"] is None
    assert document(call(f, "workspace_status")) == reads.failure(
        "not_authorized", "workspace_status"
    )


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--workspace", "studio", "--workspace", "gallery"],
        ["--workspace", "studio", "--limit", PRIVATE],
        ["--api", "https://fixture.invalid"],
    ],
)
def test_no_cli_fallback_or_echo(f, capsys, options):
    result = run(f, capsys, "planned_stories", *options, code=64)
    assert PRIVATE not in str(result) and not f.trace


def test_no_command_or_ops_reach(f):
    for name in (
        *vocabulary.COMMANDS,
        "tokens",
        "tokens/revoke",
        "waitlist",
        "posture",
        "jobs",
        "unknown",
    ):
        response = call(f, name)
        assert response.json()["error"]["code"] == -32602
        body = {"name": name, "arguments": {"workspace": PROFILES["studio"]}}
        assert f.post(PROFILES["studio"], body).json() == document(response)
    for path in (
        "/api/v1/me/tokens",
        "/api/v1/workspaces/ws_demo_a/commands/approve",
        "/authorize",
    ):
        assert f.client.post(path).status_code == 404
    assert not f.trace and not f.verified


@pytest.mark.parametrize(
    "args",
    [
        {"limit": True},
        {"limit": 0},
        {"limit": "1"},
        {"limit": 11},
        {"offset": -1},
        {"offset": reads.HORIZON},
        {"unknown": PRIVATE},
        {"workspace": None},
    ],
)
def test_strict_arguments(f, args):
    response = call(f, **args)
    assert response.json()["error"]["code"] == -32602
    assert document(response)["error"]["reason"] == "invalid_args"
    assert not f.trace


def test_failures_are_not_empty_and_private(f, monkeypatch, caplog):
    f.stories["tenant-0"][0]["state"] = PRIVATE
    response = call(f)
    assert document(response)["error"]["reason"] == "api_unreachable"
    assert not f.verified
    assert PRIVATE not in response.text + caplog.text + str(f.history)

    async def unavailable(*args, **kwargs):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(reads.workspaces, "list_intents", unavailable)
    assert document(call(f))["error"]["reason"] == "api_unreachable"
    monkeypatch.setattr(f, "finish", unavailable)
    assert call(f, "workspace_status").status_code == 503
    assert not f.verified
    assert PRIVATE not in caplog.text + str(f.history)


def test_response_caps(f, monkeypatch):
    monkeypatch.setattr(reads, "MAX_RESULT_BYTES", 50)
    assert document(call(f))["error"]["reason"] == "api_unreachable"
    monkeypatch.setattr(http, "DISCOVERY_BYTES", 350)
    assert f.rpc("tools/list").status_code == 503
    assert not f.verified


def test_access_audience_and_resource(f):
    assert f.client.post("/mcp", json={}).status_code == 401
    assert (
        f.client.post(
            "/mcp", headers={"cookie": "session=ignored"}, json={}
        ).status_code
        == 401
    )
    assert (
        f.rpc("ping", headers={**f.headers(), "cookie": "session=ignored"}).status_code
        == 401
    )
    assert f.rpc("ping", headers=f.headers("cli")).status_code == 401
    assert f.client.post("/owner", headers=f.headers(), json={}).status_code == 401
    for label in ("person", "service", "operator"):
        assert (
            f.rpc("ping", headers={"Authorization": "Bearer sdt_" + label}).status_code
            == 401
        )
    f.connections["mcp-0"].resource += "/other"
    assert f.rpc("tools/list").status_code == 401
    assert not f.trace


@pytest.mark.parametrize(("path", "audience"), [("/mcp", "mcp"), ("/owner", "cli")])
def test_query_cannot_authorize_or_override_the_selected_workspace(f, path, audience):
    payload = status_request("studio")
    if audience == "mcp":
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": payload}
    endpoint = path + "?workspace=" + PROFILES["gallery"] + "&access_token=ignored"
    assert f.client.post(endpoint, json=payload).status_code == 401
    assert not f.trace
    response = f.client.post(endpoint, headers=f.headers(audience), json=payload)
    assert response.status_code == 200
    assert ("workspace", f.workspace_ids["studio"]) in f.trace
    assert all(ws == f.workspace_ids["studio"] for _, ws in f.trace)


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize(
    "mode", ["expired", "revoked", "rotated", "disabled", "stopped", "withdrawn"]
)
def test_no_delivery_after_withdrawal(f, monkeypatch, when, mode):
    old = f.headers()
    conn = f.connections["mcp-0"]

    def withdraw():
        match mode:
            case "expired":
                f.now = conn.expires
            case "revoked":
                conn.revoked = True
            case "rotated":
                f.rotate("mcp-0")
            case "disabled":
                f.disabled.add("actor")
            case "stopped":
                f.stop("actor")
            case "withdrawn":
                conn.grant = replace(conn.grant, scopes=frozenset())

    if when == "before":
        withdraw()
    else:
        original = f.finish

        async def end(*args):
            withdraw()
            return await original(*args)

        monkeypatch.setattr(f, "finish", end)
    response = f.client.post(
        "/mcp",
        headers=old,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "planned_stories",
                "arguments": {"workspace": PROFILES["studio"]},
            },
        },
    )
    assert response.status_code == 401 and "scheduled" not in response.text
    assert not f.verified and not f.history
    assert bool(f.trace) == (when == "during")


@pytest.mark.parametrize("audience", ["cli", "mcp"])
def test_stop_while_receiving_body_prevents_dispatch(f, audience):
    request = {
        "name": "planned_stories",
        "arguments": {"workspace": PROFILES["studio"]},
    }
    if audience == "mcp":
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": request}

    def chunks():
        body = json.dumps(request).encode()
        yield body[:-1]
        f.stop("actor")
        yield body[-1:]

    response = f.client.post(
        "/mcp" if audience == "mcp" else "/owner",
        headers={**f.headers(audience), "Content-Type": "application/json"},
        content=chunks(),
    )
    assert response.status_code == 401 and response.json()["data"] is None
    assert not f.trace and not f.history and not f.verified


def status_request(alias):
    return {"name": "workspace_status", "arguments": {"workspace": PROFILES[alias]}}


def test_individual_revoke_is_local(f):
    f.connections["mcp-0"].revoked = True
    assert call(f).status_code == 401
    assert f.rpc("tools/list", alias="gallery").status_code == 200
    assert f.post(PROFILES["studio"], status_request("studio")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("member,other", [("actor", "peer"), ("peer", "actor")])
async def test_personal_stop_preserves_teammate_and_publishing(f, member, other):
    before = deepcopy(f.workspaces)
    for alias in PROFILES:
        for audience in ("cli", "mcp"):
            assert await f.complete_setup(f.begin_setup("peer", alias, audience))
        assert f.rpc("tools/list", alias=alias, member=member).status_code == 200
        assert (
            f.post(PROFILES[alias], status_request(alias), member=member).status_code
            == 200
        )
    pending = f.begin_setup(member, "gallery", "cli")
    unrelated = f.begin_setup(other, "studio", "mcp")
    f.stop(member)
    assert not await f.complete_setup(pending)
    for alias, ref in PROFILES.items():
        request = status_request(alias)
        mark = len(f.trace)
        for method, body in (("tools/list", {}), ("tools/call", request)):
            blocked = f.rpc(method, body, alias, member=member)
            assert blocked.status_code == 401 and blocked.json()["data"] is None
        for body in (
            {"name": "tools/list", "arguments": request["arguments"]},
            request,
        ):
            blocked = f.post(ref, body, member=member)
            assert blocked.status_code == 401 and blocked.json()["data"] is None
        assert len(f.trace) == mark
        assert f.rpc("tools/list", alias=alias, member=other).status_code == 200
        cli_result = f.post(ref, request, member=other)
        mcp_result = f.rpc("tools/call", request, alias, member=other)
        assert cli_result.status_code == mcp_result.status_code == 200
        assert cli_result.json() == document(mcp_result)
        assert (
            cli_result.json()["data"]["paused"]
            == before[f.workspace_ids[alias]]["is_paused"]
        )
    assert await f.complete_setup(unrelated)
    assert f.workspaces == before


@pytest.mark.parametrize("audience", ["cli", "mcp"])
@pytest.mark.parametrize("stopped", ["actor", "peer"])
@pytest.mark.parametrize(
    "name", ["planned_stories", "planning_calendar", "planned_reviews"]
)
def test_personal_stop_during_final_check(f, monkeypatch, audience, stopped, name):
    original = reads.active_workspace
    checks = 0

    async def stop_at_handoff(*args):
        nonlocal checks
        workspace = await original(*args)
        checks += 1
        if checks == 2:
            # The reader has returned and the adapter has prepared its response.
            f.stop(stopped)
        return workspace

    monkeypatch.setattr(reads, "active_workspace", stop_at_handoff)
    request = {
        "name": name,
        "arguments": {"workspace": PROFILES["studio"]},
    }
    response = (
        f.post(PROFILES["studio"], request)
        if audience == "cli"
        else f.rpc("tools/call", request)
    )
    assert checks == 2 and ("planned", "tenant-0") in f.trace
    if stopped == "actor":
        assert response.status_code == 401 and response.json() == reads.failure(
            "not_authorized"
        )
        assert not f.verified and not f.history
    else:
        assert response.status_code == 200 and name in response.text
        assert len(f.verified) == len(f.history) == 1


@pytest.mark.asyncio
async def test_fresh_consent_only_restores_selected_client(f, capsys):
    old = f.headers("cli", "studio")
    pending = f.begin_setup("actor", "studio", "cli")
    f.stop("actor")
    for alias in PROFILES:
        for name in ("list", "workspace_status"):
            denial = run(f, capsys, name, "--workspace", alias, code=3)
            assert denial["error"]["reason"] == "not_authorized"
    fresh = f.begin_setup("actor", "studio", "cli")
    assert await f.complete_setup(fresh)
    assert not await f.complete_setup(fresh)
    assert not await f.complete_setup(pending)
    assert not f.rotate("cli-0")
    assert (
        f.client.post("/owner", headers=old, json=status_request("studio")).status_code
        == 401
    )
    assert run(f, capsys, "workspace_status", "--workspace", "studio")["error"] is None
    assert run(f, capsys, "list", "--workspace", "gallery", code=3)["data"] is None
    for alias in PROFILES:
        assert f.rpc("tools/list", alias=alias).status_code == 401


@pytest.mark.asyncio
async def test_pending_setup_rechecks_membership_and_stop(f, monkeypatch):
    pending = f.begin_setup("actor", "gallery", "cli")
    del f.members["tenant-1", "actor"]
    assert not await f.complete_setup(pending)
    f.members["tenant-1", "actor"] = "member"
    assert not await f.complete_setup(pending)
    original = reads.active_workspace

    async def stop_during_check(*args):
        workspace = await original(*args)
        f.stop("actor")
        return workspace

    monkeypatch.setattr(reads, "active_workspace", stop_during_check)
    pending = f.begin_setup("actor", "studio", "mcp")
    assert not await f.complete_setup(pending)
    assert len(f.connections) == 4


def test_protocol_and_no_side_effects_from_notifications(f):
    init = f.rpc(
        "initialize",
        {
            "protocolVersion": "future",
            "capabilities": {},
            "clientInfo": {"name": "demo", "version": "1"},
        },
    )
    assert init.json()["result"]["protocolVersion"] == http.VERSION
    assert f.rpc("ping").json()["result"] == {}
    for method in ("notifications/initialized", "tools/call"):
        response = f.client.post(
            "/mcp",
            headers=f.headers(),
            json={
                "jsonrpc": "2.0",
                "method": method,
                "params": {"name": "planned_stories"},
            },
        )
        assert response.status_code == 202 and response.content == b""
    assert f.rpc("commands/execute").json()["error"]["code"] == -32601
    assert (
        f.rpc("tools/list", {"cursor": "unexpected"}).json()["error"]["code"] == -32602
    )
    assert not f.history and not f.trace
    assert "no-store" in init.headers["cache-control"]


def test_http_guards(f):
    for key, value, status in [
        ("Origin", "https://outside.invalid", 403),
        ("Sec-Fetch-Site", "cross-site", 403),
        ("MCP-Protocol-Version", "bad", 400),
        ("Content-Type", "text/plain", 415),
        ("Accept", "text/event-stream", 406),
        ("Accept", "application/json;q=0", 406),
    ]:
        assert f.rpc("ping", headers={**f.headers(), key: value}).status_code == status
    assert f.client.get("/mcp").status_code == 405
    assert f.client.get("/mcp", headers={"origin": "null"}).status_code == 403
    assert f.client.get("/mcp").headers["allow"] == "POST"
    assert call(f, unknown="x" * http.BODY_BYTES).status_code == 413
    assert not f.trace


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("[]", -32600),
        ("{", -32700),
        ('{"a":1,"a":2}', -32700),
        ('{"n":NaN}', -32700),
        ('{"jsonrpc":"2.0","method":"ping","id":true}', -32600),
        ('{"jsonrpc":"2.0","method":"ping","id":3,"params":[]}', -32602),
    ],
)
def test_bad_rpc(f, raw, code):
    response = f.client.post(
        "/mcp", headers={**f.headers(), "content-type": "application/json"}, content=raw
    )
    assert response.json()["error"]["code"] == code
    assert not f.trace


@pytest.mark.parametrize("request_id", ["\ud800", "prefix\udfff"])
def test_invalid_unicode_id_is_refused_before_dispatch(f, request_id):
    message = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": status_request("studio"),
    }
    response = f.client.post(
        "/mcp",
        headers={**f.headers(), "content-type": "application/json"},
        content=json.dumps(message),
    )
    assert response.status_code == 400
    assert response.json() == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32600, "message": "Invalid request"},
    }
    assert not f.trace and not f.history and not f.verified


def test_valid_surrogate_pair_round_trips_in_id(f):
    response = f.client.post(
        "/mcp",
        headers={**f.headers(), "content-type": "application/json"},
        content=r'{"jsonrpc":"2.0","method":"ping","id":"\ud83d\ude80"}',
    )
    assert response.json() == {"jsonrpc": "2.0", "id": "🚀", "result": {}}


def test_only_sanitized_history_and_no_credentials(f, caplog):
    caplog.set_level("DEBUG")
    call(f, PRIVATE)
    call(f, unexpected=PRIVATE)
    response = call(f)
    assert f.history[-1][-2:] == ("planned_stories", "ok")
    output = response.text + str(f.history) + caplog.text
    assert all(
        field not in output
        for field in (
            PRIVATE,
            "file_name",
            "caption",
            "tenant-0",
            "origin_handle",
            *f.credentials,
        )
    )


def test_recheck_membership_before_handoff(f, monkeypatch):
    original = f.finish

    async def end(*args):
        del f.members["tenant-0", "actor"]
        return await original(*args)

    monkeypatch.setattr(f, "finish", end)
    response = call(f)
    assert response.status_code == 404 and "scheduled" not in response.text
    assert not f.verified and not f.history


@pytest.mark.parametrize(
    "name", ["planned_stories", "planning_calendar", "planned_reviews"]
)
def test_real_cli_failure_reasons_match_mcp(f, capsys, name):
    for label in ("cli-0", "mcp-0"):
        conn = f.connections[label]
        conn.grant = replace(conn.grant, scopes=frozenset({"workspace:status"}))
        f.rotate(label)
    assert run(f, capsys, name, "--workspace", "studio", code=3) == document(
        call(f, name)
    )
    del f.workspaces["tenant-0"]["dry_run_mode"]
    assert run(
        f, capsys, "workspace_status", "--workspace", "studio", code=4
    ) == document(call(f, "workspace_status"))
    assert not f.verified


def test_stream_and_version(f, monkeypatch):
    headers = f.headers()
    headers.pop("MCP-Protocol-Version")
    assert f.rpc("ping", headers=headers).status_code == 400
    assert (
        f.rpc(
            "ping", headers={**f.headers(), "Accept": "application/json;q=0.7"}
        ).status_code
        == 200
    )
    assert (
        f.rpc(
            "ping", headers={**f.headers(), "Accept": "application/json;q=0, */*"}
        ).status_code
        == 406
    )
    response = f.client.post(
        "/mcp", headers=f.headers(), json={"jsonrpc": "2.0", "id": 9, "result": {}}
    )
    assert response.status_code == 202 and not response.content
    assert (
        f.client.post(
            "/mcp",
            headers={**f.headers(), "content-type": "application/json"},
            content=iter([b" " * 5000, b" " * 5000]),
        ).status_code
        == 413
    )
    assert not f.trace

    async def slow(_):
        raise TimeoutError

    monkeypatch.setattr(http, "_body", slow)
    assert f.rpc("ping").status_code == 408


def test_cli_does_not_load_existing_credentials(f, monkeypatch, capsys):
    def refuse(*args):
        raise AssertionError("legacy credentials reached")

    monkeypatch.setattr("storydump_cli.main.Runtime.token", refuse)
    monkeypatch.setattr("storydump_cli.main.Runtime.backend", refuse)
    monkeypatch.setattr("storydump_cli.main.build_runtime", refuse)
    assert run(f, capsys, "workspace_status", "--workspace", "studio")["data"][
        "dry_run"
    ]


def test_withdrawal_before_cli_call_is_a_normalized_denial(f, capsys):
    for ref in ("cli-0", "mcp-0"):
        connection = f.connections[ref]
        connection.grant = replace(connection.grant, scopes=frozenset())
    denied = run(f, capsys, "planned_stories", "--workspace", "studio", code=3)
    assert denied["error"]["reason"] == "not_authorized"
    assert call(f).json() == denied
    assert not f.trace and not f.history and not f.verified

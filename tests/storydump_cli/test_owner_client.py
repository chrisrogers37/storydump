"""In-process synthetic issuer, ephemeral keyring double and real CLI parser."""

import asyncio
import base64
import hashlib
import json
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier, Event
from urllib.parse import parse_qsl, urlencode, urlsplit
from unittest.mock import MagicMock
from uuid import uuid4

import click
import httpx
import pytest

from scripts import owner_catalog
from src.services.target import owner_readiness, vocabulary
from storydump_cli import owner_client
from storydump_cli.config import DEFAULT_API_URL
from storydump_cli.main import Runtime, build_runtime, cli, main
from storydump_cli.owner_catalog import (
    INSPECTION_SCOPES,
    ALL_READ_SCOPES,
    MEDIA_SCOPE,
    READINESS_SCOPES,
    SCOPES,
    TOOLS,
)
from storydump_cli.owner_client import HostedOwnerProfile, OwnerProfile
from tests.owner_reads.fixture import Fixture, NOW, ORIGIN, PRIVATE, PROFILES

PLANNING = "stories:planned workspace:status"
READINESS = "stories:planned workspace:readiness workspace:status"
REVIEW_LINK = "https://storydump.app/dashboard/story-review#" + "f" * 64
PREVIEW = [
    "owner",
    "story_preview",
    "--workspace",
    "studio",
    "--review-url",
    REVIEW_LINK,
]
JPEG = b"\xff\xd8\xff\xe0fixture\xff\xd9"


class Store:
    __module__ = "keyring.backends.macOS"

    def __init__(self):
        self.entries = {}

    def get_keyring(self):
        return self

    def get_password(self, service, key):
        assert service.startswith("storydump.owner.v1:")
        return self.entries.get((service, key))

    def delete_password(self, service, key):
        del self.entries[service, key]

    def set_password(self, service, key, value):
        self.entries[service, key] = value


class Client:
    def __init__(self, directory):
        self.fixture = Fixture()
        self.store = Store()
        self.now = NOW
        self.selection = "studio"
        self.grants = []
        self.refreshes = {}
        self.requests = []
        self.callback = lambda uri: uri
        self.answer = lambda pair: httpx.Response(200, json=pair)
        self.profile = OwnerProfile(
            ORIGIN,
            "cli-demo",
            SCOPES,
            transport=httpx.MockTransport(self.post),
            keyring=self.store,
            authorize=self.authorize,
        )
        self.runtime = Runtime(
            directory,
            DEFAULT_API_URL,
            owner_profile=self.profile,
            now_fn=lambda: self.now,
            env={"STORYDUMP_TOKEN": PRIVATE},
        )

    def authorize(self, url):
        assert url.startswith(self.profile.origin + "/oauth/authorize?")
        self.request = dict(parse_qsl(urlsplit(url).query))
        assert self.request["response_type"] == "code"
        assert self.request["code_challenge_method"] == "S256"
        assert owner_client._known_scope(self.profile, self.request["scope"])
        assert self.request["resource"] == self.profile.origin + "/owner"
        assert self.request["client_id"] == self.profile.client_id
        assert "workspace" not in self.request
        params = {
            "iss": self.profile.origin,
            "state": self.request["state"],
            "code": "c" * 43,
        }
        return self.callback(self.request["redirect_uri"] + "?" + urlencode(params))

    def post(self, request):
        assert request.method == "POST" and str(request.url).startswith(
            self.profile.origin + "/"
        )
        assert "cookie" not in request.headers and "origin" not in request.headers
        self.requests.append(request.url.path)
        if request.url.path == "/owner":
            reply = self.fixture.client.post(
                "/owner", content=request.content, headers=dict(request.headers)
            )
            return httpx.Response(reply.status_code, json=reply.json())
        assert request.url.path == "/oauth/token"
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        assert "authorization" not in request.headers
        params = dict(parse_qsl(request.content.decode()))
        assert params["client_id"] == self.profile.client_id
        assert params["resource"] == self.profile.origin + "/owner"
        self.grants.append(params["grant_type"])
        if params["grant_type"] == "authorization_code":
            selection, scope = self.selection, self.request["scope"]
            assert params["redirect_uri"] == self.request["redirect_uri"]
            assert params["code"] == "c" * 43
            digest = hashlib.sha256(params["code_verifier"].encode()).digest()
            assert (
                base64.urlsafe_b64encode(digest).decode().rstrip("=")
                == self.request["code_challenge"]
            )
        else:
            assert "scope" not in params
            selection, scope = self.refreshes.pop(params["refresh_token"])
        self.refresh = str(len(self.grants)).zfill(43)
        self.refreshes[self.refresh] = selection, scope
        token = "a" + str(len(self.grants)).zfill(42)
        index = list(PROFILES).index(selection)
        self.fixture.credentials[token] = self.fixture.connections[f"cli-{index}"].grant
        return self.answer(
            dict(
                token_type="Bearer",
                access_token=token,
                refresh_token=self.refresh,
                expires_in=899,
                workspace_ref=PROFILES[selection],
                scope=scope,
            )
        )

    def run(self, capsys, *args, code=0):
        argv = [*args, "--json"]
        result = (
            main(argv)
            if self.runtime is None
            else cli.main(args=argv, standalone_mode=False, obj=self.runtime)
        )
        output = capsys.readouterr()
        assert result == code and not output.err
        assert PRIVATE not in output.out
        answer = json.loads(output.out)
        vocabulary.check_envelope(answer)
        return answer

    def connect(self, capsys, name="studio", code=0, *, access=None):
        options = [] if access is None else ["--access", access]
        return self.run(
            capsys, "owner", "connect", "--alias", name, *options, code=code
        )

    def read(self, capsys, selection="studio", code=0):
        return self.run(
            capsys, "owner", "workspace_status", "--workspace", selection, code=code
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Runtime, "token", lambda *_: pytest.fail("legacy token"))
    return Client(tmp_path)


def test_catalog_is_generated_from_cli_operations():
    assert owner_catalog.TARGET.read_text() == owner_catalog.render()
    assert owner_catalog.SETTINGS.read_text() == owner_catalog.render_settings()
    assert SCOPES == {"workspace:status", "stories:planned"}
    assert READINESS_SCOPES == SCOPES | {"workspace:readiness"}
    assert INSPECTION_SCOPES == READINESS_SCOPES | {
        "workspace:settings",
        "stories:history",
    }
    assert MEDIA_SCOPE == "stories:media"
    names = [tool["name"] for tool in TOOLS]
    pos = names.index("story_preview")
    assert names[pos - 1 : pos + 2] == [
        "story_history",
        "story_preview",
        "change_targets",
    ]


def test_installed_two_workspaces_discovery_reads_and_withdrawal(
    client, capsys, caplog
):
    for alias, ref in PROFILES.items():
        client.selection = alias
        assert client.connect(capsys, alias)["data"] == {"workspace_ref": ref}
        before = client.fixture.verified.copy()
        discovery = client.run(capsys, "owner", "list", "--workspace", alias)
        assert (
            discovery["data"]
            == client.fixture.rpc("tools/list", alias=alias).json()["result"]
        )
        assert client.fixture.verified == before
        assert client.read(capsys, ref)["data"] == {
            "paused": alias == "gallery",
            "dry_run": True,
        }
        planned = client.run(
            capsys, "owner", "planned_stories", "--workspace", alias, "--limit", "1"
        )
        rpc = client.fixture.rpc(
            "tools/call",
            {"name": "planned_stories", "arguments": {"workspace": ref, "limit": 1}},
            alias=alias,
        )
        assert planned == rpc.json()["result"]["structuredContent"]
    assert client.read(capsys)["data"]["paused"] is False
    client.fixture.stop("actor")
    assert client.read(capsys, code=3)["error"]["reason"] == "not_authorized"
    assert not list(client.runtime.config_dir.iterdir())
    assert all(
        s not in caplog.text for s in [client.request["state"], client.refresh, PRIVATE]
    )


def test_offline_help_no_legacy_or_store_fallback(client, capsys, monkeypatch):
    monkeypatch.setattr(client.store, "get_keyring", lambda: pytest.fail("keyring"))
    for name in cli.commands["owner"].commands:
        assert (
            cli.main(
                args=["owner", name, "--help"],
                standalone_mode=False,
                obj=client.runtime,
            )
            == 0
        )
        assert "Example" in capsys.readouterr().out
    client.runtime.owner_profile = None
    for result in (client.connect(capsys, code=3), client.read(capsys, code=3)):
        assert result["error"]["reason"] == "not_authorized"
    assert not client.requests


def test_alias_and_namespace_cannot_be_ambiguous(client, capsys):
    client.connect(capsys)
    client.connect(capsys, "ws_demo_a", code=64)
    client.connect(capsys, "studio", code=3)
    client.read(capsys, "stud", code=1)
    client.read(capsys, "ws_missing", code=1)
    client.runtime.owner_profile = replace(client.profile, client_id="different")
    client.read(capsys, code=1)
    client.runtime.owner_profile = replace(
        client.profile, origin="https://other.invalid"
    )
    client.read(capsys, code=1)
    assert client.requests == ["/oauth/token"]


def test_refuse_host_overrides_and_unsafe_store_before_authorization(
    client, capsys, monkeypatch
):
    with pytest.raises(ValueError):
        replace(client.profile, origin=DEFAULT_API_URL)
    client.run(
        capsys, "--api", ORIGIN, "owner", "connect", "--alias", "studio", code=64
    )
    client.runtime.api_url = DEFAULT_API_URL
    client.runtime.env = {"STORYDUMP_API": ORIGIN}
    client.connect(capsys, code=64)
    client.runtime.env = {}
    monkeypatch.setattr(Store, "__module__", "keyrings.alt.file")
    client.connect(capsys, code=3)
    assert not client.requests and not hasattr(client, "request")


@pytest.mark.parametrize(
    "change",
    [
        lambda uri: uri.replace("127.0.0.1", "localhost"),
        lambda uri: uri.replace(":49152", ":49153"),
        lambda uri: uri.replace("/callback", "/callback/"),
        lambda uri: uri.replace("state=", "state=wrong"),
        lambda uri: uri.replace("iss=", "iss=other"),
        lambda uri: uri.replace("code=", "error="),
        lambda uri: uri + "&code=duplicate",
        lambda uri: uri + "#fragment",
        lambda uri: uri + "&extra=value",
    ],
)
def test_invalid_callback_never_exchanges(client, capsys, change):
    client.callback = change
    client.connect(capsys, code=3)
    assert not client.requests and not client.store.entries


@pytest.mark.parametrize("mode", ["ok", "slow", "wrong-host", "oversized"])
def test_loopback_callback_without_a_listener(client, capsys, monkeypatch, mode):
    sock = MagicMock()
    listener = sock.return_value.__enter__.return_value
    listener.getsockname.return_value = ("127.0.0.1", 54321)
    conn = MagicMock()
    listener.accept.return_value = (conn, None)
    # Keep asyncio's self-pipe on real local sockets.
    monkeypatch.setattr(owner_client, "socket", MagicMock(socket=sock))

    def browser(url):
        redirect = client.authorize(url)
        assert redirect.startswith("http://127.0.0.1:54321/callback?")
        target = redirect.removeprefix("http://127.0.0.1:54321")
        host = "localhost" if mode == "wrong-host" else "127.0.0.1:54321"
        conn.recv.return_value = (
            f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode()
        )
        if mode == "slow":
            conn.recv.side_effect = TimeoutError
        if mode == "oversized":
            conn.recv.return_value = b"x" * 8192
        return True

    client.runtime.owner_profile = replace(
        client.profile, authorize=None, open_browser=browser
    )
    client.connect(capsys, code=0 if mode == "ok" else 3)
    listener.bind.assert_called_once_with(("127.0.0.1", 0))
    assert 0 < listener.settimeout.call_args.args[0] <= 180
    assert bool(client.grants) == (mode == "ok")


@pytest.mark.parametrize("issued", [True, -1, 0, int(NOW.timestamp()) + 1])
def test_invalid_stored_issue_time_neither_reads_nor_rotates(client, capsys, issued):
    client.connect(capsys)
    entries = client.store.entries
    key = next(k for k in entries if k[1] == PROFILES["studio"])
    _, pair = json.loads(entries[key])
    entries[key] = json.dumps([issued, pair])
    before = entries.copy()
    assert client.read(capsys, code=3)["error"]["reason"] == "not_authorized"
    assert entries == before
    assert client.requests == ["/oauth/token"]


def test_concurrent_expired_reads_rotate_once(client, capsys):
    client.connect(capsys)
    client.now += timedelta(minutes=15)
    ready = Barrier(2)

    def read():
        with click.Context(cli, obj=client.runtime):
            ready.wait(timeout=5)
            return (
                owner_client._Connections()
                .read(
                    PROFILES["studio"],
                    {
                        "name": "workspace_status",
                        "arguments": {"workspace": PROFILES["studio"]},
                    },
                )
                .status_code
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(read) for _ in range(2)]
        assert [task.result(timeout=10) for task in futures] == [200, 200]
    assert client.grants == ["authorization_code", "refresh_token"]
    client.read(capsys)
    assert len(client.grants) == 2


@pytest.mark.parametrize(
    "mode", ["lost", "redirect", "changed", "wrong-scope", "bad-lifetime"]
)
def test_uncertain_or_invalid_rotation_requires_reauthorization(client, capsys, mode):
    client.connect(capsys)
    client.now += timedelta(minutes=15)

    def fail(pair):
        if mode == "lost":
            raise httpx.ReadTimeout(PRIVATE)
        if mode == "redirect":
            return httpx.Response(307, headers={"location": "https://other.invalid"})
        if mode == "changed":
            pair["workspace_ref"] = PROFILES["gallery"]
        if mode == "wrong-scope":
            pair["scope"] = "unknown"
        if mode == "bad-lifetime":
            pair["expires_in"] = True
        return httpx.Response(200, json=pair)

    client.answer = fail
    assert "unconfirmed" in client.read(capsys, code=4)["error"]["detail"]
    client.read(capsys, code=3)
    assert client.grants == ["authorization_code", "refresh_token"]
    assert client.requests == ["/oauth/token", "/oauth/token"]


def test_scoped_human_output(client, capsys):
    for args, text in (
        (["connect", "--alias", "studio"], "Run a permitted read"),
        (["list", "--workspace", "studio"], "workspace_status"),
        (["workspace_status", "--workspace", "studio"], "Dry run on"),
        (["planned_stories", "--workspace", "studio", "--limit", "1"], "scheduled"),
        (["planning_calendar", "--workspace", "studio"], "2026-12-27 UTC"),
        (["planned_reviews", "--workspace", "studio"], "2026-12-27T13:00:00Z"),
    ):
        runtime = replace(client.runtime, json_mode=False)
        assert cli.main(args=["owner", *args], standalone_mode=False, obj=runtime) == 0
        printed = capsys.readouterr().out
        assert text in printed
        assert not printed.startswith("{")


@pytest.fixture
def installed(client, monkeypatch, tmp_path):
    """Run the console entry point with no runtime injection or real I/O."""
    client.runtime = None
    monkeypatch.setenv("STORYDUMP_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("STORYDUMP_TOKEN", PRIVATE)
    monkeypatch.setenv("HTTPS_PROXY", ORIGIN)
    monkeypatch.setenv("STORYDUMP_INSECURE_HTTP", "1")
    monkeypatch.setitem(sys.modules, "keyring", client.store)
    client.wire = MagicMock(side_effect=lambda **_: httpx.MockTransport(client.post))
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", client.wire)
    network = MagicMock()
    monkeypatch.setattr(owner_client, "socket", network)
    client.listener = network.socket.return_value.__enter__.return_value
    client.listener.getsockname.return_value = ("127.0.0.1", 54321)

    def browser(url):
        host = "127.0.0.1:54321"
        target = client.authorize(url).removeprefix("http://" + host)
        conn = MagicMock()
        conn.recv.return_value = (
            f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode()
        )
        client.listener.accept.return_value = (conn, None)
        return True

    client.browser = MagicMock(side_effect=browser)
    monkeypatch.setattr(owner_client, "_open_browser", client.browser)
    return client


def test_ordinary_release_offline_help_and_fixed_host(installed, monkeypatch, capsys):
    monkeypatch.setenv("STORYDUMP_OWNER_URL", ORIGIN)
    monkeypatch.setattr(Store, "get_keyring", lambda *_: pytest.fail("keyring"))
    assert build_runtime().owner_profile.origin == DEFAULT_API_URL
    assert main(["owner", "--help"]) == 0
    help_text = capsys.readouterr().out
    assert "connect --alias" in help_text and "--workspace" in help_text
    assert "planning-and-readiness" in help_text
    assert main(["owner", "connect", "--help"]) == 0
    help_text = capsys.readouterr().out
    assert "--alias studio-ready --access planning-and-readiness" in help_text
    assert "--access history --allow media" in help_text
    assert "--access manage --allow team" in help_text
    assert "shell history" in " ".join(help_text.split())
    for command in ("team_status", "preview_team"):
        assert main(["owner", command, "--help"]) == 0
        help_text = " ".join(capsys.readouterr().out.split())
        assert "--workspace studio-team" in help_text
        assert "--email" in help_text and "shell history" in help_text
    assert main(["owner", "story_preview", "--help"]) == 0
    help_text = capsys.readouterr().out
    assert "--output NEW_LOCAL_FILE" in help_text
    assert "--review-url" in help_text and "--output preview.jpg" in help_text
    assert main(["owner", "story_history", "--help"]) == 0
    assert "--output" not in capsys.readouterr().out
    installed.wire.assert_not_called()
    installed.browser.assert_not_called()
    installed.listener.bind.assert_not_called()


@pytest.fixture
def hosted(installed):
    installed.profile = build_runtime().owner_profile
    return installed


def test_separate_readiness_alias_and_independent_rotation(hosted, capsys):
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "expires_in": 1})
    hosted.connect(capsys)
    assert hosted.request["scope"] == PLANNING
    hosted.connect(capsys, access="planning-and-readiness", code=3)
    hosted.browser.assert_called_once()
    hosted.selection = "gallery"
    hosted.connect(capsys, "studio-ready", access="planning-and-readiness")
    assert hosted.request["scope"] == READINESS
    assert hosted.browser.call_count == 2
    assert hosted.read(capsys)["data"]["paused"] is False
    assert hosted.read(capsys, "studio-ready")["data"]["paused"] is True
    assert hosted.grants == ["authorization_code"] * 2 + ["refresh_token"] * 2
    assert len({service for service, _ in hosted.store.entries}) == 1
    stored = {
        ref: json.loads(value)[1]["scope"]
        for (_, ref), value in hosted.store.entries.items()
        if ref != "aliases"
    }
    assert stored == {PROFILES["studio"]: PLANNING, PROFILES["gallery"]: READINESS}


@pytest.mark.parametrize("access", ["planning", "planning-and-readiness"])
@pytest.mark.parametrize("refresh", [False, True])
def test_exchange_requires_the_exact_scope_even_for_valid_alternative(
    client, capsys, access, refresh
):
    expected = PLANNING if access == "planning" else READINESS
    wrong = READINESS if expected == PLANNING else PLANNING
    if refresh:
        client.connect(capsys, access=access)
        client.now += timedelta(minutes=15)
    client.answer = lambda pair: httpx.Response(200, json={**pair, "scope": wrong})
    if refresh:
        error = client.read(capsys, code=4)["error"]
        client.read(capsys, code=3)
    else:
        error = client.connect(capsys, access=access, code=4)["error"]
        client.read(capsys, code=1)
    assert client.request["scope"] == expected
    assert "unconfirmed" in error["detail"]
    assert client.requests == ["/oauth/token"] * (2 if refresh else 1)


def test_invalid_or_ambiguous_access_never_starts_consent(hosted, capsys):
    hosted.connect(capsys, access=PRIVATE, code=64)
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "planning",
        "--access",
        "planning-and-readiness",
        code=64,
    )
    hosted.browser.assert_not_called()
    hosted.wire.assert_not_called()
    assert not hosted.store.entries


def test_installed_readiness_envelopes_and_human_setup_guidance(hosted, capsys):
    hosted.connect(capsys, "studio-ready", access="planning-and-readiness")
    assert hosted.request["scope"] == READINESS
    accounts = owner_readiness.AccountSummary(
        total=2,
        connected=1,
        needs_connection=0,
        needs_reconnect=1,
        inactive=0,
        ready=1,
        incomplete=1,
        unknown=0,
        remedies=[owner_readiness.Remedy.RECONNECT],
    )
    sources = owner_readiness.SourceSummary(
        total=1,
        enabled=1,
        off=0,
        paused=0,
        errors=0,
        unobserved=1,
        stale=0,
        partial_coverage=0,
        unavailable=0,
        observed_posts=None,
        remedies=[owner_readiness.Remedy.WAIT],
    )
    workspace = owner_readiness.WorkspaceReadiness(
        state="partial",
        active=2,
        ready=1,
        incomplete=1,
        unknown=0,
        partial_coverage=1,
        remedies=[owner_readiness.Remedy.COVERAGE],
    )

    def read(request):
        assert request.url.path == "/owner"
        assert json.loads(request.content) == {
            "name": verb,
            "arguments": {"workspace": PROFILES["studio"]},
        }
        return httpx.Response(200, json=envelope)

    hosted.wire.side_effect = lambda **_: httpx.MockTransport(read)
    for verb, result, text in [
        ("account_summary", accounts, "1 ready   1 incomplete"),
        ("source_summary", sources, "Observed Instagram posts   unknown"),
        (
            "source_summary",
            sources.model_copy(update={"unobserved": 0, "observed_posts": 0}),
            "Observed Instagram posts   0",
        ),
        ("workspace_readiness", workspace, "Workspace setup   partial"),
    ]:
        envelope = vocabulary.envelope(verb, result.model_dump(mode="json"))
        argv = ["owner", verb, "--workspace", "studio-ready"]
        assert hosted.run(capsys, *argv) == envelope
        assert main(argv) == 0
        output = capsys.readouterr().out
        assert text in output and result.remedies[0] in output
        assert "paused" not in output.lower() or verb == "source_summary"
        assert "dry run" not in output.lower()


@pytest.mark.parametrize(
    "verb,size,code",
    [("list", 131072, 0), ("list", 131073, 4), ("workspace_status", 16385, 4)],
)
def test_discovery_and_regular_read_response_budgets(hosted, capsys, verb, size, code):
    hosted.connect(capsys, access="planning-and-readiness")
    kind = "tools/list" if verb == "list" else verb
    data = {"tools": []} if verb == "list" else {"paused": False, "dry_run": True}
    body = json.dumps(vocabulary.envelope(kind, data)).ljust(size)
    hosted.wire.side_effect = lambda **_: httpx.MockTransport(
        lambda _: httpx.Response(
            200, content=body, headers={"content-type": "application/json"}
        )
    )
    hosted.run(capsys, "owner", verb, "--workspace", "studio", code=code)


def test_hosted_binding_and_direct_http(hosted, monkeypatch, capsys, caplog, tmp_path):
    profile = build_runtime().owner_profile
    assert profile == hosted.profile
    assert profile.binding == {
        "client_id": "storydump-workspace-cli",
        "resource": "https://api.storydump.app/owner",
    }
    assert profile.scope == "stories:planned workspace:status"
    with pytest.raises(TypeError):
        HostedOwnerProfile(origin=ORIGIN)
    with pytest.raises(ValueError):
        profile.post("/mcp")
    requests = []
    post = hosted.post

    def inspect(request):
        requests.append(request)
        response = post(request)
        response.headers["Set-Cookie"] = "unexpected=" + PRIVATE
        return response

    monkeypatch.setattr(hosted, "post", inspect)
    assert hosted.connect(capsys)["data"] == {"workspace_ref": PROFILES["studio"]}
    hosted.listener.bind.assert_called_once_with(("127.0.0.1", 0))
    assert hosted.request["redirect_uri"] == "http://127.0.0.1:54321/callback"
    assert set(hosted.store.entries) == {
        (
            f"storydump.owner.v1:{DEFAULT_API_URL}:storydump-workspace-cli:{DEFAULT_API_URL}/owner:{tmp_path.resolve()}",
            key,
        )
        for key in ("aliases", PROFILES["studio"])
    }
    assert hosted.read(capsys)["data"] == {"dry_run": True, "paused": False}
    assert hosted.requests == ["/oauth/token", "/owner"]
    assert hosted.wire.call_count == len(requests) == 2
    for call, request in zip(hosted.wire.call_args_list, requests, strict=True):
        assert call.kwargs == {"verify": True, "trust_env": False, "retries": 0}
        assert request.extensions["timeout"] == httpx.Timeout(10).as_dict()
        assert request.headers["accept-encoding"] == "identity"
        assert (
            "cookie" not in request.headers and PRIVATE not in request.content.decode()
        )
    assert requests[1].headers["authorization"].startswith("Bearer ")
    assert all(
        secret not in caplog.text
        for secret in (
            PRIVATE,
            hosted.refresh,
            hosted.request["state"],
            requests[1].headers["authorization"],
        )
    )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "failure", ["flag", "environment", "config", "file", "locked", "discard"]
)
def test_hosted_refuses_unsafe_routing_or_storage_before_consent(
    failure, hosted, monkeypatch, capsys, tmp_path
):
    if failure == "flag":
        hosted.run(
            capsys,
            "--api",
            DEFAULT_API_URL,
            "owner",
            "connect",
            "--alias",
            "studio",
            code=64,
        )
    elif failure == "environment":
        monkeypatch.setenv("STORYDUMP_API", ORIGIN)
        hosted.connect(capsys, code=64)
    elif failure == "config":
        (tmp_path / "config.json").write_text(
            json.dumps({"api_url": DEFAULT_API_URL + ":8443"})
        )
        hosted.connect(capsys, code=64)
    else:
        if failure == "file":
            monkeypatch.setattr(Store, "__module__", "keyrings.alt.file")
        elif failure == "locked":
            monkeypatch.setattr(
                hosted.store, "set_password", MagicMock(side_effect=OSError(PRIVATE))
            )
        else:
            monkeypatch.setattr(hosted.store, "set_password", MagicMock())
        hosted.connect(capsys, code=3)
    hosted.browser.assert_not_called()
    hosted.listener.bind.assert_not_called()
    hosted.wire.assert_not_called()


@pytest.mark.parametrize("failure", ["state", "browser", "loopback"])
def test_hosted_failed_callback_never_continues(failure, hosted, capsys):
    if failure == "state":
        hosted.callback = lambda uri: uri.replace("state=", "state=other")
    elif failure == "browser":
        hosted.browser.side_effect = OSError(PRIVATE)
    else:
        hosted.listener.getsockname.return_value = ("127.0.0.1", 80)
    hosted.connect(capsys, code=3)
    hosted.wire.assert_not_called()
    assert list(hosted.store.entries.values()) == ["{}"]


@pytest.mark.parametrize(
    "failure", ["redirect", "oversized", "encoding", "duplicate", "lost"]
)
def test_hosted_exchange_is_bounded_once(failure, hosted, capsys, caplog):
    def answer(pair):
        if failure == "lost":
            raise httpx.ReadTimeout(PRIVATE)
        if failure == "redirect":
            return httpx.Response(307, headers={"location": ORIGIN}, json=pair)
        if failure == "encoding":
            return httpx.Response(200, headers={"content-encoding": "other"}, json=pair)
        body = json.dumps(pair)
        if failure == "oversized":
            body += " " * 16384
        else:
            body = '{"scope":"wrong",' + body[1:]
        return httpx.Response(
            200, headers={"content-type": "application/json"}, content=body
        )

    hosted.answer = answer
    assert "unconfirmed" in hosted.connect(capsys, code=4)["error"]["detail"]
    assert hosted.requests == ["/oauth/token"]
    assert hosted.wire.call_count == 1
    assert list(hosted.store.entries.values()) == ["{}"]
    assert PRIVATE not in caplog.text and hosted.refresh not in caplog.text


@pytest.mark.parametrize(
    "failure",
    [
        "lost",
        "unavailable",
        "temporary",
        "gateway",
        "proxy_503",
        "denied",
        "contradictory",
    ],
)
@pytest.mark.parametrize("refresh", [True, False])
def test_issuer_outcomes_are_distinct_and_never_retried(
    failure, refresh, hosted, capsys, caplog
):
    def answer(pair):
        if refresh and len(hosted.grants) == 1:
            return httpx.Response(200, json={**pair, "expires_in": 1})
        if failure == "lost":
            raise httpx.ReadTimeout(PRIVATE)
        if failure in ("gateway", "proxy_503"):
            return httpx.Response(502 if failure == "gateway" else 503, text=PRIVATE)
        if failure == "contradictory":
            return httpx.Response(400, json={**pair, "error": "invalid_grant"})
        if failure == "denied":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(
            400 if failure == "temporary" else 503,
            json={"error": "temporarily_unavailable"},
        )

    hosted.answer = answer
    if refresh:
        hosted.connect(capsys)
    invoke = hosted.read if refresh else hosted.connect
    denied = failure == "denied"
    error = invoke(capsys, code=3 if denied else 4)["error"]
    if denied:
        assert error["reason"] == "not_authorized"
    else:
        assert error["reason"] == "api_unreachable"
        assert (
            "unavailable" if failure in ("temporary", "unavailable") else "unconfirmed"
        ) in error["detail"]
        assert "reconnect" in error["fix"]
    if refresh:
        hosted.read(capsys, code=3)
    assert hosted.grants == (
        ["authorization_code", "refresh_token"] if refresh else ["authorization_code"]
    )
    assert PRIVATE not in caplog.text and hosted.refresh not in caplog.text


def test_hosted_deadline_does_not_join_stalled_system_resolver(
    hosted, monkeypatch, capsys, tmp_path
):
    import fcntl
    import os

    started, release, finished = Event(), Event(), Event()

    def resolve(*args, **kwargs):
        started.set()
        release.wait(2)
        finished.set()
        return []

    async def pending(request):
        await asyncio.get_running_loop().getaddrinfo("api.invalid", 443)
        pytest.fail("a late lookup must not resume the request")

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(owner_client.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(owner_client, "_HTTP_SECONDS", 0.1)
    hosted.wire.side_effect = lambda **_: httpx.MockTransport(pending)
    try:
        assert "unconfirmed" in hosted.connect(capsys, code=4)["error"]["detail"]
        assert started.is_set() and not finished.is_set()
        fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
    finally:
        release.set()
        assert finished.wait(2)
    assert hosted.wire.call_count == 1
    assert hosted.grants == []


@pytest.mark.parametrize("stall", ["headers", "body"])
def test_refresh_deadline_cancels_in_flight_request_once(
    stall, hosted, monkeypatch, capsys, caplog
):
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "expires_in": 1})
    hosted.connect(capsys)
    cancelled = []

    async def slow():
        try:
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            cancelled.append(stall)
            raise

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{"
            await slow()
            yield b"}"

    async def pending(request):
        issued = hosted.post(request)
        if stall == "headers":
            await slow()
            return issued
        return httpx.Response(
            200, headers={"content-type": "application/json"}, stream=Body()
        )

    monkeypatch.setattr(owner_client, "_HTTP_SECONDS", 0.05)
    hosted.wire.side_effect = lambda **_: httpx.MockTransport(pending)
    error = hosted.read(capsys, code=4)["error"]
    assert "unconfirmed" in error["detail"]
    assert cancelled == [stall]
    hosted.read(capsys, code=3)
    assert hosted.grants == ["authorization_code", "refresh_token"]
    assert hosted.requests == ["/oauth/token", "/oauth/token"]
    assert hosted.wire.call_count == 2
    assert PRIVATE not in caplog.text and hosted.refresh not in caplog.text


@pytest.mark.parametrize("failure", ["lost", "discard"])
def test_hosted_refresh_must_be_retired_locally_before_sending(
    failure, hosted, monkeypatch, capsys
):
    def short_lived(pair):
        if len(hosted.grants) > 1:
            raise httpx.ReadTimeout(PRIVATE)
        return httpx.Response(200, json={**pair, "expires_in": 1})

    hosted.answer = short_lived
    hosted.connect(capsys)
    if failure == "discard":
        monkeypatch.setattr(hosted.store, "set_password", MagicMock())
    hosted.read(capsys, code=4 if failure == "lost" else 3)
    hosted.read(capsys, code=3)
    assert hosted.grants == (
        ["authorization_code", "refresh_token"]
        if failure == "lost"
        else ["authorization_code"]
    )


@pytest.mark.parametrize(
    "platform,command",
    [("darwin", ["/usr/bin/open"]), ("linux", ["/usr/bin/gio", "open"])],
)
def test_desktop_handoff_ignores_shell_browser_and_legacy_credentials(
    platform, command, monkeypatch
):
    launcher = MagicMock()
    launcher.return_value.returncode = 0
    monkeypatch.setattr(owner_client.subprocess, "run", launcher)
    monkeypatch.setattr(owner_client, "sys", MagicMock(platform=platform))
    monkeypatch.setenv("BROWSER", PRIVATE)
    monkeypatch.setenv("STORYDUMP_TOKEN", PRIVATE)
    url = ORIGIN + "/oauth/authorize"
    assert owner_client._open_browser(url)
    assert launcher.call_args.args == ([*command, url],)
    options = launcher.call_args.kwargs
    assert not {"BROWSER", "STORYDUMP_TOKEN"}.intersection(options["env"])
    assert options["stdout"] == options["stderr"] == owner_client.subprocess.DEVNULL
    assert 0 < options["timeout"] <= 10


@pytest.mark.parametrize(
    "access,scope",
    [
        ("settings", "workspace:settings"),
        ("history", "stories:history"),
        ("insights", "workspace:insights"),
        ("controls", "workspace:controls"),
        ("all-reads", " ".join(sorted(ALL_READ_SCOPES))),
    ],
)
def test_installed_owner_choices_and_no_silent_widening(hosted, capsys, access, scope):
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "expires_in": 1})
    hosted.connect(capsys, access=access)
    assert hosted.request["scope"] == scope
    wrong = (
        READINESS
        if access == "settings"
        else " ".join(sorted([*scope.split(), MEDIA_SCOPE]))
    )
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "scope": wrong})
    assert "unconfirmed" in hosted.read(capsys, code=4)["error"]["detail"]
    assert hosted.requests == ["/oauth/token", "/oauth/token"]


@pytest.mark.parametrize("with_link", [False, True])
def test_installed_owner_history_and_settings_in_terminal(hosted, capsys, with_link):
    hosted.connect(capsys, access="all-reads")

    def read(request):
        op = json.loads(request.content)["name"]
        assert request.url.path == "/owner"
        if op == "workspace_settings":
            data = dict(
                timezone="UTC",
                posts_per_day=3,
                posting_hours_start=21,
                posting_hours_end=2,
                paused=True,
                dry_run=True,
                api_publishing_enabled=False,
                approval_mode="manual",
                approval_ttl_minutes=dict(value=30, inherited=True),
                skip_ttl_days=dict(value=1, inherited=False),
                repost_ttl_days=dict(value=5, inherited=True),
            )
        else:
            assert op == "story_history"
            data = dict(
                stories=[
                    dict(
                        origin="planned",
                        state="posted",
                        scheduled_at="2026-12-27T12:00:00Z",
                        state_since="2026-12-27T12:01:00Z",
                        evidence="Dry run only",
                        review_url="https://storydump.app/dashboard/story-review#"
                        + "a" * 64,
                    )
                ],
                next_offset=1,
                truncated=False,
            )
            if not with_link:
                del data["stories"][0]["review_url"]
        return httpx.Response(200, json=vocabulary.envelope(op, data))

    hosted.wire.side_effect = lambda **_: httpx.MockTransport(read)
    assert main(["owner", "workspace_settings", "--workspace", "studio"]) == 0
    output = capsys.readouterr().out
    assert "21:00 to 02:00" in output and "30 minutes (inherited)" in output
    assert "API publishing off" in output and "Paused" in output
    assert (
        main(["owner", "story_history", "--workspace", "studio", "--limit", "1"]) == 0
    )
    output = capsys.readouterr().out
    assert "Dry run only" in output and "--offset 1" in output
    assert ("/dashboard/story-review#" in output) == with_link
    assert "12:00:00Z" in output and "12:01:00Z" in output


@pytest.mark.parametrize(
    "flags,added",
    [
        (("--allow", "settings"), {"settings:change"}),
        (("--allow", "publish"), {"stories:publish"}),
        (
            ("--allow", "publish", "--allow", "review-media", "--confirm-in", "chat"),
            {"stories:publish", "stories:review-media", "changes:confirm"},
        ),
        (
            (
                "--allow",
                "publish",
                "--allow",
                "review-media",
                "--allow",
                "publishing",
                "--allow",
                "reschedule",
                "--allow",
                "settings",
                "--allow",
                "media",
                "--confirm-in",
                "chat",
            ),
            {
                "stories:publish",
                "stories:review-media",
                "stories:reschedule",
                "settings:change",
                "publishing:control",
                MEDIA_SCOPE,
                "changes:confirm",
            },
        ),
        (("--allow", "reschedule", "--confirm-in", "browser"), {"stories:reschedule"}),
        (
            ("--allow", "reschedule", "--allow", "media"),
            {"stories:reschedule", MEDIA_SCOPE},
        ),
        (
            (
                "--allow",
                "settings",
                "--allow",
                "reschedule",
                "--allow",
                "publishing",
                "--confirm-in",
                "chat",
            ),
            {
                "settings:change",
                "stories:reschedule",
                "publishing:control",
                "changes:confirm",
            },
        ),
    ],
)
def test_installed_change_permissions_are_explicit(hosted, capsys, flags, added):
    hosted.run(
        capsys, "owner", "connect", "--alias", "studio", "--access", "manage", *flags
    )
    assert hosted.request["scope"] == " ".join(
        sorted(INSPECTION_SCOPES | {"changes:review"} | added)
    )


@pytest.mark.parametrize(
    "flags",
    [
        ("--access", "manage"),
        ("--access", "manage", "--allow", "publishing"),
        ("--access", "manage", "--allow", "review-media"),
        ("--access", "manage", "--allow", "settings", "--allow", "review-media"),
        ("--access", "all-reads", "--allow", "publish"),
        ("--allow", "media"),
        ("--access", "planning-and-readiness", "--allow", "media"),
        ("--access", "settings", "--allow", "media"),
        ("--access", "history", "--allow", "media", "--allow", "media"),
        ("--access", "history", "--allow", "media", "--confirm-in", "chat"),
        ("--access", "manage", "--allow", "media"),
        ("--access", "manage", "--allow", "publishing", "--allow", "media"),
        ("--access", "manage", "--allow", "settings", "--allow", "settings"),
        (
            "--access",
            "manage",
            "--allow",
            "settings",
            "--confirm-in",
            "chat",
            "--confirm-in",
            "browser",
        ),
        ("--access", "all-reads", "--allow", "settings"),
        ("--confirm-in", "chat"),
    ],
)
def test_ambiguous_authority_stops_before_consent(hosted, capsys, flags):
    hosted.run(capsys, "owner", "connect", "--alias", "studio", *flags, code=64)
    hosted.browser.assert_not_called()
    hosted.wire.assert_not_called()
    assert not hosted.store.entries


@pytest.mark.parametrize(
    "fault",
    [
        "another_review",
        "wrong_kind",
        "malformed",
        "mix_without_publishing",
        "lost",
        "none",
    ],
)
def test_change_receipt_requires_the_requested_reference(hosted, capsys, fault):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "manage",
        "--allow",
        "settings",
        "--confirm-in",
        "chat",
    )
    ref = str(uuid4())
    original = ("owner", "apply_change", "--workspace", "studio", "--change-ref", ref)
    hosted.run(capsys, *original, "--change-ref", str(uuid4()), code=64)
    hosted.run(
        capsys,
        "owner",
        "preview_settings",
        "--workspace",
        "studio",
        "--setting",
        "is_paused",
        "--value",
        "true",
        "--value",
        "false",
        code=64,
    )
    assert hosted.requests == ["/oauth/token"]

    def response(request):
        assert json.loads(request.content) == {
            "name": "apply_change",
            "arguments": {"workspace": PROFILES["studio"], "change_ref": ref},
        }
        if fault == "lost":
            raise httpx.ReadTimeout("fixture")
        receipt = dict(
            change_ref=str(uuid4()) if fault == "another_review" else ref,
            operation="preview_settings",
            state="verified",
            before="old",
            after="new",
            effects="Applies to future reviews.",
            target="Workspace",
            confirmation="chat",
            publishing=False,
            expires_at="2027-01-15T10:00:00Z",
        )
        if fault == "malformed":
            receipt.pop("effects")
        if fault == "mix_without_publishing":
            receipt["operation"] = "preview_mix"
        return httpx.Response(
            200,
            json=vocabulary.envelope(
                "owner" if fault == "wrong_kind" else "apply_change", receipt
            ),
        )

    hosted.wire.side_effect = lambda **_: httpx.MockTransport(response)
    result = hosted.run(capsys, *original, code=0 if fault == "none" else 4)
    if fault == "none":
        assert result["data"]["state"] == "verified"
    else:
        assert "unknown" in result["error"]["detail"]
        assert "change_status" in result["error"]["fix"]


@pytest.mark.parametrize("access", ["history", "all-reads"])
def test_history_links_alone_do_not_allow_a_preview(hosted, capsys, tmp_path, access):
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "expires_in": 1})
    hosted.connect(capsys, access=access)
    out = tmp_path / "preview.jpg"
    error = hosted.run(capsys, *PREVIEW, "--output", str(out), code=3)["error"]
    assert error["reason"] == "not_authorized"
    assert hosted.requests == ["/oauth/token"]
    assert not out.exists()


def test_preview_arguments_checked_before_access(hosted, capsys, tmp_path):
    destination = ["--output", str(tmp_path / "preview.jpg")]
    for args in [
        PREVIEW,
        [*PREVIEW, "--output", "-"],
        [*PREVIEW, *destination, *destination],
        [*PREVIEW, *destination, "--workspace", "studio"],
        [*PREVIEW, *destination, "--review-url", REVIEW_LINK],
        [*PREVIEW, *destination, "--json"],
        ["owner", "story_history", "--workspace", "studio", *destination],
    ]:
        hosted.run(capsys, *args, code=64)
    for link in (
        REVIEW_LINK[:-1],
        REVIEW_LINK + "\n",
        REVIEW_LINK.replace("https:", "http:"),
        REVIEW_LINK.replace("storydump.app", "other.invalid"),
        REVIEW_LINK[:-1] + "F",
    ):
        hosted.run(capsys, *PREVIEW[:-1], link, *destination, code=64)
    hosted.wire.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.fixture
def preview(hosted, capsys):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "history",
        "--allow",
        "media",
    )
    assert hosted.request["scope"] == "stories:history stories:media"
    data = {
        "review_url": REVIEW_LINK,
        "status": "attached",
        "caption": "not_sent",
        "image": {
            "type": "image",
            "mimeType": "image/jpeg",
            "data": base64.b64encode(JPEG).decode(),
        },
    }

    def read(request):
        assert request.url.path == "/owner"
        assert json.loads(request.content) == {
            "name": "story_preview",
            "arguments": {"workspace": PROFILES["studio"], "review_url": REVIEW_LINK},
        }
        return httpx.Response(200, json=vocabulary.envelope("story_preview", data))

    hosted.wire.side_effect = lambda **_: httpx.MockTransport(read)
    return data


@pytest.mark.parametrize("available", [False, True])
def test_preview_summary_stays_separate_from_image(
    hosted, preview, capsys, caplog, tmp_path, available
):
    if not available:
        preview.pop("image")
        preview["status"] = "unavailable"
    expected = {key: value for key, value in preview.items() if key != "image"}
    for json_mode in (True, False):
        output = tmp_path / ("first.jpg" if json_mode else "second.jpg")
        args = [*PREVIEW, "--output", str(output)]
        if json_mode:
            result = hosted.run(capsys, *args)
            assert result == vocabulary.envelope("story_preview", expected)
        else:
            assert main(args) == 0
            streams = capsys.readouterr()
            assert not streams.err
            assert REVIEW_LINK in streams.out and "posted caption" in streams.out
            assert (
                "video thumbnail" if available else "Preview unavailable"
            ) in streams.out
            assert base64.b64encode(JPEG).decode() not in streams.out
        if available:
            assert output.read_bytes() == JPEG
            assert output.stat().st_mode & 0o777 == 0o600
        else:
            assert not output.exists()
    assert base64.b64encode(JPEG).decode() not in caplog.text


def test_preview_never_overwrites_or_follows_links(hosted, preview, capsys, tmp_path):
    existing = tmp_path / "existing"
    existing.write_bytes(b"keep")
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "other")
    folder = tmp_path / "folder"
    folder.symlink_to(tmp_path, target_is_directory=True)
    for path in (existing, dangling, folder / "other"):
        error = hosted.run(capsys, *PREVIEW, "--output", str(path), code=2)["error"]
        assert error["reason"] == "storage_unavailable" and REVIEW_LINK in error["fix"]
    assert existing.read_bytes() == b"keep"
    assert dangling.is_symlink() and not (tmp_path / "other").exists()


@pytest.mark.parametrize(
    "fault",
    [
        "link",
        "caption",
        "extra",
        "unavailable",
        "missing",
        "mime",
        "base64",
        "jpeg",
        "oversize",
    ],
)
def test_preview_fails_closed_on_unexpected_payload(
    hosted, preview, capsys, tmp_path, fault
):
    image = preview["image"]
    if fault == "link":
        preview["review_url"] = REVIEW_LINK[:-1] + "b"
    elif fault == "caption":
        preview["caption"] = PRIVATE
    elif fault == "extra":
        preview["source"] = PRIVATE
    elif fault == "unavailable":
        preview["status"] = "unavailable"
    elif fault == "missing":
        del preview["image"]
    elif fault == "mime":
        image["mimeType"] = "image/png"
    elif fault == "base64":
        image["data"] += "!"
    elif fault == "jpeg":
        image["data"] = base64.b64encode(b"other").decode()
    else:
        image["data"] = base64.b64encode(
            JPEG[:-2].ljust(2 * 1024 * 1024 - 1, b"x") + JPEG[-2:]
        ).decode()
    out = tmp_path / "preview.jpg"
    error = hosted.run(capsys, *PREVIEW, "--output", str(out), code=4)["error"]
    assert error["reason"] == "api_unreachable" and not out.exists()


def test_preview_only_accepts_bounded_wire_and_image(hosted, capsys, tmp_path):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "all-reads",
        "--allow",
        "media",
    )
    assert hosted.request["scope"] == " ".join(sorted(ALL_READ_SCOPES | {MEDIA_SCOPE}))
    jpeg = JPEG[:-2].ljust(2 * 1024 * 1024 - 2, b"x") + JPEG[-2:]
    data = {
        "review_url": REVIEW_LINK,
        "status": "attached",
        "caption": "not_sent",
        "image": {
            "type": "image",
            "mimeType": "image/jpeg",
            "data": base64.b64encode(jpeg).decode(),
        },
    }
    body = json.dumps(vocabulary.envelope("story_preview", data)).ljust(3 * 1024 * 1024)
    for extra, code in [(" ", 4), ("", 0)]:
        out = tmp_path / f"preview-{code}.jpg"
        hosted.wire.side_effect = lambda **_: httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=body + extra, headers={"content-type": "application/json"}
            )
        )
        hosted.run(capsys, *PREVIEW, "--output", str(out), code=code)
        if code == 0:
            assert out.read_bytes() == jpeg
        else:
            assert not out.exists()


@pytest.fixture
def publication(hosted, capsys):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "manage",
        "--allow",
        "publish",
        "--allow",
        "review-media",
        "--confirm-in",
        "chat",
    )
    return dict(
        change_ref=str(uuid4()),
        operation="preview_publish",
        state="pending",
        before="Ready for review",
        after="Queue one Story",
        effects="A dry run only.",
        target="Proposed photo",
        confirmation="chat",
        publishing=True,
        expires_at="2027-01-15T10:00:00Z",
    )


def _reply_for(hosted, operation, data, **args):
    def response(request):
        assert request.url.path == "/owner"
        assert json.loads(request.content) == {
            "name": operation,
            "arguments": {"workspace": PROFILES["studio"], **args},
        }
        return httpx.Response(200, json=vocabulary.envelope(operation, data))

    hosted.wire.side_effect = lambda **_: httpx.MockTransport(response)


def test_team_requires_one_address_and_own_permission_before_contact(hosted, capsys):
    hosted.connect(capsys, access="all-reads")
    hosted.wire.reset_mock()
    email = "member@example.test"
    for command, flags in (
        ("team_status", []),
        ("preview_team", ["--action", "invite"]),
    ):
        args = ["owner", command, "--workspace", "studio", *flags]
        hosted.run(capsys, *args, code=64)
        for invalid in (
            email + ",another@example.test",
            "https://example.test/" + email,
        ):
            hosted.run(capsys, *args, "--email", invalid, code=64)
        args.extend(["--email", email])
        hosted.run(capsys, *args, "--email", email, code=64)
        hosted.run(capsys, *args, "--role", "owner", code=64)
        denied = hosted.run(capsys, *args, code=3)
        assert email not in json.dumps(denied)
    hosted.wire.assert_not_called()


@pytest.fixture
def team(hosted, capsys):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "manage",
        "--allow",
        "team",
    )
    return "member@example.test"


def test_team_status_only_reports_initial_attempt_and_invitation(hosted, team, capsys):
    args = ["owner", "team_status", "--workspace", "studio", "--email", team]
    status = dict(membership="none", invitation="pending", email_delivery="sent")
    _reply_for(hosted, "team_status", status, email=team)
    assert hosted.run(capsys, *args)["data"] == status
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "Latest invitation pending" in text and "Initial email attempt" in text
    assert "Handed to the email provider" in text and team not in text
    for update in (
        dict(membership="private", invitation="private", email_delivery="none"),
        dict(membership="ambiguous", invitation="expired", email_delivery="unknown"),
        dict(membership="member", invitation="accepted", email_delivery="failed"),
    ):
        _reply_for(hosted, "team_status", update, email=team)
        assert hosted.run(capsys, *args)["data"] == update
    for invalid in (
        {"join_url": PRIVATE},
        {"membership": "owner"},
        {"invitation": "delivered"},
        {"email_delivery": PRIVATE},
    ):
        _reply_for(hosted, "team_status", status | invalid, email=team)
        assert hosted.run(capsys, *args, code=4)["data"] is None


def test_team_exact_member_preview_and_receipt_boundaries(hosted, team, capsys):
    email = "m" * 64 + "@" + ("d" * 59 + ".") * 3 + "test.test"
    assert len(email) == vocabulary.MAX_EMAIL_LENGTH
    args = ["owner", "preview_team", "--workspace", "studio", "--email", email]
    hosted.run(capsys, *args, "--action", "promote", code=64)
    ref = str(uuid4())
    receipt = dict(
        change_ref=ref,
        operation="preview_team",
        state="pending",
        before="Current Team access",
        after="Updated Team access",
        effects="Affects one Member.",
        target=email,
        confirmation="browser",
        publishing=False,
        expires_at="2027-01-15T10:00:00Z",
    )
    for action in ("invite", "revoke_invitation", "remove_member"):
        _reply_for(hosted, "preview_team", receipt, email=email, action=action)
        assert hosted.run(capsys, *args, "--action", action)["data"] == receipt
    for invalid in ({"target": team}, {"publishing": True}, {"join_url": PRIVATE}):
        _reply_for(
            hosted, "preview_team", receipt | invalid, email=email, action="invite"
        )
        answer = hosted.run(capsys, *args, "--action", "invite", code=4)
        assert "unknown" in answer["error"]["detail"]
    status = ["owner", "change_status", "--workspace", "studio", "--change-ref", ref]
    verified = receipt | {"state": "verified"}
    _reply_for(hosted, "change_status", verified, change_ref=ref)
    assert main(status) == 0
    assert "Team action recorded. Use team_status" in capsys.readouterr().out
    for invalid in (
        {"target": email + "x"},
        {"target": "Not an email"},
        {"operation": "preview_workspace", "target": "x" * 113},
    ):
        _reply_for(hosted, "change_status", verified | invalid, change_ref=ref)
        hosted.run(capsys, *status, code=4)


def test_publication_selectors_and_hash_checked_before_access(hosted, capsys):
    propose = ["owner", "preview_publish", "--workspace", "studio"]
    for args in (
        [],
        ["--item", "item"],
        ["--account", "account"],
        ["--target", "upcoming", "--item", "item", "--account", "account"],
        ["--target", "one", "--target", "two"],
    ):
        hosted.run(capsys, *propose, *args, code=64)
    decide = [
        "owner",
        "apply_change",
        "--workspace",
        "studio",
        "--change-ref",
        str(uuid4()),
    ]
    for args in (
        ["--review-code", "BAD"],
        ["--review-code", "f" * 64, "--review-code", "b" * 64],
    ):
        hosted.run(capsys, *decide, *args, code=64)
    assert hosted.requests == []


def test_publication_targets_proposal_and_queued_receipt(hosted, publication, capsys):
    for kind in ("accounts", "items", "approvals"):
        page = dict(items=[], next_offset=None, truncated=False)
        _reply_for(hosted, "change_targets", page, kind=kind, limit=5, offset=0)
        assert (
            hosted.run(
                capsys,
                "owner",
                "change_targets",
                "--workspace",
                "studio",
                "--kind",
                kind,
            )["data"]
            == page
        )
    for args in ({"target": "b" * 64}, {"item": "e" * 64, "account": "a" * 64}):
        _reply_for(hosted, "preview_publish", publication, **args)
        options = [v for key, value in args.items() for v in ("--" + key, value)]
        assert (
            hosted.run(
                capsys, "owner", "preview_publish", "--workspace", "studio", *options
            )["data"]
            == publication
        )
    ref = publication["change_ref"]
    digest = "a" * 64
    queued = publication | {"state": "queued", "review_url": REVIEW_LINK}
    _reply_for(hosted, "apply_change", queued, change_ref=ref, review_code=digest)
    options = ["--workspace", "studio", "--change-ref", ref]
    assert (
        hosted.run(capsys, "owner", "apply_change", *options, "--review-code", digest)[
            "data"
        ]
        == queued
    )
    _reply_for(hosted, "change_status", queued, change_ref=ref)
    assert main(["owner", "change_status", *options]) == 0
    output = capsys.readouterr().out
    assert "Publication remains unconfirmed" in output and REVIEW_LINK in output
    assert "automatic posting" not in output and "not applied" not in output


@pytest.mark.parametrize(
    "fault",
    [
        "missing_link",
        "wrong_link",
        "other_operation",
        "verified",
        "missing_permission",
        "unexpected_link",
    ],
)
def test_reject_misleading_publication_receipt(hosted, publication, capsys, fault):
    queued = publication | {"state": "queued", "review_url": REVIEW_LINK}
    if fault == "missing_link":
        queued.pop("review_url")
    elif fault == "wrong_link":
        queued["review_url"] = "https://example.invalid"
    elif fault == "other_operation":
        queued["operation"] = "preview_settings"
    elif fault == "verified":
        queued.pop("review_url")
        queued["state"] = "verified"
    elif fault == "missing_permission":
        queued["publishing"] = False
    else:
        queued["state"] = "pending"
    ref = publication["change_ref"]
    _reply_for(hosted, "change_status", queued, change_ref=ref)
    answer = hosted.run(
        capsys,
        "owner",
        "change_status",
        "--workspace",
        "studio",
        "--change-ref",
        ref,
        code=4,
    )
    assert answer["error"]["reason"] == "api_unreachable"


def test_posted_media_permission_does_not_reveal_proposed_photo(
    hosted, capsys, tmp_path
):
    hosted.run(
        capsys,
        "owner",
        "connect",
        "--alias",
        "studio",
        "--access",
        "manage",
        "--allow",
        "publish",
        "--allow",
        "media",
        "--confirm-in",
        "chat",
    )
    out = tmp_path / "review.jpg"
    answer = hosted.run(
        capsys,
        "owner",
        "review_image",
        "--workspace",
        "studio",
        "--change-ref",
        str(uuid4()),
        "--output",
        str(out),
        code=3,
    )
    assert answer["error"]["reason"] == "not_authorized" and not out.exists()
    assert hosted.requests == ["/oauth/token"]


@pytest.mark.parametrize(
    "mode", ["ok", "unavailable", "hash", "missing", "mismatch", "extra", "leak"]
)
def test_review_image_is_private_and_identifies_the_proposal(
    hosted, publication, capsys, tmp_path, mode
):
    ref = publication["change_ref"]
    data = dict(
        change_ref=ref,
        status="attached",
        review_code="a" * 64,
        image={
            "type": "image",
            "mimeType": "image/jpeg",
            "data": base64.b64encode(JPEG).decode(),
        },
    )
    if mode in ("unavailable", "leak"):
        data.update(status="unavailable", review_code=None)
        if mode == "unavailable":
            data.pop("image")
    elif mode == "hash":
        data["review_code"] = "z" * 64
    elif mode == "mismatch":
        data["change_ref"] = str(uuid4())
    elif mode == "extra":
        data["caption"] = PRIVATE
    elif mode == "missing":
        data.pop("review_code")
    _reply_for(hosted, "review_image", data, change_ref=ref)
    out = tmp_path / "photo.jpg"
    ok = mode in ("ok", "unavailable")
    result = hosted.run(
        capsys,
        "owner",
        "review_image",
        "--workspace",
        "studio",
        "--change-ref",
        ref,
        "--output",
        str(out),
        code=0 if ok else 4,
    )
    if ok:
        assert result["data"] == {k: v for k, v in data.items() if k != "image"}
    else:
        assert result["error"]["reason"] == "api_unreachable"
    if mode == "ok":
        assert out.read_bytes() == JPEG and out.stat().st_mode & 0o777 == 0o600
    else:
        assert not out.exists()

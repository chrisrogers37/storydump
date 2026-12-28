"""In-process synthetic issuer, ephemeral keyring double and real CLI parser."""

import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from urllib.parse import parse_qsl, urlencode, urlsplit
from unittest.mock import MagicMock

import click
import httpx
import pytest

from scripts import owner_catalog
from src.services.target import vocabulary
from storydump_cli import owner_client
from storydump_cli.config import DEFAULT_API_URL
from storydump_cli.main import Runtime, cli
from storydump_cli.owner_catalog import SCOPES
from storydump_cli.owner_client import OwnerProfile
from tests.owner_reads.fixture import Fixture, NOW, ORIGIN, PRIVATE, PROFILES


class Store:
    __module__ = "keyring.backends.macOS"

    def __init__(self):
        self.entries = {}

    def get_keyring(self):
        return self

    def get_password(self, service, key):
        assert service.startswith("storydump.owner.v1:")
        return self.entries.get((service, key))

    def set_password(self, service, key, value):
        self.entries[service, key] = value


class Client:
    def __init__(self, directory):
        self.fixture = Fixture()
        self.store = Store()
        self.now = NOW
        self.selection = "studio"
        self.grants = []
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
        assert url.startswith(ORIGIN + "/oauth/authorize?")
        self.request = dict(parse_qsl(urlsplit(url).query))
        assert self.request["response_type"] == "code"
        assert self.request["code_challenge_method"] == "S256"
        assert self.request["scope"] == self.profile.scope
        assert self.request["resource"] == ORIGIN + "/owner"
        assert self.request["client_id"] == self.profile.client_id
        assert "workspace" not in self.request
        params = {"iss": ORIGIN, "state": self.request["state"], "code": "c" * 43}
        return self.callback(self.request["redirect_uri"] + "?" + urlencode(params))

    def post(self, request):
        assert request.method == "POST" and str(request.url).startswith(ORIGIN + "/")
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
        assert params["resource"] == ORIGIN + "/owner"
        self.grants.append(params["grant_type"])
        if params["grant_type"] == "authorization_code":
            assert params["redirect_uri"] == self.request["redirect_uri"]
            assert params["code"] == "c" * 43
            digest = hashlib.sha256(params["code_verifier"].encode()).digest()
            assert (
                base64.urlsafe_b64encode(digest).decode().rstrip("=")
                == self.request["code_challenge"]
            )
        else:
            assert params["refresh_token"] == self.refresh
        self.refresh = str(len(self.grants)).zfill(43)
        token = "a" + str(len(self.grants)).zfill(42)
        index = list(PROFILES).index(self.selection)
        self.fixture.credentials[token] = self.fixture.connections[f"cli-{index}"].grant
        return self.answer(
            dict(
                token_type="Bearer",
                access_token=token,
                refresh_token=self.refresh,
                expires_in=899,
                workspace_ref=PROFILES[self.selection],
                scope=self.profile.scope,
            )
        )

    def run(self, capsys, *args, code=0):
        result = cli.main(
            args=[*args, "--json"], standalone_mode=False, obj=self.runtime
        )
        output = capsys.readouterr()
        assert result == code and not output.err
        assert PRIVATE not in output.out
        answer = json.loads(output.out)
        vocabulary.check_envelope(answer)
        return answer

    def connect(self, capsys, name="studio", code=0):
        return self.run(capsys, "owner", "connect", "--alias", name, code=code)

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
    monkeypatch.setattr(owner_client.socket, "socket", sock)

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
    client.read(capsys, code=3)
    client.read(capsys, code=3)
    assert client.grants == ["authorization_code", "refresh_token"]
    assert client.requests == ["/oauth/token", "/oauth/token"]


def test_scoped_human_output(client, capsys):
    for args, text in (
        (["connect", "--alias", "studio"], "Run a permitted read"),
        (["list", "--workspace", "studio"], "workspace_status"),
        (["workspace_status", "--workspace", "studio"], "Dry run on"),
        (["planned_stories", "--workspace", "studio", "--limit", "1"], "scheduled"),
    ):
        runtime = replace(client.runtime, json_mode=False)
        assert cli.main(args=["owner", *args], standalone_mode=False, obj=runtime) == 0
        printed = capsys.readouterr().out
        assert text in printed
        assert not printed.startswith("{")

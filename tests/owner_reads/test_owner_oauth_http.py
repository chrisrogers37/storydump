"""HTTP assertions on injected, synthetic profiles. No lifespan or database."""

import base64
import hashlib
import json
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.api import owner_release
from src.api.app import create_app
from src.api.principal import COOKIE, PREAUTH_SCOPE
from src.config.settings import settings
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    owner_connections,
    owner_access,
    vocabulary,
    rate_counters,
    service_tokens,
    sessions,
)
from src.services.target.owner_oauth import Issuer, IssuerProfile, Registration
from src.utils.logger import logger

API = "https://issuer.invalid"
WEB = "https://web.invalid"
REDIRECT = "https://agent.invalid/callback"
SCOPES = frozenset({"workspace:status", "stories:planned"})
BASE = "/api/v1/me/owner-connections"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
DISCOVERY = "/.well-known/oauth-authorization-server"
RESOURCES = "/.well-known/oauth-protected-resource"


@pytest.fixture
def profile():
    return IssuerProfile(
        origin=API,
        web_origin=WEB,
        clients=(
            Registration("test-agent", "mcp", REDIRECT, SCOPES),
            Registration(
                "test-cli",
                "cli",
                "http://127.0.0.1/callback",
                frozenset({"stories:planned"}),
            ),
        ),
    )


class Attempts:
    def __init__(self):
        self.committed = []
        self.full = False

    @asynccontextmanager
    async def begin(self):
        debits = []
        yield debits
        self.committed.extend(debits)

    connect = begin


@pytest.fixture
def client(monkeypatch, profile):
    attempts = Attempts()

    async def increment(tx, *, scope, key, **kwargs):
        assert scope == PREAUTH_SCOPE
        if attempts.full:
            return None
        tx.append(key)
        return 1

    monkeypatch.setattr(rate_counters, "increment", increment)
    monkeypatch.setattr(settings, "WEB_APP_URL", WEB)
    app = create_app(engine=attempts, env={}, owner_profile=profile)
    client = TestClient(
        app, base_url=API, client=("192.0.2.10", 4000), follow_redirects=False
    )
    try:
        yield client
    finally:
        client.close()


def authorization():
    verifier = secrets.token_urlsafe(32)
    challenge = hashlib.sha256(verifier.encode()).digest()
    return {
        "client_id": "test-agent",
        "resource": API + "/mcp",
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "state": secrets.token_urlsafe(32),
        "scope": "workspace:status",
        "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(challenge).decode().rstrip("="),
    }


def private(response, status):
    assert response.status_code == status
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["referrer-policy"] == "no-referrer"


def test_uninstalled_by_default_and_rejects_unsafe_composition(profile):
    app = create_app(engine=Attempts(), env={})
    client = TestClient(app, base_url=API)
    try:
        for path in (DISCOVERY, RESOURCES + "/owner", "/oauth/authorize", BASE):
            assert client.get(path).status_code == 404
        assert client.get(BASE + "/profile").status_code == 404
        for path in (
            "/oauth/token",
            BASE + "/review",
            BASE + "/decision",
            "/owner",
            "/mcp",
        ):
            assert client.post(path).status_code == 404
    finally:
        client.close()
    with pytest.raises(ValueError):
        create_app(env={}, owner_profile=profile)
    with pytest.raises(ValueError):
        create_app(
            engine=Attempts(),
            env={"RAILWAY_ENVIRONMENT_NAME": "production"},
            owner_profile=profile,
        )
    with pytest.raises(ValueError):
        create_app(
            engine=Attempts(),
            env={},
            owner_profile=replace(profile, web_origin="https://example.org"),
        )


def test_discovery_and_challenges_pin_issuer_per_resource(client):
    response = client.get(DISCOVERY, headers={"Host": "untrusted.invalid"})
    private(response, 200)
    assert response.json() == {
        "issuer": API,
        "authorization_endpoint": API + "/oauth/authorize",
        "token_endpoint": API + "/oauth/token",
        "authorization_response_iss_parameter_supported": True,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": sorted(SCOPES),
    }
    for path, scopes, minimum in (
        ("/mcp", sorted(SCOPES), "workspace:status"),
        ("/owner", ["stories:planned"], "stories:planned"),
    ):
        response = client.get(RESOURCES + path)
        private(response, 200)
        assert response.json() == {
            "resource": API + path,
            "authorization_servers": [API],
            "scopes_supported": scopes,
        }
        anonymous = client.post(path)
        assert anonymous.status_code == 401
        assert anonymous.headers["www-authenticate"] == (
            f'Bearer resource_metadata="{API}{RESOURCES}{path}", scope="{minimum}"'
        )
        assert client.get(path).status_code == 405
        # The normal web preflight succeeds for WEB. A resource may not
        # inherit that permission just because it shares the same API.
        preflight = {"Origin": WEB, "Access-Control-Request-Method": "POST"}
        assert client.options(BASE + "/review", headers=preflight).status_code == 200
        assert client.options(path, headers=preflight).status_code == 403
        assert client.post(path, headers={"Origin": WEB}).status_code == 403
    assert client.get(RESOURCES + "/other").status_code == 404


def test_no_slash_redirect_can_repeat_an_authorization_or_body(client):
    for url in ("/oauth/authorize/", "/oauth/token/", BASE + "/decision/", "/mcp/"):
        response = client.post(url, headers={"Host": "other.invalid"})
        private(response, 404)
        assert "location" not in response.headers


def test_navigation_only_and_separately_committed_attempts(client, monkeypatch, caplog):
    params = authorization()
    engine = client.app.state.engine
    authorize = "owner_authorize:192.0.2.10"
    token = "owner_token:192.0.2.10"
    original = Issuer.authorize

    def checked(issuer, values):
        assert engine.committed == [authorize]
        return original(issuer, values)

    monkeypatch.setattr(Issuer, "authorize", checked)
    logger.addHandler(caplog.handler)
    try:
        response = client.get("/oauth/authorize", params=params)
        private(response, 302)
        url = urlsplit(response.headers["location"])
        assert (url.scheme, url.netloc, url.path, url.query) == (
            "https",
            "web.invalid",
            "/dashboard/settings",
            "tab=connections",
        )
        assert dict(parse_qsl(url.fragment, strict_parsing=True)) == params
        assert params["state"] not in response.text + caplog.text
        # TestClient has no access logger. Exercise the installed uvicorn
        # filter with the exact request target and its generated state.
        access = logging.getLogger("uvicorn.access")
        record = access.makeRecord(
            access.name,
            logging.INFO,
            __file__,
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("local", "GET", response.request.url.raw_path.decode(), "1.1", 302),
            None,
        )
        assert access.filter(record)
        assert "/oauth/authorize?<redacted>" in record.getMessage()
        assert params["state"] not in record.getMessage()
        invalid = client.post("/oauth/token", content="bad=%", headers=FORM)
        private(invalid, 400)
        assert engine.committed == [authorize, token]
        engine.full = True
        private(client.get("/oauth/authorize", params=params), 429)
        private(client.post("/oauth/token", content="bad=%", headers=FORM), 429)
        assert engine.committed == [authorize, token]
    finally:
        logger.removeHandler(caplog.handler)


def test_authorize_fails_locally_without_reflecting_fields(client):
    params = authorization()
    encoded = urlencode(params)
    for query in (
        encoded + "&client_id=another",
        encoded.replace("state=", "state=%GG"),
        encoded.replace("state=", "state=%ff"),
        encoded.replace("state=", "state=%00"),
        urlencode({**params, "redirect_uri": "https://untrusted.invalid/callback"}),
        urlencode({**params, "scope": "write"}),
        urlencode({**params, "code_challenge_method": "plain"}),
        urlencode({**params, "resource": API + "/owner"}),
        urlencode({**params, "unexpected": "field"}),
    ):
        refusal = client.get("/oauth/authorize?" + query)
        private(refusal, 400)
        assert "location" not in refusal.headers and params["state"] not in refusal.text
    private(client.get("/oauth/authorize?" + "a" * 8193), 413)


def test_token_form_rejects_ambiguous_inputs_and_hides_failures(
    client, monkeypatch, caplog
):
    marker = secrets.token_urlsafe(32)
    calls = []

    async def fail(issuer, params):
        calls.append(params["grant_type"])
        raise RuntimeError(marker)

    monkeypatch.setattr(Issuer, "exchange", fail)
    monkeypatch.setattr(Issuer, "refresh", fail)
    raw = urlencode(
        {
            "grant_type": "refresh_token",
            "client_id": "test-agent",
            "resource": API + "/mcp",
            "refresh_token": marker,
        }
    )
    for extra in ("&%63lient_id=another", "&bad=%", "&x=%C0%AF", "&x=%00", "&bad"):
        private(client.post("/oauth/token", content=raw + extra, headers=FORM), 400)
    for headers in (
        {**FORM, "Authorization": "Bearer " + marker},
        {**FORM, "Cookie": COOKIE + "=" + marker},
        {**FORM, "Content-Encoding": "gzip"},
        {"Content-Type": "application/json"},
        list(FORM.items()) * 2,
    ):
        private(client.post("/oauth/token", content=raw, headers=headers), 400)
    private(client.post("/oauth/token?extra=1", content=raw, headers=FORM), 400)
    private(
        client.post(
            "/oauth/token", content=iter([b"x" * 4096, b"y" * 4097]), headers=FORM
        ),
        413,
    )
    assert not calls
    caplog.set_level(logging.WARNING, logger=logger.name)
    logger.addHandler(caplog.handler)
    try:
        response = client.post("/oauth/token", content=raw, headers=FORM)
        private(response, 500)
        assert response.json() == {"error": "server_error"}
        assert calls == ["refresh_token"]
        assert marker not in caplog.text + response.text
        assert "Owner authorization unavailable" in caplog.text
    finally:
        logger.removeHandler(caplog.handler)


@pytest.fixture
def session(monkeypatch):
    actor = sessions.Session(str(uuid4()), str(uuid4()))
    value = sessions.new_token()

    async def resolve(tx, *, token_hash):
        if token_hash != sessions.session_hash(value):
            raise TenantResolutionError("invalid_session")
        return actor

    async def resolve_token(tx, *, token_hash):
        return service_tokens.TokenPrincipal(
            str(uuid4()), "test", "operator", actor.user_id, None, None
        )

    monkeypatch.setattr(sessions, "resolve", resolve)
    monkeypatch.setattr(service_tokens, "resolve", resolve_token)
    return actor, value


def test_management_needs_a_session_and_explicit_browser_origin(
    client, session, monkeypatch
):
    actor, value = session
    ws = str(uuid4())
    calls = []

    async def list_connections(access, subject, workspace_id, cursor=None):
        calls.append((subject, workspace_id, cursor))
        return {"connections": [], "next_cursor": None}

    monkeypatch.setattr(
        owner_connections.PostgresAccess, "list_connections", list_connections
    )
    legacy = {"Authorization": "Bearer sdt_" + secrets.token_urlsafe(24)}
    for suffix in ("", "/review", "/decision", "/revoke", "/stop", "/stop-status"):
        send = client.post if suffix else client.get
        private(send(BASE + suffix), 401)
        refused = send(BASE + suffix, headers=legacy)
        private(refused, 403)
        assert refused.json()["reason"] == "session_required"
    cookie = {"Cookie": COOKIE + "=" + value}
    bearer = {"Authorization": "Bearer " + value}
    path = BASE + "?workspace_id=" + ws
    for headers in (
        cookie,
        {**cookie, "Origin": "https://foreign.invalid"},
        {**cookie, **bearer},
        {**bearer, "Origin": WEB},
        list(bearer.items()) * 2,
    ):
        private(client.get(path, headers=headers), 403)
    assert calls == []
    private(client.get(path, headers={**cookie, "Origin": WEB}), 200)
    private(client.get(path + "&cursor=next", headers=bearer), 200)
    assert calls == [(actor, ws, None), (actor, ws, "next")]


def test_management_rejects_ambiguity_before_service(client, session, monkeypatch):
    actor, value = session
    ws = str(uuid4())
    headers = {"Authorization": "Bearer " + value, "Content-Type": "application/json"}
    calls = []

    async def review(issuer, subject, workspace_id, request):
        calls.append((subject, workspace_id, request))
        return {"state": "pending"}

    monkeypatch.setattr(Issuer, "review", review)
    data = {"workspace_id": ws, "request": authorization()}
    encoded = json.dumps(data)
    for raw in (
        encoded.replace(
            '"workspace_id":', '"workspace_id":"duplicate","workspace_id":'
        ),
        encoded.replace('"scope":', '"scope":"extra","scope":'),
        json.dumps({**data, "user_id": actor.user_id}),
        json.dumps({**data, "workspace_id": "bad"}),
        json.dumps({**data, "request": []}),
        json.dumps({**data, "request": {"state": "\ud800"}}),
        json.dumps({**data, "request": {"scope": True}}),
        "{",
    ):
        private(client.post(BASE + "/review", content=raw, headers=headers), 400)
    private(
        client.post(BASE + "/review", content=encoded + " " * 8192, headers=headers),
        413,
    )
    private(
        client.get(BASE + f"?workspace_id={ws}&workspace_id={ws}", headers=headers), 400
    )
    assert not calls
    private(client.post(BASE + "/review", content=encoded, headers=headers), 200)
    assert calls == [(actor, ws, data["request"])]


def test_production_default_preserves_only_management(monkeypatch):
    env = {"RAILWAY_ENVIRONMENT_NAME": "production", "OWNER_ENROLLMENT": "1"}
    monkeypatch.setenv("OWNER_ENROLLMENT", "1")
    app = create_app(engine=Attempts(), env=env)
    client = TestClient(app, base_url=vocabulary.API_URL)
    try:
        for path in (
            DISCOVERY,
            RESOURCES + "/mcp",
            "/oauth/authorize",
        ):
            assert client.get(path).status_code == 404
        assert client.get(BASE + "/profile").status_code == 401
        for path in (
            "/oauth/token",
            BASE + "/review",
            BASE + "/decision",
            "/owner",
            "/mcp",
        ):
            assert client.post(path).status_code == 404
    finally:
        client.close()


def test_hosted_clients_have_fixed_destinations_and_shared_challenge(monkeypatch):
    now = datetime.now(timezone.utc)
    person, workspace = str(uuid4()), str(uuid4())
    seats = frozenset((person, workspace, c.client_id) for c in owner_access.CLIENTS)
    enrollment = owner_access.Enrollment(
        seats, now, now + timedelta(minutes=5), now + timedelta(minutes=10)
    )
    assert person not in repr(enrollment)
    for override in (
        {"seats": frozenset({(person, workspace, "unknown")})},
        {"opens": now.replace(tzinfo=None)},
        {"issue_until": now - timedelta(seconds=1)},
        {"read_until": now},
    ):
        with pytest.raises(ValueError):
            replace(enrollment, **override)
    profile = IssuerProfile.hosted(enrollment)
    cli, claude, codex = profile.clients
    for callback in (
        "http://localhost:5555/callback",
        "http://127.0.0.1:80/callback",
        "http://127.0.0.1:5555/callback/",
    ):
        assert not any(c.accepts(callback) for c in profile.clients)
    for c in (cli, codex):
        assert c.accepts("http://127.0.0.1:5555/callback")
        assert not c.accepts(owner_access.CLAUDE_CALLBACK)
    assert claude.accepts(owner_access.CLAUDE_CALLBACK)
    assert not claude.accepts("http://127.0.0.1:5555/callback")
    for override in (
        {"origin": API},
        {"web_origin": WEB},
        {"clients": (cli, claude, replace(codex, redirect_uri=REDIRECT))},
        {"clients": (cli, claude, replace(codex, scopes=frozenset({"write"})))},
    ):
        with pytest.raises(ValueError):
            replace(profile, **override)
    disjoint = replace(
        profile,
        clients=(
            cli,
            replace(claude, scopes=frozenset({"workspace:status"})),
            replace(codex, scopes=frozenset({"stories:planned"})),
        ),
    )
    assert not disjoint.initial_scopes("mcp")
    assert set(disjoint.scopes("mcp")) == SCOPES
    monkeypatch.setattr(owner_release, "selection", lambda _: enrollment)
    app = create_app(engine=Attempts(), env={"RAILWAY_ENVIRONMENT_NAME": "production"})
    client = TestClient(app, base_url=vocabulary.API_URL)
    try:
        for path in (
            DISCOVERY,
            RESOURCES + "/mcp",
            BASE + "/profile",
            "/mcp",
            "/oauth/token",
        ):
            private(client.get(path, headers={"Host": "unexpected.invalid"}), 404)
            private(
                client.get(vocabulary.API_URL.replace("https:", "http:") + path), 404
            )
        private(client.get(DISCOVERY), 200)
        for endpoint in ("/owner", "/mcp"):
            reply = client.get(RESOURCES + endpoint)
            private(reply, 200)
            assert reply.json()["resource"] == vocabulary.API_URL + endpoint
            challenge = client.post(endpoint)
            assert challenge.status_code == 401
            assert RESOURCES + endpoint in challenge.headers["www-authenticate"]
            if endpoint == "/mcp":
                assert (
                    'scope="stories:planned workspace:status"'
                    in challenge.headers["www-authenticate"]
                )
    finally:
        client.close()


@pytest.mark.asyncio
async def test_hosted_boundary_after_trusted_proxy_before_cors(monkeypatch):
    import shlex
    from pathlib import Path

    import httpx
    import uvicorn
    from uvicorn.main import main as uvicorn_cli

    # Load the API command's real proxy default, without opening a socket.
    procfile = (Path(__file__).resolve().parents[2] / "Procfile").read_text()
    command = next(line for line in procfile.splitlines() if line.startswith("web: "))
    executable, *flags = shlex.split(command[5:].replace("${PORT:-8000}", "8000"))
    assert executable == "uvicorn"
    with uvicorn_cli.make_context(executable, flags) as context:
        assert context.params["app"] == "src.api.app:app"
        proxy_headers = context.params["proxy_headers"]

    now = datetime.now(timezone.utc)
    enrollment = owner_access.Enrollment(
        frozenset({(str(uuid4()), str(uuid4()), "storydump-codex")}),
        now,
        now + timedelta(minutes=1),
        now + timedelta(minutes=2),
    )
    monkeypatch.setattr(owner_release, "selection", lambda _: enrollment)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOSTS", "100.64.0.0/10")
    app = create_app(engine=Attempts(), env={"RAILWAY_ENVIRONMENT_NAME": "production"})
    http_origin = vocabulary.API_URL.replace("https:", "http:")
    forwarded = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.23"}
    config = uvicorn.Config(
        app,
        proxy_headers=proxy_headers,
        log_config=None,
        lifespan="off",
        forwarded_allow_ips="127.0.0.1",
        ws="none",
    )
    config.load()
    for peer, allowed in (
        ("100.64.1.1", True),
        ("192.0.2.24", False),
        ("127.0.0.1", False),
    ):
        wire = httpx.ASGITransport(app=config.loaded_app, client=(peer, 8900))
        async with httpx.AsyncClient(transport=wire, base_url=http_origin) as client:
            private(await client.get(DISCOVERY), 404)
            response = await client.get(DISCOVERY, headers=forwarded)
            private(response, 200 if allowed else 404)
            if allowed:
                assert response.json()["issuer"] == vocabulary.API_URL
            for path in ("/owner", "/mcp"):
                result = await client.post(path, headers=forwarded)
                assert result.status_code == (401 if allowed else 404)
                rejected = await client.options(
                    path,
                    headers={
                        **forwarded,
                        "Origin": "https://untrusted.invalid",
                        "Access-Control-Request-Method": "POST",
                    },
                )
                assert rejected.status_code == (403 if allowed else 404)

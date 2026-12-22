"""Fixtures and helpers for the API layer — the factory, a fake engine, the
seams, and the two builders every sign-in test needs.

Route unit tests never reach SQL: the engine is a fake whose session refuses
`execute`, and each test patches the service function its route calls, so a
route that grows a query without a seam fails loudly here rather than passing
against nothing. The real database path — sign in, create a workspace, list,
approve, as the production role on the replayed target schema — is
`tests/scripts/test_web_router_x2_gate.py`, which imports the same builders.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from starlette.types import ASGIApp

from src.api.app import create_app
from src.api.principal import COOKIE, Principal, current_principal
from src.api import principal
from src.api.routes import auth
from src.config.settings import settings
from src.services.target import google_oidc, health_reads, tenant_resolution
from src.services.target.unit_of_work import asyncpg_url

PRINCIPAL = Principal(
    session_id="11111111-1111-1111-1111-111111111111",
    user_id="22222222-2222-2222-2222-222222222222",
)
WS = "33333333-3333-3333-3333-333333333333"
INTENT = "44444444-4444-4444-4444-444444444444"

#: The configured sign-in world: API host, front-end origin, client id.
API = "https://api.example.test"
FRONT = "https://app.example.test"
CLIENT_ID = "cid"


def unsigned_id_token(state: str, **over) -> str:
    """An ID token as Google would mint it for *state* — claims only, no real
    signature, which is all `verify_id_token` reads (OIDC Core §3.1.3.7 (6)).
    Keyword overrides replace or add claims; a `None` override becomes JSON
    null, so a missing claim is expressible."""
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "exp": now + 300,
        "iat": now,
        "nonce": google_oidc.nonce_for(state),
        "sub": "sub-1",
        "email": "p@example.com",
        "email_verified": True,
        "hd": "example.com",  # Workspace identity unless the case requests a third-party address.
        "name": "P",
    }
    claims.update(over)

    def seg(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{seg({'alg': 'RS256'})}.{seg(claims)}.sig"


def cookie_header(resp: httpx.Response, name: str) -> str:
    """The raw Set-Cookie header for *name* — attributes included, which is
    what the cookie tests assert on."""
    for header in resp.headers.get_list("set-cookie"):
        if header.startswith(name + "="):
            return header
    raise AssertionError(f"no {name} cookie in {resp.headers.get_list('set-cookie')}")


def cookie_value(resp: httpx.Response, name: str) -> str:
    return cookie_header(resp, name).split(";", 1)[0].split("=", 1)[1]


def post_body(
    client: httpx.Client,
    path: str,
    body: bytes,
    *,
    streamed: bool = False,
    content_type: str | None = None,
) -> httpx.Response:
    """POST *body* to *path*, its length declared — or, *streamed*, sent as
    two chunks with no Content-Length, which is checked so that case cannot
    pass on the declared path."""
    half = len(body) // 2
    content = iter([body[:half], body[half:]]) if streamed else body
    headers = {"Content-Type": content_type} if content_type else {}
    request = client.build_request("POST", path, content=content, headers=headers)
    assert ("content-length" in request.headers) is not streamed
    return client.send(request)


async def post_messages(
    app: ASGIApp,
    path: str,
    chunks: list[bytes],
    *,
    declared: bool = False,
    content_type: str | None = None,
) -> tuple[httpx.Response, list[int]]:
    """POST *chunks* to *app* at *path*, each as its own ``http.request``
    message, which `post_body` cannot do: the TestClient joins a streamed body
    into one message. No Content-Length is sent unless *declared*, which is
    checked. Returns the response and the size of each non-empty body message
    the app received, so a test can show that more than one arrived."""
    received: list[int] = []

    async def recording(scope, receive, send):
        async def recorded():
            message = await receive()
            if message["type"] == "http.request" and message.get("body"):
                received.append(len(message["body"]))
            return message

        await app(scope, recorded, send)

    async def body():
        for chunk in chunks:
            yield chunk

    headers = {"Content-Type": content_type} if content_type else {}
    if declared:
        headers["Content-Length"] = str(sum(map(len, chunks)))
    transport = httpx.ASGITransport(app=recording)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        resp = await client.post(path, content=body(), headers=headers)
    assert ("content-length" in resp.request.headers) is declared
    return resp, received


class FakeSession:
    """Refuses SQL. A test that trips this needs a patched seam, not a query."""

    async def execute(self, *args, **kwargs):
        raise AssertionError(
            "a route unit test reached SQL — patch the service seam instead"
        )


class FakeEngine:
    """Only what the routes touch: `begin()` and `connect()`."""

    def __init__(self):
        self.session = FakeSession()

    @asynccontextmanager
    async def begin(self):
        yield self.session

    connect = begin


@pytest.fixture
def stubbed_bound(monkeypatch):
    """The health reads' statement cap, stubbed so a route test never reaches
    SQL; its own pins are `tests/src/services/target/test_health_reads.py`
    and `tests/scripts/test_health_reads_gate.py`."""

    async def bound(executor):
        return None

    monkeypatch.setattr(health_reads, "bound", bound)


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def app(engine):
    app = create_app(engine=engine)
    # Never a real sender in a route test, whatever the shell exports.
    app.state.email = None
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def signed_in(app):
    """A resolved principal, bypassing the session lookup."""
    app.dependency_overrides[current_principal] = lambda: PRINCIPAL
    yield PRINCIPAL
    app.dependency_overrides.clear()


@pytest.fixture
def app_lines():
    """Every line the app logger emits at INFO or above, as its message. The
    logger does not propagate (`src/utils/logger.py`), so the handler sits on
    it, held at INFO whatever `LOG_LEVEL` this run has (CI sets DEBUG)."""
    from src.utils.logger import logger as app_logger

    lines: list[str] = []

    class _Grab(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = _Grab(level=logging.INFO)
    previous = app_logger.level
    app_logger.setLevel(logging.INFO)
    app_logger.addHandler(handler)
    try:
        yield lines
    finally:
        app_logger.removeHandler(handler)
        app_logger.setLevel(previous)


@pytest.fixture
def google_configured(monkeypatch):
    """Provider callbacks and sign-in results land on the web relay."""
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", CLIENT_ID, raising=False)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "sec", raising=False)
    monkeypatch.setattr(settings, "WEB_APP_URL", FRONT, raising=False)


@pytest.fixture
def tenant(monkeypatch, engine):
    """The tenant seam: the unit of work yields the fake session and the gate
    records what it was asked. ``tenant.refuse`` makes the gate raise."""
    asked = []

    class Seam(list):
        refuse = None

    log = Seam()

    @asynccontextmanager
    async def open_tenant(request, workspace_id, principal):
        log.append(("uow", workspace_id, principal.user_id))
        yield engine.session

    async def gate(session, workspace_id, user_id, minimum_role="member"):
        log.append(("gate", workspace_id, user_id, minimum_role))
        if log.refuse is not None:
            raise log.refuse
        return "owner"

    monkeypatch.setattr(principal, "open_tenant", open_tenant)
    monkeypatch.setattr(tenant_resolution, "authorize_member", gate)
    del asked
    return log


# --- the real app, for the gates ---------------------------------------------


@asynccontextmanager
async def api_client(dsn: str, *, email=None):
    """The real app over a fresh NullPool engine on *dsn*, as an ASGI client;
    the engine is disposed with the client. Yields (client, engine). The
    real-database gates' driver — route unit tests use `client` above.
    *email* is the invitation email's sender: None (nothing sends, whatever
    the shell exports) unless a gate hands it a recording one."""
    engine = create_async_engine(asyncpg_url(dsn), poolclass=NullPool)
    try:
        app = create_app(engine=engine)
        app.state.email = email
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=API) as client:
            yield client, engine
    finally:
        await engine.dispose()


async def sign_in(
    client: httpx.AsyncClient, monkeypatch, *, sub: str, email: str
) -> dict:
    """Drive the real sign-in with only the provider stubbed, assert it lands
    on `/welcome`, and return the bearer header for the new session. Sign-up
    is open here: the gate in front of a new user is `test_signup_gate.py`'s."""
    monkeypatch.setattr(settings, "TARGET_SIGNUP_OPEN", True, raising=False)
    start = await client.get("/auth/google", follow_redirects=False)
    assert start.status_code == 302, start.text
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    nonce = cookie_value(start, auth.NONCE_COOKIE)

    async def exchange_code(client_, **kw):
        return unsigned_id_token(state, sub=sub, email=email, name=sub)

    monkeypatch.setattr(google_oidc, "exchange_code", exchange_code)
    done = await client.get(
        f"/auth/google/callback?state={state}&code=c0de",
        headers={"Cookie": f"{auth.NONCE_COOKIE}={nonce}"},
        follow_redirects=False,
    )
    assert done.status_code == 302, done.text
    assert done.headers["location"] == f"{FRONT}/welcome", done.headers["location"]
    return {"Authorization": f"Bearer {cookie_value(done, COOKIE)}"}


async def owned_workspace(
    client: httpx.AsyncClient, monkeypatch, *, tag: str
) -> tuple[dict, str, str]:
    """A signed-in owner, Google name ``sub-{tag}``, with a workspace of their
    own, all through the real routes. Returns
    ``(headers, owner_id, workspace_id)``."""
    owner = await sign_in(
        client, monkeypatch, sub=f"sub-{tag}", email=f"{tag}@example.test"
    )
    me = await client.get("/api/v1/me", headers=owner)
    assert me.status_code == 200, me.text
    created = await client.post(
        "/api/v1/workspaces",
        json={"name": tag, "tz": "America/New_York"},
        headers={**owner, "Idempotency-Key": f"create-{tag}"},
    )
    assert created.status_code == 201, created.text
    return owner, me.json()["user"]["id"], created.json()["workspace_id"]


async def publishing_workspace(
    client: httpx.AsyncClient, monkeypatch, *, tag: str
) -> tuple[dict, str, str]:
    """`owned_workspace`, publishing through the API (so `approve` is not
    refused as `manual_mode`)."""
    owner, owner_id, ws = await owned_workspace(client, monkeypatch, tag=tag)
    flipped = await client.post(
        f"/api/v1/workspaces/{ws}/commands/settings_change",
        json={"settings": {"api_publishing_enabled": True}},
        headers={**owner, "Idempotency-Key": f"settings-{tag}"},
    )
    assert flipped.status_code == 200, flipped.text
    return owner, owner_id, ws


def api_routes(app: ASGIApp) -> list:
    """Every API route *app* serves, each with its whole path. `app.routes`
    holds the routers the app includes, not their routes, so the walk goes into
    them. No route at all fails here: a loop over none checks nothing."""
    from fastapi.routing import APIRoute, iter_route_contexts

    routes = [
        route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
    ]
    assert routes, "no API route to walk"
    return routes

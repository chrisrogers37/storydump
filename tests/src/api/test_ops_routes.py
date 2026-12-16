"""The `/ops` read routes: one file the security review reads. Each route
opens the tenant's unit of work under the principal, calls one view, and
answers in `vocabulary.envelope`; the views themselves are proven against the
replayed schema by the gate.
"""

from __future__ import annotations

import datetime as dt
from contextlib import asynccontextmanager

import pytest
from asyncpg.exceptions import CannotConnectNowError, TooManyConnectionsError
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError, ProgrammingError, TimeoutError as PoolTimeout

from src.api.principal import COOKIE, TOKEN_ROUTES, current_principal
from src.api.routes import ops as ops_routes
from src.config.settings import settings
from src.services.target import backpressure, ops_views
from tests.src.api.conftest import INTENT, PRINCIPAL, WS
from tests.src.api.test_token_principal import PERSON_TOKEN, SERVICE_TOKEN

OTHER_WS = "55555555-5555-4555-8555-555555555555"


@pytest.fixture
def failed_auth_checkout(engine, monkeypatch):
    """Keep both real auth dependencies and fail the engine's first checkout."""

    def install(error):
        checkouts = []

        @asynccontextmanager
        async def begin():
            checkouts.append("begin")
            if len(checkouts) == 1:
                raise error
            yield engine.session

        monkeypatch.setattr(engine, "begin", begin)
        return checkouts

    return install


@pytest.fixture
def as_principal(app):
    def install(principal):
        app.dependency_overrides[current_principal] = lambda: principal
        return principal

    yield install
    app.dependency_overrides.clear()


@pytest.fixture
def views(monkeypatch):
    """Every view answers a recording stub."""
    calls = []

    def make(name):
        async def view(session, **kw):
            calls.append((name, kw))
            return [{"workspace_id": kw.get("workspace_id"), "view": name}]

        return view

    for name in ("story", "cards", "floating", "account", "jobs", "outbox", "burst"):
        monkeypatch.setattr(ops_views, name, make(name))

    async def posture(conn):
        calls.append(("posture", {}))
        return {
            "ledger": "absent",
            "migrations": [],
            "role": {},
            "rls": [],
            "doors": [],
        }

    monkeypatch.setattr(ops_views, "posture", posture)
    return calls


class TestTheAllowlist:
    def test_every_ops_route_is_admitted_to_tokens(self, app):
        from fastapi.routing import APIRoute

        ops = {
            (m, r.path)
            for r in app.routes
            if isinstance(r, APIRoute) and r.path.startswith("/api/v1/ops/")
            for m in r.methods - {"HEAD", "OPTIONS"}
        }
        assert ops, "no /ops routes registered"
        assert ops <= TOKEN_ROUTES
        assert {route for route in ops if route[0] != "GET"} == {
            ("POST", "/api/v1/ops/enrollment"),
        }


class TestTheEnvelope:
    @pytest.mark.parametrize(
        "path, view, kw",
        [
            (f"story/{INTENT}", "story", {"workspace_id": WS, "intent_id": INTENT}),
            (f"cards/{INTENT}", "cards", {"workspace_id": WS, "intent_id": INTENT}),
            ("floating", "floating", {"workspace_id": WS, "limit": 100}),
            (
                "account/@example.brand",
                "account",
                {"workspace_id": WS, "key": "@example.brand"},
            ),
        ],
    )
    def test_a_member_gets_one_workspaces_rows(
        self, client, as_principal, tenant, views, path, view, kw
    ):
        as_principal(PERSON_TOKEN)
        resp = client.get(f"/api/v1/ops/workspaces/{WS}/{path}")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "v": 1,
            "kind": view,
            "data": {"workspace_id": WS, "rows": [{"workspace_id": WS, "view": view}]},
            "error": None,
        }
        assert views == [(view, kw)]
        assert ("gate", WS, PRINCIPAL.user_id, "member") in tenant

    @pytest.mark.parametrize("view", ["jobs", "outbox", "burst"])
    def test_the_window_defaults_to_three_hours(
        self, client, as_principal, tenant, views, view
    ):
        as_principal(PERSON_TOKEN)
        before = dt.datetime.now(dt.timezone.utc)
        resp = client.get(f"/api/v1/ops/workspaces/{WS}/{view}")
        assert resp.status_code == 200, resp.text
        ((name, kw),) = views
        assert name == view
        assert (
            dt.timedelta(hours=2, minutes=59)
            <= before - kw["since"]
            <= dt.timedelta(hours=3, seconds=5)
        )

    def test_the_window_accepts_a_relative_or_absolute_since(
        self, client, as_principal, tenant, views
    ):
        as_principal(PERSON_TOKEN)
        absolute = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).replace(
            microsecond=0
        )
        relative_response = client.get(f"/api/v1/ops/workspaces/{WS}/jobs?since=72h")
        absolute_response = client.get(
            f"/api/v1/ops/workspaces/{WS}/jobs", params={"since": absolute.isoformat()}
        )
        assert relative_response.status_code == absolute_response.status_code == 200
        (_, a), (_, b) = views
        assert dt.datetime.now(dt.timezone.utc) - a["since"] >= dt.timedelta(hours=71)
        assert b["since"] == absolute

    def test_a_bad_window_is_422(self, client, as_principal, tenant, views):
        as_principal(PERSON_TOKEN)
        resp = client.get(f"/api/v1/ops/workspaces/{WS}/jobs?since=yesterday")
        assert resp.status_code == 422
        assert views == []

    def test_floating_clamps_its_limit(self, client, as_principal, tenant, views):
        as_principal(PERSON_TOKEN)
        assert (
            client.get(f"/api/v1/ops/workspaces/{WS}/floating?limit=5000").status_code
            == 422
        )
        assert views == []

    def test_a_service_identity_reads_its_own_workspace_without_a_membership(
        self, client, as_principal, tenant, views
    ):
        as_principal(SERVICE_TOKEN)
        resp = client.get(f"/api/v1/ops/workspaces/{WS}/floating")
        assert resp.status_code == 200, resp.text
        assert not any(entry[0] == "gate" for entry in tenant)
        assert ("uow", WS, None) in tenant
        elsewhere = client.get(f"/api/v1/ops/workspaces/{OTHER_WS}/floating")
        assert elsewhere.status_code == 403
        assert elsewhere.json()["reason"] == "wrong_workspace"

    def test_posture_is_not_tenant_data(
        self, client, as_principal, views, engine, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPS_USER_IDS", PRINCIPAL.user_id)
        as_principal(PERSON_TOKEN)
        resp = client.get("/api/v1/ops/posture")
        assert resp.status_code == 200, resp.text
        assert resp.json()["kind"] == "posture"
        assert resp.json()["data"]["ledger"] == "absent"
        assert views == [("posture", {})]

    @pytest.mark.parametrize("who", [PERSON_TOKEN, SERVICE_TOKEN])
    def test_posture_is_the_operators_alone(self, client, as_principal, views, who):
        as_principal(who)
        resp = client.get("/api/v1/ops/posture")
        assert (resp.status_code, resp.json()["reason"]) == (403, "not_ops")
        assert views == []

    def test_a_session_is_admitted_too(self, client, signed_in, tenant, views):
        resp = client.get(f"/api/v1/ops/workspaces/{WS}/floating")
        assert resp.status_code == 200


class TestTheOperatingDetails:
    """`/ops/health` carries the operating details: usage counts, the database
    login, the pool and the bot's webhook. Only the people `OPS_USER_IDS` names
    may read it."""

    @pytest.fixture
    def operators(self, monkeypatch):
        def name(value):
            monkeypatch.setattr(settings, "OPS_USER_IDS", value)

        return name

    @pytest.fixture
    def queue(self, monkeypatch):
        """The queue's read, stubbed: what it was asked, and its answer."""
        asked = {}

        async def snapshot(executor, **kwargs):
            asked.update(kwargs)
            return {"outbox_pending": 4}

        monkeypatch.setattr(backpressure, "snapshot", snapshot)
        return asked

    def test_an_operator_reads_the_details(
        self, client, as_principal, operators, queue
    ):
        operators(f" {PRINCIPAL.user_id.upper()} , someone-else")
        as_principal(PERSON_TOKEN)
        resp = client.get("/api/v1/ops/health")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert "kind" not in body, "bare, not the envelope: the CLI judges it so"
        assert body["status"] == "ok"
        assert {"version", "db_role", "pool", "taps", "webhook"} <= set(body)
        # the queue's backpressure, moved here from public /health/scheduling
        assert body["backpressure"] == {"outbox_pending": 4}
        assert not queue.get("identify"), queue

    def test_a_session_operator_reads_them_too(
        self, client, signed_in, operators, queue
    ):
        operators(PRINCIPAL.user_id)
        resp = client.get("/api/v1/ops/health")
        assert resp.status_code == 200
        assert resp.json()["backpressure"] == {"outbox_pending": 4}

    @pytest.mark.parametrize("configured", ["", "33333333-3333-3333-3333-333333333333"])
    def test_anyone_else_is_refused_with_the_reason(
        self, client, as_principal, operators, configured
    ):
        operators(configured)
        as_principal(PERSON_TOKEN)
        resp = client.get("/api/v1/ops/health")
        assert resp.status_code == 403
        assert resp.json()["reason"] == "not_ops"
        assert "taps" not in resp.text
        assert "outbox_pending" not in resp.text

    def test_a_service_identity_has_no_person_and_is_refused(
        self, client, as_principal, operators
    ):
        operators(PRINCIPAL.user_id)
        as_principal(SERVICE_TOKEN)
        assert client.get("/api/v1/ops/health").json()["reason"] == "not_ops"

    def test_without_a_principal_it_is_401(self, client):
        assert client.get("/api/v1/ops/health").status_code == 401


class TestSinceParsing:
    @pytest.mark.parametrize(
        "value, delta",
        [
            ("3h", dt.timedelta(hours=3)),
            ("45m", dt.timedelta(minutes=45)),
            ("2d", dt.timedelta(days=2)),
        ],
    )
    def test_relative(self, value, delta):
        now = dt.datetime(2026, 9, 15, 12, 0, tzinfo=dt.timezone.utc)
        assert ops_routes.parse_since(value, now=now) == now - delta

    def test_absolute_utc_offset_and_naive_as_utc(self):
        now = dt.datetime(2026, 9, 16, 12, 0, tzinfo=dt.timezone.utc)
        want = dt.datetime(2026, 9, 15, 14, 50, tzinfo=dt.timezone.utc)
        assert ops_routes.parse_since("2026-09-15T14:50:00Z", now=now) == want
        assert ops_routes.parse_since("2026-09-15T10:50:00-04:00", now=now) == want
        assert ops_routes.parse_since("2026-09-15T14:50:00", now=now) == want

    @pytest.mark.parametrize(
        "value",
        [
            "yesterday",
            "3",
            "h",
            "-3h",
            "",
            "99999999999d",  # more digits than the grammar admits
            "999999d",  # an overflow in the arithmetic, and past the cap
            "31d",  # past the cap
            "0001-01-01T00:00:00+14:00",  # out of range under astimezone
            "9999-12-31T23:59:59-05:00",  # the future, and out of range
        ],
    )
    def test_anything_else_is_refused(self, value):
        now = dt.datetime(2026, 9, 16, 12, 0, tzinfo=dt.timezone.utc)
        with pytest.raises(ValueError):
            ops_routes.parse_since(value, now=now)

    def test_the_cap_and_the_future_are_refused_by_name(self):
        now = dt.datetime(2026, 9, 16, 12, 0, tzinfo=dt.timezone.utc)
        with pytest.raises(ValueError, match="at most 30 days"):
            ops_routes.parse_since("2026-08-01T00:00:00Z", now=now)
        with pytest.raises(ValueError, match="future"):
            ops_routes.parse_since("2026-09-17T00:00:00Z", now=now)
        assert ops_routes.parse_since("30d", now=now) == now - dt.timedelta(days=30)

    def test_an_overflowing_window_is_422_not_500(
        self, client, as_principal, tenant, views
    ):
        as_principal(PERSON_TOKEN)
        for value in ("999999d", "0001-01-01T00:00:00+14:00"):
            resp = client.get(f"/api/v1/ops/workspaces/{WS}/jobs?since={value}")
            assert resp.status_code == 422, value
        assert views == []


class TestEnrollmentPolicy:
    path = "/api/v1/ops/enrollment"

    @pytest.fixture
    def policy(self, monkeypatch, engine):
        data = {
            "mode": "managed",
            "revision": 7,
            "wave": "synthetic-wave",
            "limit": 2,
            "remaining": 1,
            "closes_at": None,
            "admission_state": "open",
            "can_resume": False,
        }
        calls = []

        async def read(_conn):
            return data

        async def change(_conn, *, actor, role, fields):
            calls.append((actor, role, fields))
            return {"error": "enrollment_stale"}

        monkeypatch.setattr(ops_routes.enrollment, "read", read)
        monkeypatch.setattr(ops_routes.enrollment, "change", change)
        return data, calls

    @pytest.fixture
    def request_fields(self):
        return {
            "action": "pause",
            "reason": "incident",
            "expected_revision": 7,
            "request_key": "00000000-0000-4000-8000-000000000001",
        }

    def test_members_and_service_tokens_cannot_read_or_change(
        self, client, as_principal, policy, request_fields
    ):
        for principal in (PERSON_TOKEN, SERVICE_TOKEN):
            as_principal(principal)
            assert client.get(self.path).status_code == 403
            assert client.post(self.path, json=request_fields).status_code == 403
        assert policy[1] == []

    def test_unconfigured_writer_preserves_compatibility_admissions(
        self, client, as_principal, policy, request_fields, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPS_USER_IDS", PRINCIPAL.user_id)
        monkeypatch.setattr(settings, "ENROLLMENT_OWNER_USER_ID", "")
        as_principal(PERSON_TOKEN)
        policy[0]["mode"] = "compatibility"
        response = client.get(self.path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["actions"] == []
        assert response.json()["can_admit"] is True
        assert client.post(self.path, json=request_fields).status_code == 403
        assert policy[1] == []

    def test_readonly_operator_token_cannot_write_even_for_owner(
        self, client, as_principal, policy, request_fields, monkeypatch
    ):
        from dataclasses import replace

        monkeypatch.setattr(settings, "OPS_USER_IDS", PRINCIPAL.user_id)
        monkeypatch.setattr(settings, "ENROLLMENT_OWNER_USER_ID", PRINCIPAL.user_id)
        as_principal(replace(PERSON_TOKEN, token_role="readonly"))
        assert client.get(self.path).json()["actions"] == []
        assert client.get(self.path).json()["can_admit"] is False
        assert client.post(self.path, json=request_fields).status_code == 403
        assert policy[1] == []

    def test_responder_can_only_pause_and_receives_stale_conflict(
        self, client, as_principal, policy, request_fields, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPS_USER_IDS", f"{OTHER_WS},{PRINCIPAL.user_id}")
        monkeypatch.setattr(settings, "ENROLLMENT_OWNER_USER_ID", OTHER_WS)
        monkeypatch.setattr(settings, "ENROLLMENT_PAUSE_USER_IDS", PRINCIPAL.user_id)
        as_principal(PERSON_TOKEN)
        snapshot = client.get(self.path).json()
        assert snapshot["actions"] == ["pause"]
        assert snapshot["can_admit"] is False
        assert (
            client.post(
                self.path, json=request_fields | {"action": "resume"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                self.path, json=request_fields | {"expected_revision": True}
            ).status_code
            == 400
        )
        response = client.post(self.path, json=request_fields)
        assert response.status_code == 409
        assert response.json()["reason"] == "enrollment_stale"
        assert [
            (actor, role, fields["revision"]) for actor, role, fields in policy[1]
        ] == [
            (PRINCIPAL.user_id, "responder", 7),
        ]

    def test_public_view_exposes_no_wave_capacity_or_actions(self, client, policy):
        response = client.get("/public/enrollment")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "mode": "managed",
            "revision": 7,
            "available": False,
            "waitlist_available": True,
        }

    def test_missing_policy_holds_public_offer_and_keeps_waitlist(
        self, client, engine, monkeypatch
    ):
        async def missing(_conn):
            return None

        monkeypatch.setattr(ops_routes.enrollment, "read", missing)
        response = client.get("/public/enrollment")
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "mode": "unavailable",
            "revision": None,
            "available": False,
            "waitlist_available": True,
        }

    @pytest.mark.parametrize(
        "failure",
        [OSError, TimeoutError, CannotConnectNowError, TooManyConnectionsError],
    )
    def test_connection_failure_holds_enrollment_without_caching(
        self, client, engine, as_principal, request_fields, failure, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPS_USER_IDS", PRINCIPAL.user_id)
        monkeypatch.setattr(settings, "ENROLLMENT_OWNER_USER_ID", PRINCIPAL.user_id)
        as_principal(PERSON_TOKEN)

        def unavailable():
            raise failure("synthetic connection failure")

        monkeypatch.setattr(engine, "connect", unavailable)
        monkeypatch.setattr(engine, "begin", unavailable)
        public = client.get("/public/enrollment")
        assert public.status_code == 503
        assert public.headers["cache-control"] == "no-store"
        assert public.json() == {
            "mode": "unavailable",
            "revision": None,
            "available": False,
            "waitlist_available": True,
        }

        for response in (
            client.get(self.path),
            client.post(self.path, json=request_fields),
        ):
            assert response.status_code == 503
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["reason"] == "enrollment_unavailable"
            assert "synthetic connection failure" not in response.text

    @pytest.mark.parametrize("method", ["GET", "POST"])
    @pytest.mark.parametrize(
        ("credential", "failure"),
        [
            ("session", ConnectionRefusedError("synthetic DB connection refusal")),
            ("token", TimeoutError("synthetic DB connection timeout")),
            ("token", PoolTimeout("synthetic pool checkout timeout")),
            ("session", CannotConnectNowError("synthetic database startup")),
            ("token", DBAPIError(None, None, OSError("synthetic transport error"))),
            (
                "session",
                DBAPIError(
                    None,
                    None,
                    Exception("synthetic disconnect"),
                    connection_invalidated=True,
                ),
            ),
        ],
    )
    def test_first_auth_checkout_failure_returns_named_uncached_503(
        self, app, failed_auth_checkout, request_fields, method, credential, failure
    ):
        checkouts = failed_auth_checkout(failure)
        client = TestClient(app, raise_server_exceptions=False)
        if credential == "session":
            client.cookies.set(COOKIE, "synthetic-owner-session")
            headers = {"Origin": str(client.base_url).rstrip("/")}
        else:
            headers = {"Authorization": "Bearer sdt_synthetic-owner-token"}

        response = client.request(
            method, self.path, json=request_fields, headers=headers
        )
        assert checkouts == ["begin"]
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "reason": "enrollment_unavailable",
            "detail": "the enrollment policy could not be confirmed",
        }

    @pytest.mark.parametrize("method", ["GET", "POST"])
    def test_auth_with_no_database_configured_has_the_same_unavailable_answer(
        self, app, client, request_fields, method
    ):
        app.state.engine = None
        response = client.request(
            method,
            self.path,
            json=request_fields,
            headers={"Authorization": "Bearer sdt_synthetic-owner-token"},
        )
        assert (response.status_code, response.json()["reason"]) == (
            503,
            "enrollment_unavailable",
        )
        assert response.headers["cache-control"] == "no-store"

    def test_auth_guard_short_circuits_before_checkout(
        self, client, failed_auth_checkout, request_fields
    ):
        checkouts = failed_auth_checkout(ConnectionRefusedError())
        assert client.get(self.path).status_code == 401
        client.cookies.set(COOKIE, "synthetic-owner-session")
        response = client.post(
            self.path,
            json=request_fields,
            headers={"Origin": "https://other.example.test"},
        )
        assert (response.status_code, response.json()["reason"]) == (403, "cross_site")
        assert checkouts == []

    @pytest.mark.parametrize(
        ("path", "failure"),
        [
            ("/api/v1/ops/waitlist", ConnectionRefusedError()),
            (
                "/api/v1/ops/enrollment",
                ProgrammingError(
                    None, None, Exception("synthetic non-connectivity error")
                ),
            ),
        ],
    )
    def test_other_routes_and_non_connection_failures_keep_original_handling(
        self, app, failed_auth_checkout, path, failure
    ):
        checkouts = failed_auth_checkout(failure)
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get(
            path, headers={"Authorization": "Bearer sdt_synthetic-owner-token"}
        )
        assert checkouts == ["begin"]
        assert response.status_code == 500
        assert "enrollment_unavailable" not in response.text

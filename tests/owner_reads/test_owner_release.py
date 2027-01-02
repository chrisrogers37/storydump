"""Production selection is private, persistent and bound to the serving API."""

from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from starlette.testclient import TestClient

from src.api import owner_release
from src.api.app import create_app
from src.api.routes.owner_oauth import CONNECTIONS, DISCOVERY
from src.config.release import COMMIT_VAR
from src.services.target import owner_connections, owner_reads, vocabulary
from src.services.target.owner_oauth import Issuer, IssuerProfile, OAuthError
from tests.owner_reads.fixture import NOW, enrollment_record


@pytest.fixture
def selected():
    member, workspace = str(uuid4()), str(uuid4())
    env, record = enrollment_record(member, workspace, int(NOW.timestamp()))
    env["OWNER_READ_SELECTION"] = record
    return env, member, workspace


@pytest.mark.parametrize("client", ["storydump-workspace-cli", "storydump-codex"])
def test_exact_pair_and_persistent_generation(selected, client):
    env, member, workspace = selected
    enrollment = owner_release.selection(env)
    assert enrollment.opens == NOW
    assert enrollment.issue_until is enrollment.read_until is None
    assert env["OWNER_READ_SELECTION"].split(":")[-1] not in repr(enrollment.seats)

    def allowed(at, issuing=True, user=member, ws=workspace, app=client, created=NOW):
        return enrollment.permits(
            user, ws, app, created_at=created, now=at, issuing=issuing
        )

    assert allowed(NOW)
    assert not allowed(NOW, created=NOW - timedelta(seconds=1))
    assert not allowed(NOW, user=workspace, ws=member)
    assert not allowed(NOW, user=str(uuid4()))
    assert not allowed(NOW, ws=str(uuid4()))
    assert not allowed(NOW, ws=workspace.replace("-", ""))
    assert not allowed(NOW, app="storydump-claude")
    later = NOW + timedelta(days=365)
    assert allowed(later) and allowed(later, issuing=False)
    env[COMMIT_VAR] = "b" * 40
    assert owner_release.selection(env) == enrollment


@pytest.mark.parametrize("key", ["RAILWAY_ENVIRONMENT_ID", "RAILWAY_SERVICE_ID"])
def test_no_fallback_for_missing_or_different_deployment(selected, monkeypatch, key):
    env, _, _ = selected
    messages = []
    monkeypatch.setattr(owner_release.logger, "warning", messages.append)
    monkeypatch.setenv(key, env.pop(key))
    assert not owner_release.selection(env).seats
    env[key] = str(uuid4())
    assert not owner_release.selection(env).seats
    assert (
        messages
        == ["Workspace selection unavailable. Only connection management is active."]
        * 2
    )


@pytest.mark.parametrize(
    "index, value",
    [
        (0, "sd1"),
        (0, "sd4"),
        (0, "sd5"),
        (0, "sd6"),
        (1, "g" * 36),
        (2, "-" * 36),
        (1, "0" * 36),
        (3, "0000000000"),
        (3, "1" * 11),
        (4, "G" * 64),
        (4, "0" * 63),
        (4, "0" * 4096),
    ],
)
def test_invalid_private_record_preserves_management(selected, index, value):
    env, _, _ = selected
    parts = env["OWNER_READ_SELECTION"].split(":")
    parts[index] = value
    env["OWNER_READ_SELECTION"] = ":".join(parts)
    assert not owner_release.selection(env).seats


def test_digest_cannot_move_to_another_generation(selected):
    env, member, workspace = selected
    parts = env["OWNER_READ_SELECTION"].split(":")
    parts[3] = str(int(parts[3]) + 1)
    env["OWNER_READ_SELECTION"] = ":".join(parts)
    enrollment = owner_release.selection(env)
    assert not enrollment.permits(
        member,
        workspace,
        "storydump-codex",
        created_at=enrollment.opens,
        now=enrollment.opens,
        issuing=True,
    )


def test_catalog_drift_keeps_only_management(selected, monkeypatch):
    env, _, _ = selected
    catalog = (*owner_reads.CATALOG, replace(owner_reads.CATALOG[0], name="new"))
    monkeypatch.setattr(owner_reads, "CATALOG", catalog)
    monkeypatch.setattr(owner_reads, "BY_NAME", {op.name: op for op in catalog})
    assert not owner_release.selection(env).seats


def test_same_name_nested_output_drift_blocks_enrollment(selected, monkeypatch):
    class WiderStory(owner_reads.Story):
        extra_info: str

    class WiderPage(owner_reads.Planned):
        stories: list[WiderStory]

    catalog = tuple(
        replace(op, output=WiderPage) if op.name == "planned_stories" else op
        for op in owner_reads.CATALOG
    )
    monkeypatch.setattr(owner_reads, "CATALOG", catalog)
    monkeypatch.setattr(owner_reads, "BY_NAME", {op.name: op for op in catalog})
    assert not owner_release.selection(selected[0]).seats


def test_only_selected_production_api_installs_reads(monkeypatch):
    class NoDatabase:
        connect = None

    env, record = enrollment_record(uuid4(), uuid4(), int(NOW.timestamp()))
    env.update(RAILWAY_ENVIRONMENT_NAME="production", OWNER_TRIAL=record)
    monkeypatch.setenv("OWNER_TRIAL", record)

    def check(*, reads, management):
        app = create_app(engine=NoDatabase(), env=env)
        # Exercise the ASGI router without entering the production lifespan.
        with closing(TestClient(app, base_url=vocabulary.API_URL)) as client:
            assert client.get(DISCOVERY).status_code == (200 if reads else 404)
            for resource in ("/owner", "/mcp"):
                assert client.post(resource).status_code == (401 if reads else 404)
            if not reads:
                assert client.get("/oauth/authorize").status_code == 404
                assert client.post("/oauth/token").status_code == 404
            for suffix in ("", "/profile", "/revoke", "/stop", "/stop-status"):
                send = client.get if suffix in ("", "/profile") else client.post
                assert send(CONNECTIONS + suffix).status_code == (
                    401 if management else 404
                )

    monkeypatch.setenv("OWNER_READ_SELECTION", record)
    check(reads=False, management=True)
    env["OWNER_READ_SELECTION"] = record
    check(reads=True, management=True)
    env["RAILWAY_ENVIRONMENT_NAME"] = "development"
    check(reads=False, management=False)
    env["RAILWAY_ENVIRONMENT_NAME"] = "production"
    for selection in ("management", "invalid", b""):
        env["OWNER_READ_SELECTION"] = selection
        check(reads=False, management=True)


@pytest.fixture
def sd3(selected):
    env, member, workspace = selected
    sd3 = dict(env)
    _, sd3["OWNER_READ_SELECTION"] = enrollment_record(
        member,
        workspace,
        int(NOW.timestamp()),
        contract="sd3",
        environment=env["RAILWAY_ENVIRONMENT_ID"],
        service=env["RAILWAY_SERVICE_ID"],
    )
    return sd3


def test_sd3_has_an_independent_catalog_and_selection(selected, sd3, monkeypatch):
    env, member, workspace = selected
    seat = member, workspace, "storydump-codex"
    enrollment = owner_release.selection(sd3)
    assert enrollment.contracts == ("sd3", "sd4", "sd5", "sd6")
    assert owner_release.selection(env).contracts == ("sd2",)
    assert seat in enrollment.seats
    assert owner_release.selection(env).contract == "sd2"
    copied = dict(
        env, OWNER_READ_SELECTION=env["OWNER_READ_SELECTION"].replace("sd2:", "sd3:")
    )
    assert seat not in owner_release.selection(copied).seats

    # Drift in the extended catalog closes sd3 without disturbing sd2.
    catalog = (
        *owner_reads.PLANNING_CATALOG[:-1],
        replace(owner_reads.PLANNING_CATALOG[-1], description="changed"),
    )
    monkeypatch.setattr(owner_reads, "PLANNING_CATALOG", catalog)
    monkeypatch.setattr(
        owner_reads, "PLANNING_BY_NAME", {op.name: op for op in catalog}
    )
    assert not owner_release.selection(sd3).seats
    assert seat in owner_release.selection(env).seats


@pytest.mark.parametrize(
    "disabled,expected",
    [
        ((), ("sd3", "sd4", "sd5", "sd6")),
        (("sd4",), ("sd3", "sd5", "sd6")),
        (("sd5",), ("sd3", "sd4", "sd6")),
        (("sd6",), ("sd3", "sd4", "sd5")),
        (("sd4", "sd5"), ("sd3", "sd6")),
        (("sd4", "sd6"), ("sd3", "sd5")),
        (("sd5", "sd6"), ("sd3", "sd4")),
        (("sd4", "sd5", "sd6"), ("sd3",)),
    ],
)
def test_only_exact_pinned_consent_is_offered(sd3, monkeypatch, disabled, expected):
    for version in disabled:
        monkeypatch.setitem(owner_release._CONTRACTS, version, "0" * 64)
    enrollment = owner_release.selection(sd3)
    assert enrollment.contracts == expected
    profile = IssuerProfile.hosted(enrollment)
    access = owner_connections.PostgresAccess(
        None, clients=profile.read_clients, enrollment=enrollment
    )
    issuer = Issuer(access, profile)
    planning = {"stories:planned", "workspace:status"}
    readiness = {"workspace:readiness"}
    base = owner_reads.MANAGEMENT_BASE
    for registration in profile.clients:
        client = registration.client(profile.origin)
        assert profile.initial_scopes(client.audience) == planning
        assert set(access.registrations(client.client_id).values()) == set(expected)
        for scopes, contract in (
            (planning, "sd3"),
            (readiness, "sd4"),
            (planning | readiness, "sd4"),
            ({"workspace:settings"}, "sd5"),
            ({"stories:history"}, "sd5"),
            ({"workspace:insights"}, "sd5"),
            ({"workspace:controls"}, "sd5"),
            ({"stories:history", "stories:media"}, "sd5"),
            ({"stories:media"}, None),
            ({"workspace:readiness", "stories:media"}, None),
            (base | {"settings:change", "stories:media"}, "sd6"),
            (planning | readiness | {"stories:history"}, "sd5"),
            ({"workspace:settings", "unknown"}, None),
            (base | {"settings:change"}, "sd6"),
            (
                base | {"stories:reschedule", "publishing:control", "changes:confirm"},
                "sd6",
            ),
            (base | {"publishing:control"}, None),
            (planning | {"changes:review", "settings:change"}, None),
            (base - {"changes:review"} | {"settings:change"}, None),
        ):
            params = {
                "response_type": "code",
                "client_id": client.client_id,
                "resource": client.resource,
                "redirect_uri": "http://127.0.0.1:12345/callback",
                "scope": " ".join(sorted(scopes)),
                "state": "fixture",
                "code_challenge_method": "S256",
                "code_challenge": "A" * 43,
            }
            if contract in expected:
                assert access.review_contract(client, scopes) == contract
                assert issuer.authorize(params).startswith(profile.web_origin + "/")
            else:
                assert access.review_contract(client, scopes) is None
                with pytest.raises(OAuthError, match="invalid_scope"):
                    issuer.authorize(params)


@pytest.mark.parametrize(
    "lookup,name,expected",
    [
        ("READINESS_BY_NAME", "source_summary", ("sd3", "sd5", "sd6")),
        ("INSPECTION_BY_NAME", "source_summary", ("sd3", "sd4", "sd6")),
        ("INSPECTION_BY_NAME", "story_history", ("sd3", "sd4", "sd6")),
        ("MANAGEMENT_BY_NAME", "apply_change", ("sd3", "sd4", "sd5")),
    ],
)
def test_only_the_drifted_lookup_closes(sd3, monkeypatch, lookup, name, expected):
    monkeypatch.setitem(getattr(owner_reads, lookup), name, owner_reads.CATALOG[0])
    assert owner_release.selection(sd3).contracts == expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("source_summary", ("sd3",)),
        ("workspace_settings", ("sd3", "sd4")),
        ("story_history", ("sd3", "sd4")),
    ],
)
def test_reader_drift_closes_every_affected_pin(sd3, monkeypatch, name, expected):
    # Both lookup and tuple still agree, and the public schema is identical.
    for prefix in ("READINESS", "INSPECTION", "MANAGEMENT"):
        catalog = tuple(
            replace(op, read=owner_reads._status) if op.name == name else op
            for op in getattr(owner_reads, prefix + "_CATALOG")
        )
        monkeypatch.setattr(owner_reads, prefix + "_CATALOG", catalog)
        monkeypatch.setattr(
            owner_reads, prefix + "_BY_NAME", {op.name: op for op in catalog}
        )
    assert owner_release.selection(sd3).contracts == expected


@pytest.mark.asyncio
async def test_history_alone_requires_active_audit_row_security(monkeypatch):
    class InactiveAudit:
        async def execute(self, statement):
            assert str(statement) == "SET TRANSACTION READ ONLY"

        async def scalar(self, statement):
            assert str(statement) == "SELECT row_security_active('public.audit_events')"
            return False

    @asynccontextmanager
    async def tenant(actor, workspace_id, *, snapshot):
        assert snapshot
        yield InactiveAudit()

    access = owner_connections.PostgresAccess(None, clients=frozenset())
    monkeypatch.setattr(access, "_tenant", tenant)
    grant = SimpleNamespace(
        session_id="session",
        user_id="member",
        workspace_id="workspace",
        contract="sd5",
        scopes=frozenset({"stories:history"}),
    )
    with pytest.raises(PermissionError, match="restricted ingress"):
        async with access.tenant(grant):
            pytest.fail("A history query must never run without audit row security")


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["mcp", "cli"])
@pytest.mark.parametrize("fault,status", [("drop", 503), ("withdraw", 401)])
async def test_committed_change_withheld_on_delivery_failure(
    monkeypatch, audience, fault, status
):
    from src.api.routes import owner_reads as routes

    grant = SimpleNamespace(
        contract="sd6",
        scopes=owner_reads.MANAGEMENT_BASE | {"settings:change", "changes:confirm"},
        client=SimpleNamespace(audience=audience),
        workspace_ref="ws_selected",
    )
    change_ref = str(uuid4())
    committed = []

    async def perform(access, selection, name, params):
        assert selection == grant and params == {"change_ref": change_ref}
        committed.append(name)
        return dict(
            change_ref=change_ref,
            operation="preview_settings",
            state="verified",
            before="old",
            after="new",
            effects="private",
            target="Workspace",
            confirmation="chat",
            publishing=False,
            expires_at="2027-01-15T10:00:00Z",
        )

    async def finish(selection, name, outcome):
        if fault == "drop":
            raise RuntimeError("fixture")
        return False

    monkeypatch.setattr(routes.owner_actions, "perform", perform)
    access = SimpleNamespace(
        operations_for=lambda _: owner_reads.MANAGEMENT_BY_NAME, finish=finish
    )
    response = await routes._dispatch(
        access,
        grant,
        audience,
        "apply_change",
        {"workspace": grant.workspace_ref, "change_ref": change_ref},
        1,
    )
    assert committed == ["apply_change"] and response.status_code == status
    assert routes.decode_json(response.body) == owner_reads.failure(
        "api_unreachable", "apply_change"
    )
    assert (
        b"change_status" in response.body
        and b"private" not in response.body
        and b"Try again" not in response.body
    )


def test_grant_discovery_exposes_only_available_targets_and_automation():
    operation = owner_reads.MANAGEMENT_BY_NAME["change_targets"]
    for scope, kind in [
        ("settings:change", "accounts"),
        ("stories:reschedule", "stories"),
        ("mix:change", "mix"),
        ("stories:moderate", "queue"),
        ("library:change", "catalog"),
        ("sources:change", "sources"),
    ]:
        permissions = {"changes:review", scope}
        grant = SimpleNamespace(
            scopes=owner_reads.MANAGEMENT_BASE | permissions,
            workspace_ref="ws_selected",
        )
        tool = operation.granted_tool(grant)
        kinds = ["sources", "policies"] if kind == "sources" else [kind]
        assert tool["inputSchema"]["properties"]["kind"]["enum"] == kinds
        assert tool["_meta"]["storydump.app/contract"]["permissions"] == sorted(
            permissions
        )
        grant.scopes |= {"publishing:control"}
        assert (
            "publishing:control"
            in operation.granted_tool(grant)["_meta"]["storydump.app/contract"][
                "permissions"
            ]
        )


def test_chat_confirmation_requires_an_eligible_action():
    catalog = owner_reads.MANAGEMENT_BY_NAME
    base = owner_reads.MANAGEMENT_BASE | {"changes:confirm"}
    apply = catalog["apply_change"]
    mix = catalog["preview_mix"]
    assert mix.required_scopes == ("mix:change", "publishing:control")
    for action, extra in [
        ("mix:change", "publishing:control"),
        ("stories:publish", "stories:review-media"),
    ]:
        partial = base | {action}
        assert not apply.visible(partial)
        assert catalog["change_targets"].visible(partial)
        assert not mix.visible(partial)
        assert apply.visible(partial | {extra})
        assert apply.visible(partial | {"workspace:rename"})
        assert not apply.visible((partial | {extra}) - {"changes:confirm"})
    assert mix.visible(base | {"mix:change", "publishing:control"})

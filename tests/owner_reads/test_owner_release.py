"""Production selection is private, persistent and bound to the serving API."""

from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from starlette.testclient import TestClient

from src.api import owner_release
from src.api.app import create_app
from src.api.routes.owner_oauth import CONNECTIONS, DISCOVERY
from src.config.release import COMMIT_VAR
from src.services.target import owner_reads, vocabulary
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


def test_sd3_has_an_independent_catalog_and_selection(selected, monkeypatch):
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
    seat = member, workspace, "storydump-codex"
    enrollment = owner_release.selection(sd3)
    assert enrollment.contracts == ("sd3", "sd4")
    with monkeypatch.context() as patch:
        patch.setitem(owner_release._CONTRACTS, "sd4", "0" * 64)
        assert owner_release.selection(sd3).contracts == ("sd3",)
    with monkeypatch.context() as patch:
        patch.setitem(
            owner_reads.READINESS_BY_NAME, "source_summary", owner_reads.CATALOG[0]
        )
        assert owner_release.selection(sd3).contracts == ("sd3",)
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

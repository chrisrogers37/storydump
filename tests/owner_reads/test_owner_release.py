"""The ordinary deployment ignores ambient input. A private release can only narrow access."""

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
from src.services.target import owner_reads, owner_trial, vocabulary
from tests.owner_reads.fixture import NOW, trial_record


@pytest.fixture
def selected(monkeypatch):
    member, workspace = str(uuid4()), str(uuid4())
    env, record = trial_record(member, workspace, int(NOW.timestamp()))
    monkeypatch.setattr(owner_trial, "RELEASE", record)
    return env, member, workspace


@pytest.mark.parametrize("client", ["storydump-workspace-cli", "storydump-codex"])
def test_exact_pair_and_exclusive_database_cutoffs(selected, client):
    env, member, workspace = selected
    trial = owner_release.selection(env)
    assert trial.opens == NOW
    assert trial.issue_until == NOW + timedelta(minutes=20)
    assert trial.read_until == NOW + timedelta(minutes=30)
    assert owner_trial.RELEASE.split(":")[-1] not in repr(trial.seats)

    def allowed(at, issuing=True, user=member, ws=workspace, app=client, created=NOW):
        return trial.permits(user, ws, app, created_at=created, now=at, issuing=issuing)

    assert allowed(NOW)
    assert not allowed(NOW, created=NOW - timedelta(seconds=1))
    assert not allowed(NOW, user=workspace, ws=member)
    assert not allowed(NOW, user=str(uuid4()))
    assert not allowed(NOW, ws=str(uuid4()))
    assert not allowed(NOW, ws=workspace.replace("-", ""))
    assert not allowed(NOW, app="storydump-claude")
    assert not allowed(trial.issue_until)
    assert allowed(trial.issue_until, issuing=False)
    assert not allowed(trial.read_until, issuing=False)


@pytest.mark.parametrize(
    "key", [COMMIT_VAR, "RAILWAY_ENVIRONMENT_ID", "RAILWAY_SERVICE_ID"]
)
def test_no_fallback_for_missing_or_different_deployment(selected, monkeypatch, key):
    env, _, _ = selected
    messages = []
    monkeypatch.setattr(owner_release.logger, "warning", messages.append)
    monkeypatch.setenv(key, env.pop(key))
    assert not owner_release.selection(env).seats
    env[key] = "b" * 40 if key == COMMIT_VAR else str(uuid4())
    assert not owner_release.selection(env).seats
    assert (
        messages
        == ["Workspace trial unavailable. Only connection management is active."] * 2
    )


@pytest.mark.parametrize(
    "index, value",
    [
        (0, "sd2"),
        (1, "g" * 40),
        (2, "-" * 36),
        (3, "0" * 36),
        (4, "0000000000"),
        (4, "1" * 11),
        (5, "G" * 64),
        (5, "0" * 63),
        (5, "0" * 4096),
    ],
)
def test_invalid_private_record_preserves_management(
    selected, monkeypatch, index, value
):
    env, _, _ = selected
    parts = owner_trial.RELEASE.split(":")
    parts[index] = value
    monkeypatch.setattr(owner_trial, "RELEASE", ":".join(parts))
    assert not owner_release.selection(env).seats


def test_digest_cannot_move_to_another_window(selected, monkeypatch):
    env, member, workspace = selected
    parts = owner_trial.RELEASE.split(":")
    parts[4] = str(int(parts[4]) + 1)
    monkeypatch.setattr(owner_trial, "RELEASE", ":".join(parts))
    trial = owner_release.selection(env)
    assert not trial.permits(
        member,
        workspace,
        "storydump-codex",
        created_at=trial.opens,
        now=trial.opens,
        issuing=True,
    )


def test_catalog_drift_keeps_only_management(selected, monkeypatch):
    env, _, _ = selected
    catalog = (*owner_reads.CATALOG, replace(owner_reads.CATALOG[0], name="new"))
    monkeypatch.setattr(owner_reads, "CATALOG", catalog)
    monkeypatch.setattr(owner_reads, "BY_NAME", {op.name: op for op in catalog})
    assert not owner_release.selection(env).seats


def test_only_explicit_private_launch_installs_routes(monkeypatch):
    class NoDatabase:
        connect = None

    env, record = trial_record(uuid4(), uuid4(), int(NOW.timestamp()))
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

    assert owner_trial.RELEASE is None
    check(reads=False, management=False)
    monkeypatch.setattr(owner_trial, "RELEASE", record)
    check(reads=True, management=True)
    for selection in ("management", "invalid", b""):
        monkeypatch.setattr(owner_trial, "RELEASE", selection)
        check(reads=False, management=True)

"""Exercise the release check without contacting Railway or the database."""

import io
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import check_railway_deploy as release

REPO_ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40


def test_one_migration_command_per_service():
    assert release.DEPLOY["preDeployCommand"] == [
        "python -m scripts.migration_runner apply"
    ]
    for name in ("railway.json", "railway.toml"):
        assert not (REPO_ROOT / name).exists(), f"Railway can auto-detect {name}"
    for name in ("Procfile", "nixpacks.toml"):
        for line in (REPO_ROOT / name).read_text().splitlines():
            if not line.lstrip().startswith("#"):
                assert "migration_runner" not in line, name


def _service(name, command):
    deployment = {
        "id": f"{name}-active",
        "status": "SUCCESS",
        "deploymentStopped": False,
        "meta": {
            "repo": "chrisrogers37/storydump",
            "branch": "main",
            "commitHash": COMMIT,
            "serviceManifest": {
                "build": {
                    "builder": "NIXPACKS",
                    "buildCommand": "pip install -r requirements.txt && pip install -e .",
                },
                "deploy": {
                    "startCommand": command,
                    "preDeployCommand": ["python -m scripts.migration_runner apply"],
                    "healthcheckPath": "/health",
                    "healthcheckTimeout": 30,
                    "restartPolicyType": "ON_FAILURE",
                    "restartPolicyMaxRetries": 10,
                    "drainingSeconds": 60,
                },
            },
        },
    }
    return {
        "serviceName": name,
        "activeDeployments": [deployment],
        "latestDeployment": deepcopy(deployment),
    }


@pytest.fixture
def services():
    return [
        _service(
            "storydump",
            "uvicorn src.api.app:app --no-proxy-headers --host 0.0.0.0 --port ${PORT:-8000}",
        ),
        _service("worker", "python -m src.main"),
    ]


def _status_json(services, project="expected"):
    env = {
        "name": "production",
        "serviceInstances": {"edges": [{"node": s} for s in services]},
    }
    data = {
        "id": project,
        "name": "storydump",
        "environments": {"edges": [{"node": env}]},
    }
    return json.dumps(data)


def _check(monkeypatch, services, project="expected"):
    _check_raw(monkeypatch, _status_json(services, project))


def _check_raw(monkeypatch, raw):
    monkeypatch.setenv("STORYDUMP_RAILWAY_PROJECT_ID", "expected")
    monkeypatch.setattr(sys, "argv", ["check", COMMIT])
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    release.main()


def test_current_release(monkeypatch, services):
    _check(monkeypatch, services)


@pytest.mark.parametrize(
    "section,key",
    [
        ("build", "builder"),
        ("build", "buildCommand"),
        ("deploy", "preDeployCommand"),
        ("deploy", "healthcheckPath"),
        ("deploy", "healthcheckTimeout"),
        ("deploy", "restartPolicyType"),
        ("deploy", "restartPolicyMaxRetries"),
        ("deploy", "drainingSeconds"),
        ("deploy", "startCommand"),
    ],
)
def test_settings_drift_never_echoes_values(monkeypatch, services, section, key):
    manifest = services[1]["activeDeployments"][0]["meta"]["serviceManifest"]
    manifest[section][key] = "private-value"
    with pytest.raises(SystemExit, match=key) as exc:
        _check(monkeypatch, services)
    assert "private-value" not in str(exc.value)


@pytest.mark.parametrize(
    "key,value",
    [
        ("configFile", "/railway.toml"),
        ("fileServiceManifest", {"build": {}}),
        ("propertyFileMapping", {"build.builder": "$.build.builder"}),
        ("branch", "other"),
        ("commitHash", "b" * 40),
        ("repo", "another/repo"),
    ],
)
def test_legacy_or_wrong_source(monkeypatch, services, key, value):
    services[0]["activeDeployments"][0]["meta"][key] = value
    with pytest.raises(SystemExit, match="storydump"):
        _check(monkeypatch, services)


@pytest.mark.parametrize(
    "key,value",
    [
        ("id", "same-commit-another-deployment"),
        ("deploymentStopped", True),
        ("status", "FAILED"),
    ],
)
def test_replacement_must_be_serving(monkeypatch, services, key, value):
    services[0]["latestDeployment"][key] = value
    with pytest.raises(SystemExit, match="not settled"):
        _check(monkeypatch, services)


def test_file_mapping_only_in_latest_is_still_legacy(monkeypatch, services):
    services[1]["latestDeployment"]["meta"]["propertyFileMapping"] = {
        "deploy.healthcheckPath": "$.deploy.healthcheckPath"
    }
    with pytest.raises(SystemExit, match="worker — legacy configuration"):
        _check(monkeypatch, services)


def test_empty_file_maps_from_railway_cli(monkeypatch, services):
    for service in services:
        for record in (service["latestDeployment"], *service["activeDeployments"]):
            record["meta"].update(fileServiceManifest={}, propertyFileMapping={})
    _check(monkeypatch, services)


@pytest.mark.parametrize(
    "key", ["configFile", "fileServiceManifest", "propertyFileMapping"]
)
@pytest.mark.parametrize("value", [False, 0, [], None, ""])
def test_malformed_file_marker(monkeypatch, services, key, value):
    services[1]["latestDeployment"]["meta"][key] = value
    with pytest.raises(SystemExit, match="malformed file metadata"):
        _check(monkeypatch, services)


def test_latest_manifest_disagrees_with_active(monkeypatch, services):
    latest = services[0]["latestDeployment"]["meta"]["serviceManifest"]
    latest["build"]["builder"] = "RAILPACK"
    with pytest.raises(SystemExit, match="storydump — builder"):
        _check(monkeypatch, services)


def test_latest_revision_disagrees_with_active(monkeypatch, services):
    services[1]["latestDeployment"]["meta"]["commitHash"] = "b" * 40
    with pytest.raises(SystemExit, match="worker — unexpected revision"):
        _check(monkeypatch, services)


def test_duplicate_json_keys_cannot_hide_drift(monkeypatch, services, capsys):
    raw = _status_json(services).replace(
        '"builder": "NIXPACKS"', '"builder": "private-value", "builder": "NIXPACKS"', 1
    )
    with pytest.raises(SystemExit, match="Cannot verify") as exc:
        _check_raw(monkeypatch, raw)
    assert "private-value" not in str(exc.value)
    assert capsys.readouterr() == ("", "")


def test_requires_expected_project_and_unambiguous_pair(monkeypatch, services):
    with pytest.raises(SystemExit, match="linked project"):
        _check(monkeypatch, services, "unknown")
    for invalid in (
        services[:1],
        [*services, services[1]],
        [{"serviceName": "storydump"}],
    ):
        with pytest.raises(SystemExit, match="Cannot verify"):
            _check(monkeypatch, invalid)


def test_wait_for_the_old_deployment_to_drain(monkeypatch, services):
    active = services[1]["activeDeployments"]
    active.append({**active[0], "id": "older"})
    with pytest.raises(SystemExit, match="worker — deployment not settled"):
        _check(monkeypatch, services)


def test_invalid_status_does_not_print_input(monkeypatch, capsys):
    with pytest.raises(SystemExit, match="Cannot verify") as exc:
        _check_raw(monkeypatch, "private-value")
    assert "private-value" not in str(exc.value)
    assert capsys.readouterr() == ("", "")


def test_per_service_dashboard_start_commands_are_required():
    """A multi-process Procfile does not select the worker service's process."""
    guide = (REPO_ROOT / "documentation/guides/cloud-deployment.md").read_text()
    heading = "### Required dashboard start commands"
    assert heading in guide, "each service needs an explicit dashboard Start Command"
    section = guide.split(heading, 1)[1].split("\n### ", 1)[0]
    assert "Settings > Deploy > Start Command" in section
    processes = dict(
        line.split(": ", 1)
        for line in (REPO_ROOT / "Procfile").read_text().splitlines()
        if line.strip()
    )
    assert f"| `worker` | `{processes['worker']}` |" in section
    assert f"| `storydump` | `{processes['web']}` |" in section
    assert "required" in section.lower()


#: What importing the predeploy runner may load from `src`: the one
#: standard-library module holding the pooled-host predicate it shares with the
#: worker, and the two empty packages above it.
RUNNER_SRC_CLOSURE = {"src", "src.config", "src.config.db_url"}

#: Nothing of the application's runtime may ride along.
RUNNER_FORBIDDEN = {
    "sqlalchemy",
    "asyncpg",
    "pydantic",
    "pydantic_settings",
    "fastapi",
    "httpx",
}


def test_the_predeploy_runner_loads_one_stdlib_module_from_src():
    """A fresh interpreter, because this one has imported half the tree
    already (the CLI's boundary test reasons the same way)."""
    script = (
        "import json, sys\n"
        "import scripts.migration_runner\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    loaded = set(json.loads(proc.stdout.strip().splitlines()[-1]))
    from_src = {m for m in loaded if m == "src" or m.startswith("src.")}
    assert from_src == RUNNER_SRC_CLOSURE, sorted(from_src)
    assert not {m.split(".")[0] for m in loaded} & RUNNER_FORBIDDEN

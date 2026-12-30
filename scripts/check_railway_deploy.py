"""Verify one production release from Railway CLI status JSON on stdin.

The service settings govern the next build. This check reads only the effective
deployment manifests. Never print the input or values taken from it.
"""

import json
import os
import re
import sys
from pathlib import Path

from src.services.target.vocabulary import RAILWAY_PROJECT_ID_VAR, RAILWAY_PROJECT_NAME

BUILD = {
    "builder": "NIXPACKS",
    "buildCommand": "pip install -r requirements.txt && pip install -e .",
}
DEPLOY = {
    "preDeployCommand": ["python -m scripts.migration_runner apply"],
    "healthcheckPath": "/health",
    "healthcheckTimeout": 30,
    "restartPolicyType": "ON_FAILURE",
    "restartPolicyMaxRetries": 10,
    "drainingSeconds": 60,
}
PROCESSES = {"storydump": "web", "worker": "worker"}


def _one(connection, key, name):
    (match,) = (e["node"] for e in connection["edges"] if e["node"][key] == name)
    return match


def _service_errors(service, commit, start):
    # A failed or pending replacement can leave an older deployment serving,
    # even on a redeploy of the very same commit.
    latest = service["latestDeployment"]
    deployments = service["activeDeployments"]
    if len(deployments) != 1:
        return ["deployment not settled"]
    active = deployments[0]
    if (
        not active["id"]
        or active["id"] != latest["id"]
        or any(
            d["status"] != "SUCCESS" or d["deploymentStopped"] is not False
            for d in (active, latest)
        )
    ):
        return ["deployment not settled"]
    meta = active["meta"]
    if (
        meta["repo"] != "chrisrogers37/storydump"
        or meta["branch"] != "main"
        or meta["commitHash"] != commit
    ):
        return ["unexpected revision"]
    errors = []
    if any(
        deployment["meta"].get(key)
        for deployment in (active, latest)
        for key in ("configFile", "fileServiceManifest", "propertyFileMapping")
    ):
        errors.append("legacy configuration")
    manifest = meta["serviceManifest"]
    for section, expected in (
        ("build", BUILD),
        ("deploy", {**DEPLOY, "startCommand": start}),
    ):
        for key, value in expected.items():
            if manifest[section].get(key) != value:
                errors.append(key)
    return errors


def check(status, project_id, commit):
    if (
        not project_id
        or status["id"] != project_id
        or status["name"] != RAILWAY_PROJECT_NAME
    ):
        return ["Check the linked project and " + RAILWAY_PROJECT_ID_VAR]
    env = _one(status["environments"], "name", "production")
    procfile = Path(__file__).resolve().parents[1] / "Procfile"
    starts = dict(
        line.split(": ", 1) for line in procfile.read_text().splitlines() if line
    )
    errors = []
    for name, role in PROCESSES.items():
        service = _one(env["serviceInstances"], "serviceName", name)
        problems = _service_errors(service, commit, starts[role])
        if problems:
            errors.append(f"{name} — {', '.join(problems)}")
    return errors


def main():
    if len(sys.argv) != 2 or not re.fullmatch("[0-9a-f]{40}", sys.argv[1]):
        sys.exit("Supply the full expected main commit SHA.")
    try:
        errors = check(
            json.load(sys.stdin), os.getenv(RAILWAY_PROJECT_ID_VAR), sys.argv[1]
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RecursionError):
        sys.exit(
            "Cannot verify both services. Check the Railway status JSON and Procfile."
        )
    if errors:
        sys.exit("\n".join(errors))
    print("API and worker match the expected release and deployment settings.")


if __name__ == "__main__":
    main()

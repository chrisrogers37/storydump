"""Match a private selection against this API deployment before installing routes."""

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from src.config.release import COMMIT_VAR
from src.services.target import owner_connections, owner_reads, owner_trial
from src.utils.logger import logger

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MANAGEMENT = owner_trial.Trial(frozenset(), _EPOCH, _EPOCH, _EPOCH)
_EXPECTED_SCOPES_BY_NAME = {
    "workspace_status": "workspace:status",
    "planned_stories": "stories:planned",
}


def _matches_catalog() -> bool:
    catalog = owner_reads.CATALOG
    expected_scopes = frozenset(_EXPECTED_SCOPES_BY_NAME.values())
    return (
        len(catalog) == len(_EXPECTED_SCOPES_BY_NAME)
        and {op.name: op.scope for op in catalog} == _EXPECTED_SCOPES_BY_NAME
        and owner_reads.BY_NAME.keys() == _EXPECTED_SCOPES_BY_NAME.keys()
        and all(
            owner_connections.catalog_scopes(audience) == expected_scopes
            for audience in ("cli", "mcp")
        )
        and all(
            owner_reads.BY_NAME[op.name] is op
            and op.transports == ("cli", "mcp")
            and op.floor == "member"
            and op.version == 1
            for op in catalog
        )
    )


def selection(env: Mapping[str, str]) -> owner_trial.Trial | None:
    record = owner_trial.RELEASE
    if record is None:
        return None
    if record == "management":
        return _MANAGEMENT
    try:
        if not isinstance(record, str) or len(record) != 194:
            raise ValueError
        context, digest = record.rsplit(":", 1)
        binding = owner_trial.BoundPair(context, digest)
        _, commit, environment, service, seconds = context.split(":")
        if (
            commit != env.get(COMMIT_VAR)
            or environment != env.get("RAILWAY_ENVIRONMENT_ID")
            or service != env.get("RAILWAY_SERVICE_ID")
            or not _matches_catalog()
        ):
            raise ValueError
        start = datetime.fromtimestamp(int(seconds), timezone.utc)
        return owner_trial.Trial(
            binding, start, start + timedelta(minutes=20), start + timedelta(minutes=30)
        )
    except (TypeError, ValueError, OverflowError, OSError):
        logger.warning(
            "Workspace trial unavailable. Only connection management is active."
        )
        return _MANAGEMENT

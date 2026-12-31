"""Select the persistent read policy for this production API deployment."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime

from src.services.target import owner_access, owner_connections, owner_reads
from src.utils.logger import logger

_MANAGEMENT = owner_access.Enrollment(frozenset(), datetime(1970, 1, 1, tzinfo=UTC))
# Pin the contracts independently, including nested projections and bounds.
# New capabilities require fresh consent, even on the same eligible seat.
_CONTRACTS = {
    "sd2": "750a29c1b71a7b3fe8077e74a0af948fb51e661d55abd39b829b9f3a4a0c337d",
    "sd3": "05ccd96b9c8ad58cb1ba4ae856dac93f5f8e916ed260a3ecbebebeefe9f80d1c",
    "sd4": "b4a82d72164e010a47ff84eb6cb76182e31c00b512152c09c712c496105f0449",
}


def _matches_catalog(version: str) -> bool:
    catalog, operations = owner_reads.catalog_for_contract(version)
    tools = [op.tool("ws_selected") for op in catalog]
    contract = json.dumps(tools, sort_keys=True).encode()
    if version == "sd4" and (
        owner_reads.READINESS_SCOPE != "workspace:readiness"
        or any(
            op.floor != "owner" or op.scope != owner_reads.READINESS_SCOPE
            for op in catalog
            if op not in owner_reads.PLANNING_CATALOG
        )
    ):
        return False
    return (
        hashlib.sha256(contract).hexdigest() == _CONTRACTS[version]
        and len(operations) == len(catalog)
        and all(operations.get(op.name) is op for op in catalog)
        and all(
            owner_connections.catalog_scopes(audience)
            == {"workspace:status", "stories:planned"}
            for audience in ("cli", "mcp")
        )
    )


def selection(env: Mapping[str, str]) -> owner_access.Enrollment:
    record = env.get("OWNER_READ_SELECTION")
    if record is None:
        return _MANAGEMENT
    try:
        if not isinstance(record, str) or len(record) != 153:
            raise ValueError
        context, digest = record.rsplit(":", 1)
        binding = owner_access.BoundPair(context, digest)
        version, environment, service, seconds = context.split(":")
        if (
            environment != env.get("RAILWAY_ENVIRONMENT_ID")
            or service != env.get("RAILWAY_SERVICE_ID")
            or not _matches_catalog(version)
        ):
            raise ValueError
        # sd4 is an additional consent on the same seat. A failed pin must
        # never close an independently valid planning registration.
        extensions = ()
        if version == "sd3":
            try:
                if _matches_catalog("sd4"):
                    extensions = ("sd4",)
            except (KeyError, TypeError, ValueError):
                logger.warning("Readiness catalog unavailable.")
        return owner_access.Enrollment(
            binding, datetime.fromtimestamp(int(seconds), UTC), extensions=extensions
        )
    except (TypeError, ValueError, OverflowError, OSError, KeyError):
        logger.warning(
            "Workspace selection unavailable. Only connection management is active."
        )
        return _MANAGEMENT

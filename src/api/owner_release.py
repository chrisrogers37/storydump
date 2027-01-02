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
    "sd6": "ddc17affac158157be291b7f59f151641bf98e4bedd69467e467ab750d7a570f",
    "sd5": "ee06a464d9bc65fc427041de498236e06b3cf376e72319eb7b9c96b993db66b3",
}


def _readers(version: str):
    # The public descriptor digest cannot detect a misrouted implementation.
    readers = {
        "workspace_status": owner_reads._status,
        "planned_stories": owner_reads._planned,
    }
    if version != "sd2":
        readers.update(
            planning_calendar=owner_reads._calendar,
            planned_reviews=owner_reads._reviews,
        )
    if version in ("sd4", "sd5", "sd6"):
        readers.update(
            account_summary=owner_reads.owner_readiness.account_summary,
            source_summary=owner_reads.owner_readiness.source_summary,
            workspace_readiness=owner_reads.owner_readiness.workspace_readiness,
        )
    if version in ("sd5", "sd6"):
        readers.update(
            workspace_settings=owner_reads.owner_inspection.settings,
            forecast=owner_reads.owner_insights.forecast,
            activity=owner_reads.owner_insights.activity,
            runway=owner_reads.owner_insights.runway,
            workspace_controls=owner_reads.owner_workspace.controls,
            story_history=owner_reads._history,
            story_preview=None,
        )
    if version == "sd6":
        readers.update(
            dict.fromkeys(
                (
                    "change_targets",
                    "preview_settings",
                    "preview_reschedule",
                    "preview_plan",
                    "preview_story",
                    "preview_item",
                    "preview_source",
                    "team_status",
                    "preview_team",
                    "preview_destination",
                    "preview_mix",
                    "preview_workspace",
                    "preview_publish",
                    "review_image",
                    "change_status",
                    "decline_change",
                    "apply_change",
                )
            )
        )
    return readers


def _matches_catalog(version: str) -> bool:
    catalog, operations = owner_reads.catalog_for_contract(version)
    readers = _readers(version)
    tools = [op.tool("ws_selected") for op in catalog]
    contract = json.dumps(tools, sort_keys=True).encode()
    if version in ("sd4", "sd5", "sd6"):
        inspection = {
            "workspace_settings": "workspace:settings",
            "story_history": "stories:history",
            "story_preview": "stories:media",
            "change_targets": "changes:review",
            "change_status": "changes:review",
            "decline_change": "changes:review",
            "preview_settings": "settings:change",
            "preview_reschedule": "stories:reschedule",
            "preview_publish": "stories:publish",
            "preview_item": "library:change",
            "preview_source": "sources:change",
            "preview_team": "team:manage",
            "preview_destination": "destinations:create",
            "team_status": "team:manage",
            "preview_mix": "mix:change",
            "preview_workspace": "workspace:rename",
            "forecast": "workspace:insights",
            "activity": "workspace:insights",
            "runway": "workspace:insights",
            "workspace_controls": "workspace:controls",
            "preview_plan": "stories:plan",
            "preview_story": "stories:moderate",
            "review_image": "stories:review-media",
            "apply_change": "changes:confirm",
        }
        if owner_reads.READINESS_SCOPE != "workspace:readiness" or any(
            op.floor != "owner"
            or op.scope != inspection.get(op.name, owner_reads.READINESS_SCOPE)
            for op in catalog
            if op not in owner_reads.PLANNING_CATALOG
        ):
            return False
    if version in ("sd5", "sd6") and (
        owner_reads.SETTINGS_SCOPE != "workspace:settings"
        or owner_reads.HISTORY_SCOPE != "stories:history"
        or owner_reads.INSIGHTS_SCOPE != "workspace:insights"
        or owner_reads.CONTROLS_SCOPE != "workspace:controls"
        or owner_reads.MEDIA_SCOPE != "stories:media"
    ):
        return False
    if version == "sd6" and owner_reads.changes.PUBLISHING != "publishing:control":
        return False
    return (
        hashlib.sha256(contract).hexdigest() == _CONTRACTS[version]
        and len(operations) == len(catalog) == len(readers)
        and all(
            operations.get(op.name) is op and op.read is readers[op.name]
            for op in catalog
        )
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
        # A failed extension pin cannot close any independently valid consent.
        extensions = []
        if version == "sd3":
            for extension in ("sd4", "sd5", "sd6"):
                try:
                    if _matches_catalog(extension):
                        extensions.append(extension)
                except (AttributeError, KeyError, TypeError, ValueError):
                    logger.warning("Additional read catalog unavailable.")
        return owner_access.Enrollment(
            binding,
            datetime.fromtimestamp(int(seconds), UTC),
            extensions=tuple(extensions),
        )
    except (AttributeError, TypeError, ValueError, OverflowError, OSError, KeyError):
        logger.warning(
            "Workspace selection unavailable. Only connection management is active."
        )
        return _MANAGEMENT

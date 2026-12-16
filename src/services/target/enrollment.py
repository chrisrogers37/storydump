"""The intake snapshot and versioned transitions through the shared SQL gate."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from asyncpg.exceptions import (
    CannotConnectNowError,
    PostgresConnectionError,
    TooManyConnectionsError,
)
from sqlalchemy import text

from src.config.settings import parse_ops_user_ids, settings

# A new connection can fail in asyncpg before SQLAlchemy wraps the error.
CONNECTION_FAILURES = (
    OSError,
    PostgresConnectionError,
    CannotConnectNowError,
    TooManyConnectionsError,
)

REASONS = ("operator_decision", "capacity", "incident", "planned_review")
ACTIONS = ("pause", "open", "resume")
HOLD = "enrollment_unavailable"
NO_STORE = {"Cache-Control": "no-store"}


def authority(user_id: str | None) -> str | None:
    """A designated owner or responder must also be an existing operator."""
    raw_owner = settings.ENROLLMENT_OWNER_USER_ID.strip()
    try:
        owner = str(uuid.UUID(raw_owner))
    except ValueError:
        return None
    if not settings.is_ops(owner) or not settings.is_ops(user_id):
        return None
    user_id = user_id.lower() if user_id else None
    if user_id == owner:
        return "owner"
    responders, _ = parse_ops_user_ids(settings.ENROLLMENT_PAUSE_USER_IDS)
    return "responder" if user_id in responders else None


def with_actions(snapshot: dict, role: str | None, *, may_write: bool = True) -> dict:
    mode = snapshot["mode"]
    actions = []
    if role and mode != "paused":
        actions.append("pause")
    if role == "owner" and mode == "paused":
        actions.append("open")
        if snapshot["can_resume"]:
            actions.append("resume")
    return {
        k: v for k, v in snapshot.items() if k not in {"can_resume", "cutoff_reached"}
    } | {
        "actions": actions,
        "can_admit": may_write
        and snapshot["admission_state"] == "open"
        and (mode == "compatibility" or role == "owner"),
    }


def change_fields(body: dict[str, Any]) -> dict[str, Any]:
    """Return typed parameters or raise ValueError without echoing any input."""
    if body.keys() - {
        "action",
        "reason",
        "expected_revision",
        "request_key",
        "wave",
        "limit",
        "closes_at",
    }:
        raise ValueError
    action, reason = body.get("action"), body.get("reason")
    revision = body.get("expected_revision")
    if (
        action not in ACTIONS
        or reason not in REASONS
        or type(revision) is not int
        or not 1 <= revision <= 2**31 - 1
    ):
        raise ValueError
    key = body.get("request_key")
    if not isinstance(key, str):
        raise ValueError
    key = uuid.UUID(key)
    wave, limit, cutoff = body.get("wave"), body.get("limit"), body.get("closes_at")
    if action == "open":
        if (
            not isinstance(wave, str)
            or re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", wave) is None
            or type(limit) is not int
            or not 1 <= limit <= 2**31 - 1
        ):
            raise ValueError
        if cutoff is not None:
            if not isinstance(cutoff, str):
                raise ValueError
            cutoff = datetime.fromisoformat(cutoff)
            if cutoff.utcoffset() is None:
                raise ValueError
            cutoff = cutoff.astimezone(timezone.utc)
    elif any(value is not None for value in (wave, limit, cutoff)):
        raise ValueError
    return {
        "action": action,
        "reason": reason,
        "revision": revision,
        "key": key,
        "wave": wave,
        "limit": limit,
        "closes_at": cutoff,
    }


async def read(conn) -> dict | None:
    return (await conn.execute(text("SELECT fn_enrollment_view()"))).scalar_one()


async def change(conn, *, actor: str, role: str, fields: dict) -> dict:
    return (
        await conn.execute(
            text(
                "SELECT fn_enrollment_change(CAST(:actor AS uuid), :role, :key,"
                " :revision, :action, :reason, :wave, :limit, :closes_at)"
            ),
            {"actor": actor, "role": role, **fields},
        )
    ).scalar_one()

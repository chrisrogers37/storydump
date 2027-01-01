"""One closed, read-only projection for delegated clients. No credential resolver here."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import groupby
from typing import Annotated, Awaitable, Callable, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    owner_inspection,
    owner_readiness,
    tenant_resolution,
    vocabulary,
    workspaces,
)

# A successful product decision may carry a server-side receipt to run only
# after the response body has been handed to the ASGI server.
AfterSend = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class Handoff:
    deadline: float | None
    verify: AfterSend | None = None


MAX_RESULT_BYTES = 4096
# Reserve one existing reader row for truthful look-ahead at the boundary.
HORIZON = vocabulary.LIST_LIMIT_MAX - 1
PAGE = 10
VERSION = 1


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Selection(Closed):
    workspace: str = Field(
        pattern=r"^ws_[a-zA-Z0-9_-]{1,60}$", description="Selected workspace reference"
    )


class Window(Selection):
    limit: int = Field(
        default=5, ge=1, le=PAGE, description="Maximum stories to return"
    )
    offset: int = Field(
        default=0, ge=0, lt=HORIZON, description="Previous next_offset, or zero"
    )


class Status(Closed):
    paused: bool
    dry_run: bool


Slot = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z$")]


class Story(Closed):
    state: Literal["scheduled", "awaiting_approval"]
    at: Slot


class Planned(Closed):
    stories: list[Story] = Field(max_length=PAGE)
    next_offset: int | None
    truncated: bool


class DayWindow(Window):
    limit: int = Field(
        default=5, ge=1, le=PAGE, description="Maximum occupied UTC days to return"
    )


class Day(Closed):
    date: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    scheduled: int = Field(ge=0, le=HORIZON)
    awaiting_approval: int = Field(ge=0, le=HORIZON)
    complete: bool = Field(
        description="False when counts are lower bounds for this day"
    )


class Calendar(Closed):
    days: list[Day] = Field(max_length=PAGE)
    next_offset: int | None
    truncated: bool


class ReviewExplanation(StrEnum):
    EMPTY = "No planned Stories are awaiting approval."
    WAITING = "Check the Queue for planned Stories awaiting approval."
    PARTIAL = "More planned Stories exist. The review total is unknown."


class Reviews(Closed):
    slots: list[Slot] = Field(max_length=PAGE)
    total: int | None = Field(
        ge=0, le=HORIZON, description="All planned reviews, unknown if truncated"
    )
    next_offset: int | None
    truncated: bool
    explanation: ReviewExplanation


class Error(Closed):
    code: int
    reason: str
    detail: str
    fix: str


T = TypeVar("T")


class Result(Closed, Generic[T]):
    v: Literal[1]
    kind: str
    data: T | None
    error: Error | None


@dataclass(frozen=True)
class Grant:
    """Supplied by a dedicated verifier only. Never adapt an API token or cookie."""

    ref: str
    generation: int
    user_id: str
    workspace_id: str
    workspace_ref: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    scope: str
    inputs: type[Selection]
    output: type[Closed]
    read: Callable[..., Awaitable[Closed]]
    floor: str = "member"
    version: int = VERSION
    transports: tuple[str, ...] = ("cli", "mcp")

    def tool(self, workspace_ref: str) -> dict:
        schema = self.inputs.model_json_schema()
        schema["properties"]["workspace"]["const"] = workspace_ref
        result = Result[self.output].model_json_schema()
        result["properties"]["kind"]["const"] = self.name
        result["$defs"]["Error"]["properties"]["reason"]["enum"] = list(_FAILURES)
        result["oneOf"] = [
            {"properties": {"data": {"type": "object"}, "error": {"type": "null"}}},
            {"properties": {"data": {"type": "null"}, "error": {"type": "object"}}},
        ]
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": schema,
            "outputSchema": result,
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "_meta": {
                "storydump.app/contract": {
                    "version": self.version,
                    "scope": self.scope,
                    "minimumRole": self.floor,
                    "transports": list(self.transports),
                    "maxResultBytes": MAX_RESULT_BYTES,
                }
            },
        }


async def _status(session, workspace, args: Selection) -> Status:
    return Status(paused=workspace["is_paused"], dry_run=workspace["dry_run_mode"])


async def _slots(session, workspace, start: int, end: int) -> tuple[list[Story], bool]:
    rows = await workspaces.list_intents(
        session,
        workspace_id=str(workspace["id"]),
        states=("scheduled", "awaiting_approval"),
        origin="planned",
        limit=end + 1,
        slots_only=True,
    )
    stories = []
    for row in rows[start:end]:
        stories.append(
            Story(
                state=row["state"],
                at=owner_inspection.utc_slot(row["schedule_slot_at"]),
            )
        )
    return stories, len(rows) > end


async def _planned(session, workspace, args: Window) -> Planned:
    end = min(args.offset + args.limit, HORIZON)
    stories, more = await _slots(session, workspace, args.offset, end)
    return Planned(
        stories=stories,
        next_offset=end if more and end < HORIZON else None,
        truncated=more and end == HORIZON,
    )


def _page(items, args: Window):
    end = args.offset + args.limit
    return items[args.offset : end], end if end < len(items) else None


async def _calendar(session, workspace, args: DayWindow) -> Calendar:
    stories, truncated = await _slots(session, workspace, 0, HORIZON)
    days = []
    for date, group in groupby(stories, key=lambda story: story.at[:10]):
        states = [story.state for story in group]
        days.append(
            Day(
                date=date,
                scheduled=states.count("scheduled"),
                awaiting_approval=states.count("awaiting_approval"),
                complete=not truncated or date != stories[-1].at[:10],
            )
        )
    page, following = _page(days, args)
    return Calendar(days=page, next_offset=following, truncated=truncated)


async def _reviews(session, workspace, args: Window) -> Reviews:
    # Filter AFTER the shared horizon. Moving this into the query could reveal
    # slots outside the range the member approved.
    stories, truncated = await _slots(session, workspace, 0, HORIZON)
    slots = [story.at for story in stories if story.state == "awaiting_approval"]
    page, following = _page(slots, args)
    explanation = ReviewExplanation.WAITING if slots else ReviewExplanation.EMPTY
    return Reviews(
        slots=page,
        total=None if truncated else len(slots),
        next_offset=following,
        truncated=truncated,
        explanation=ReviewExplanation.PARTIAL if truncated else explanation,
    )


# The sealed sd2 release fingerprints this exact tuple, including descriptions.
CATALOG = (
    Operation(
        "workspace_status",
        "Read pause and dry-run settings only.",
        "workspace:status",
        Selection,
        Status,
        _status,
    ),
    Operation(
        "planned_stories",
        f"Read scheduled and awaiting-approval planned Stories by UTC slot, earliest first. First {HORIZON} only.",
        "stories:planned",
        Window,
        Planned,
        _planned,
    ),
)
BY_NAME = {op.name: op for op in CATALOG}

# Extend the existing descriptors without amending any current consent.
# The sealed sd3 release pins these four operations together.
PLANNING_CATALOG = (
    *CATALOG,
    Operation(
        "planning_calendar",
        "Count scheduled and awaiting-approval Stories by UTC day, earliest first. "
        f"Only days with plans appear. Counts cover the first {HORIZON} planned Stories. If truncated, the last day may be partial.",
        "stories:planned",
        DayWindow,
        Calendar,
        _calendar,
        version=2,
    ),
    Operation(
        "planned_reviews",
        f"List UTC slots awaiting approval among the first {HORIZON} planned Stories, earliest first. "
        "Page by review. Excludes automatic cadence. If truncated, the total is unknown.",
        "stories:planned",
        Window,
        Reviews,
        _reviews,
        version=2,
    ),
)
PLANNING_BY_NAME = {op.name: op for op in PLANNING_CATALOG}


READINESS_SCOPE = "workspace:readiness"
READINESS_CATALOG = (
    *PLANNING_CATALOG,
    Operation(
        "account_summary",
        "Count connected, inactive and incomplete Instagram accounts and explain setup gaps. No handles.",
        READINESS_SCOPE,
        Selection,
        owner_readiness.AccountSummary,
        owner_readiness.account_summary,
        floor="owner",
        version=3,
    ),
    Operation(
        "source_summary",
        "Count source states and explain coverage gaps. A missing Instagram observation count means unknown.",
        READINESS_SCOPE,
        Selection,
        owner_readiness.SourceSummary,
        owner_readiness.source_summary,
        floor="owner",
        version=3,
    ),
    Operation(
        "workspace_readiness",
        "Summarize account and source setup and next steps. Excludes pause and dry-run settings. Cannot predict publishing.",
        READINESS_SCOPE,
        Selection,
        owner_readiness.WorkspaceReadiness,
        owner_readiness.workspace_readiness,
        floor="owner",
        version=3,
    ),
)
READINESS_BY_NAME = {op.name: op for op in READINESS_CATALOG}


SETTINGS_SCOPE = "workspace:settings"
HISTORY_SCOPE = "stories:history"


class RecentStory(Closed):
    state: Literal[*vocabulary.INTENT_STATES]
    origin: Literal["planned", "cadence"]
    scheduled_at: Slot
    state_since: Slot
    evidence: owner_inspection.Evidence


class History(Closed):
    stories: list[RecentStory] = Field(max_length=PAGE)
    next_offset: int | None
    truncated: bool


async def _history(session, workspace, args: Window) -> History:
    end = min(args.offset + args.limit, HORIZON)
    stories, more = await owner_inspection.recent(
        session, workspace["id"], offset=args.offset, limit=end - args.offset
    )
    return History(
        stories=stories,
        next_offset=end if more and end < HORIZON else None,
        truncated=more and end == HORIZON,
    )


INSPECTION_CATALOG = (
    *READINESS_CATALOG,
    Operation(
        "workspace_settings",
        "Read workspace posting hours, time zone, frequency, approval policy, "
        "reuse periods and publishing controls. Account settings can override defaults.",
        SETTINGS_SCOPE,
        Selection,
        owner_inspection.WorkspaceSettings,
        owner_inspection.settings,
        floor="owner",
        version=4,
    ),
    Operation(
        "story_history",
        f"Read the latest state of up to {HORIZON} planned and automatic Stories, "
        "newest state change first. Times are UTC. Check the evidence before reporting "
        "a post. No media, captions or live Instagram check.",
        HISTORY_SCOPE,
        Window,
        History,
        _history,
        floor="owner",
        version=4,
    ),
)
INSPECTION_BY_NAME = {op.name: op for op in INSPECTION_CATALOG}


def catalog_for_contract(version: str):
    """Validate and serve the same operations for each sealed contract."""
    if version == "sd2":
        return CATALOG, BY_NAME
    if version == "sd3":
        return PLANNING_CATALOG, PLANNING_BY_NAME
    if version == "sd5":
        return INSPECTION_CATALOG, INSPECTION_BY_NAME
    if version == "sd4":
        return READINESS_CATALOG, READINESS_BY_NAME
    raise ValueError("Unknown read contract")


# The CLI envelope's exit codes are also the tool's structured error codes.
_FAILURES = {
    "not_authorized": (
        vocabulary.EXIT_NOT_AUTHORIZED,
        "Connection unavailable.",
        "Check this connection in Settings.",
    ),
    "not_found": (
        vocabulary.EXIT_NOT_FOUND,
        "Workspace not found.",
        "Check the selected workspace.",
    ),
    "invalid_args": (
        vocabulary.EXIT_USAGE,
        "Invalid arguments.",
        "Check the operation schema.",
    ),
    "unknown_command": (
        vocabulary.EXIT_USAGE,
        "Unknown operation.",
        "List available reads.",
    ),
    "api_unreachable": (
        vocabulary.EXIT_API_UNREACHABLE,
        "Read unavailable.",
        "Try again later.",
    ),
}


def failure(reason: str, kind: str = "owner") -> dict:
    code, detail, fix = _FAILURES[reason]
    return vocabulary.error_envelope(
        kind, code=code, reason=reason, detail=detail, fix=fix
    )


async def active_workspace(session, grant: Grant, floor: str) -> dict:
    return await active_workspace_for(session, grant.workspace_id, grant.user_id, floor)


async def active_workspace_for(
    session, workspace_id: str, user_id: str, floor: str
) -> dict:
    """Consent and delivery must pass the same check as the read itself."""
    await tenant_resolution.authorize_member(
        session, workspace_id, user_id, minimum_role=floor
    )
    workspace = await workspaces.get_workspace(session, workspace_id=workspace_id)
    if (
        not workspace
        or str(workspace["id"]) != workspace_id
        or workspace["state"] != "active"
    ):
        raise TenantResolutionError("not_a_member")
    return workspace


async def execute(
    session,
    grant: Grant,
    audience: str,
    name: str,
    arguments: dict,
    *,
    operations: Mapping[str, Operation],
) -> dict:
    """Caller binds this actor and tenant, then revalidates before delivery."""
    listing = name == "tools/list"
    operation = operations.get(name)
    if not listing and operation is None:
        return failure("unknown_command")
    try:
        args = (Selection if listing else operation.inputs).model_validate(arguments)
    except ValidationError:
        return failure("invalid_args", name)
    if args.workspace != grant.workspace_ref:
        return failure("not_found", name)
    if not listing and (
        operation.scope not in grant.scopes or audience not in operation.transports
    ):
        return failure("not_authorized", name)
    floor = "member" if listing else operation.floor
    # An owner registration remains owner-bound even after narrowing.
    if getattr(grant, "contract", None) == "sd5":
        floor = "owner"
    workspace = await active_workspace(session, grant, floor)
    if listing:
        return vocabulary.envelope(
            name,
            {
                "tools": [
                    op.tool(grant.workspace_ref)
                    for op in operations.values()
                    if audience in op.transports and op.scope in grant.scopes
                ]
            },
        )
    result = await operation.read(session, workspace, args)
    data = operation.output.model_validate(result).model_dump(mode="json")
    answer = vocabulary.envelope(name, data)
    if len(json.dumps(answer).encode()) > MAX_RESULT_BYTES:
        return failure("api_unreachable", name)
    return answer

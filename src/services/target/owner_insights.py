"""Workspace-local calendar and recorded outcomes for delegated owners."""

import re
from collections import Counter
from datetime import timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from src.services.target import (
    content_runway,
    owner_inspection,
    readers,
    source_policy,
    upcoming,
    vocabulary,
    workspaces,
)
from src.services.target.owner_change_contract import Closed, Workspace
from src.services.target.owner_inspection import Evidence

# Respect the smallest upstream bound even when one stream fills every page.
HORIZON = min(upcoming.PLANNED_MAX, upcoming.PREDICTED_MAX, upcoming.REPEATING_MAX)
PAGE = 10
Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
Zone = Annotated[str, Field(max_length=128, pattern=r"^[A-Za-z0-9_+./-]+$")]
Count = Annotated[int, Field(ge=0)]
_HANDLE = r"@[A-Za-z0-9_][A-Za-z0-9_.]{0,29}"
Handle = Annotated[str, Field(pattern=f"^{_HANDLE}$")]


class RunwayRequest(Workspace):
    limit: int = Field(default=5, ge=1, le=PAGE, description="Maximum accounts")
    offset: int = Field(
        default=0,
        ge=0,
        lt=vocabulary.LIST_LIMIT_MAX,
        description="Previous next_offset or zero",
    )


class Supply(Closed):
    account: Handle | None
    posting: bool
    posts_per_day: Count
    candidates: Count
    verified_ready: Count
    days_left: Count | None
    low: bool


class Runway(Closed):
    accounts: list[Supply] = Field(max_length=PAGE)
    below_days: Count
    next_offset: int | None
    truncated: bool


def _handle(handle):
    candidate = "@" + (handle or "")
    return candidate if re.fullmatch(_HANDLE, candidate) else None


async def runway(session, workspace, args: RunwayRequest) -> Runway:
    bound = vocabulary.LIST_LIMIT_MAX
    count = min(args.limit, bound - args.offset)
    # Like readiness, this runs in a read-only repeatable-read snapshot.
    # The dashboard takes row locks when past posts are active.
    context = await source_policy._read_context(session, str(workspace["id"]), None)
    page = await content_runway.runway(
        session,
        workspace_id=str(workspace["id"]),
        below_days=content_runway.LOW_RUNWAY_DAYS,
        account_page=(count + 1, args.offset),
        context=context,
    )
    accounts = [
        Supply(
            account=_handle(row["handle"]),
            posting=row["posting"],
            posts_per_day=row["posts_per_day"],
            candidates=row["candidates"],
            verified_ready=row["verified_ready"],
            days_left=row["days_left"],
            low=row["low"],
        )
        for row in page["accounts"][:count]
    ]
    more = len(page["accounts"]) > count
    end = args.offset + len(accounts)
    return Runway(
        accounts=accounts,
        below_days=page["below_days"],
        next_offset=end if more and end < bound else None,
        truncated=more and end == bound,
    )


class ForecastRequest(Workspace):
    days: int = Field(
        default=7,
        ge=1,
        le=vocabulary.RANGE_MAX_DAYS,
        description="Workspace-local calendar days starting today",
    )
    limit: int = Field(default=5, ge=1, le=PAGE, description="Maximum slots to return")
    offset: int = Field(
        default=0, ge=0, lt=HORIZON, description="Previous next_offset or zero"
    )


class Slot(Closed):
    kind: Literal["scheduled", "cadence_estimate", "repeat_estimate"]
    local_at: str = Field(
        pattern=r"^[0-9]{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?[+-]\d\d:\d\d$",
        description="Workspace-local time with UTC offset",
    )
    account: Handle | None = Field(description="Destination handle if available")


class Forecast(Closed):
    timezone: Zone
    from_date: Day
    through_date: Day
    slots: list[Slot] = Field(max_length=PAGE)
    next_offset: int | None = Field(ge=1, lt=HORIZON)
    truncated: bool = Field(description="More slots exist beyond the last page")


class ActivityRequest(Workspace):
    days: int = Field(
        default=7,
        ge=1,
        le=workspaces.STATS_DAYS,
        description="Workspace-local days ending today, since workspace creation",
    )


class DailyActivity(Closed):
    date: Day
    recorded_posts: Count = Field(
        description="Stories recorded as posted, including reports and unverified outcomes"
    )
    dry_runs: Count


class Activity(Closed):
    timezone: Zone
    days: list[DailyActivity] = Field(min_length=1, max_length=workspaces.STATS_DAYS)
    provider_confirmed: Count = Field(description="Instagram confirmation recorded")
    member_reported: Count = Field(description="Member reports including manual posts")
    unverified: Count = Field(description="Other posted records without confirmation")
    failed: Count
    skipped: Count
    rejected: Count


async def _dates(session, ws):
    # Same transaction clock and zone as the calendar and the dashboard.
    row = await readers.row(
        session,
        """SELECT (now() AT TIME ZONE tz)::date AS today,
                  (created_at AT TIME ZONE tz)::date AS opened
             FROM workspaces WHERE id = :ws""",
        ws=ws,
    )
    if not row:
        raise ValueError("Workspace unavailable")
    return row["today"], row["opened"]


async def forecast(session, workspace, args: ForecastRequest) -> Forecast:
    ws = str(workspace["id"])
    today, _ = await _dates(session, ws)
    until = today + timedelta(days=args.days)
    end = min(args.offset + args.limit, HORIZON)
    calendar = await upcoming.upcoming(
        session,
        workspace_id=ws,
        from_date=today,
        to_date=until,
        planned_limit=end,
        predicted_limit=end,
        repeating_limit=end,
    )
    # The first N of each stream contain the first N of their union. Preserve
    # each stream's tie order and give scheduled Stories priority at equal times.
    entries = [
        (kind, row)
        for stream, kind in (
            ("planned", "scheduled"),
            ("predicted", "cadence_estimate"),
            ("repeating", "repeat_estimate"),
        )
        for row in calendar[stream]
    ]
    entries.sort(key=lambda entry: entry[1]["schedule_slot_at"])
    more = len(entries) > end or any(
        calendar[f"{stream}_truncated"]
        for stream in ("planned", "predicted", "repeating")
    )
    page = entries[args.offset : end]
    # The series projection has only a destination ID. Resolve at most one
    # page of those IDs, without ever using a media item's origin handle.
    missing = {row["ig_account_id"] for _, row in page if "account_handle" not in row}
    handles = {}
    if missing:
        accounts = await readers.rows(
            session,
            "SELECT id, handle FROM ig_accounts WHERE workspace_id = :ws"
            " AND id = ANY(CAST(:ids AS uuid[]))",
            ws=ws,
            ids=list(missing),
        )
        handles = {row["id"]: row["handle"] for row in accounts}

    zone = ZoneInfo(workspace["tz"])
    slots = []
    for kind, row in page:
        at = row["schedule_slot_at"]
        if at.utcoffset() is None:
            raise ValueError("Missing time zone")
        local = at.astimezone(zone)
        if local.date().isoformat() != row["day"]:
            raise ValueError("Calendar day unavailable")
        handle = row.get("account_handle", handles.get(row["ig_account_id"]))
        slots.append(
            Slot(
                kind=kind,
                local_at=local.isoformat(),
                account=_handle(handle),
            )
        )
    return Forecast(
        timezone=workspace["tz"],
        from_date=today.isoformat(),
        through_date=(until - timedelta(days=1)).isoformat(),
        slots=slots,
        next_offset=end if more and end < HORIZON else None,
        truncated=more and end == HORIZON,
    )


async def activity(session, workspace, args: ActivityRequest) -> Activity:
    """Count transitions by workspace day. Cap debits and planned slots are
    different dates and populations. Group before returning from PostgreSQL,
    then classify with the same movement and evidence rules as Story history.
    """
    ws = str(workspace["id"])
    today, opened = await _dates(session, ws)
    start = max(opened, today - timedelta(days=args.days - 1))
    rows = await readers.rows(
        session,
        f"""
        SELECT {workspaces.LOCAL_DAY_SQL.format(slot="i.entered_state_at", tz="w.tz")},
               i.state, i.published_via, i.publish_step, a.actor_kind, a.from_state,
               count(*) AS n
          FROM post_intents i JOIN workspaces w ON w.id = i.workspace_id
          {owner_inspection.EVIDENCE_JOIN_SQL}
         WHERE i.workspace_id = :ws
           AND i.state IN ('posted', 'failed', 'skipped', 'rejected')
           AND i.entered_state_at >= {workspaces.LOCAL_MIDNIGHT_SQL.format(name="start")}
           AND i.entered_state_at <= now()
         GROUP BY 1,2,3,4,5,6
        """,
        ws=ws,
        start=start,
    )
    days = {
        (start + timedelta(days=index)).isoformat(): Counter()
        for index in range((today - start).days + 1)
    }
    totals = Counter()
    for row in rows:
        if row["state"] != "posted":
            totals[row["state"]] += row["n"]
            continue
        evidence = owner_inspection._evidence(row)
        totals[evidence] += row["n"]
        key = "dry_runs" if evidence == Evidence.SIMULATED else "recorded_posts"
        days[row["day"]][key] += row["n"]

    return Activity(
        timezone=workspace["tz"],
        days=[
            DailyActivity(
                date=day,
                recorded_posts=count["recorded_posts"],
                dry_runs=count["dry_runs"],
            )
            for day, count in days.items()
        ],
        provider_confirmed=totals[Evidence.PROVIDER],
        member_reported=totals[Evidence.MEMBER] + totals[Evidence.MANUAL],
        unverified=totals[Evidence.UNKNOWN],
        failed=totals["failed"],
        skipped=totals["skipped"],
        rejected=totals["rejected"],
    )

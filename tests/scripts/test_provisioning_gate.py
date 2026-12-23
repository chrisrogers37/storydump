"""Provisioning of destinations and sources, EXECUTED — as `svc_ingress`, on the
replayed target schema, with the real clock door as the judge.

**What this file is for, stated so its green cannot be read as more than it
is.** The claim behind this file is not "an INSERT works". It is that a
destination row is *what turns `plan_slot` from built-and-dead into running*.
An INSERT test cannot tell those apart: `ig_accounts` accepts a row with
`next_slot_at` NULL perfectly happily, and `fn_clock_tick` will then never look
at it again. So the assertions below end at the CLOCK — `fn_clock_tick` is
called for real and the `plan_slot` jobs it mints are counted.

The negative control is not synthetic: the shared fixture
(`conftest.seed_workspace_chain`) creates an `ig_accounts` row by raw INSERT,
and that row is invisible to the clock forever. It is asserted here as the
before-state, so the "after" is attributable to the writer rather than to the
tick being called at all.

Roles: writes go through `svc_ingress`, the tick runs as `svc_worker` (the only
login `fn_clock_tick` is granted to), and ground truth is read back as the
schema owner. A single-role version of this file would prove the statements
run, not that a least-privilege identity may run them.

The deployed API connects as `svc_ingress`; the worker connects as
`svc_worker`. The owner role applies schema changes. These tests exercise the
API's row policies and its explicit membership and workspace predicates.
`tenant_resolution.authorize_member` checks both the user and workspace before
a write, and RLS confines the runtime connection to its claimed tenant.

**Not claimed here:** nothing about credentials, Meta, or publishing. A
destination is not a connection — see `provisioning`'s module docstring.
`api_publishing_enabled` is false on these workspaces, as it is by default, so
the intents this schedules are the manual-approval kind and no code path in
this file can reach Instagram.
"""

from __future__ import annotations

import asyncio
import uuid

from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from sqlalchemy import text

from src.services.target import provisioning, scheduling_health, workspaces
from src.services.target.provisioning import ProvisioningRefused
from tests.scripts.conftest import (
    in_tenant,
    _scratch,
    as_user,
    execute,
    fetch_one,
    build_world,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

#: `fn_clock_tick`'s recurring-singleton seam, deliberately EMPTY. The tick
#: mints recurring system jobs too, and this file is about `plan_slot`; an
#: empty registry keeps the counts it returns unambiguous.
NO_RECURRING = '{"v": 1}'
REFRESH_CADENCE = "30 days"


@pytest.fixture(scope="module")
def world(admin_conn, owner_actor):
    """Replayed schema, two seeded workspaces.

    Two, not one, for the reason every tenancy assertion in this tier needs
    two: "the row landed in workspace A" is only a claim if there was a
    workspace B it could have landed in instead.
    """
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        stream = build_world(db, owner_actor, admin_conn)
        conn = psycopg2.connect(stream)
        try:
            a = seed_workspace_chain(conn, "prov-a")
            b = seed_workspace_chain(conn, "prov-b")
        finally:
            conn.close()
        yield {
            "stream": stream,
            "ingress": as_user(db, "svc_ingress"),
            "worker": as_user(db, "svc_worker"),
            "a": a,
            "b": b,
        }
    finally:
        gen.close()


# --- drivers -----------------------------------------------------------------


def destination(world, *, ids=None, ref: str, handle=None, schedule=True):
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: provisioning.create_destination(
                s,
                workspace_id=str(ids["ws"]),
                provider_account_ref=ref,
                handle=handle,
                schedule=schedule,
            ),
        )
    )


def connect(world, *, ids=None, ref: str, handle=None):
    """A workspace-level connect: what the Instagram callback does when the
    state pinned no destination."""
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: provisioning.connect_destination(
                s,
                workspace_id=str(ids["ws"]),
                provider_account_ref=ref,
                handle=handle,
            ),
        )
    )


def disable(world, *, ids=None, account_id: str):
    """Remove, as the `disable_account` executor performs it."""
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: provisioning.disable_destination(
                s, workspace_id=str(ids["ws"]), ig_account_id=account_id
            ),
        )
    )


def source(world, *, ids=None, folder: str, root_name=None):
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: provisioning.get_or_create_media_source(
                s,
                workspace_id=str(ids["ws"]),
                folder_ref=folder,
                root_name=root_name,
            ),
        )
    )


def tick(world, *, budget: int = 50) -> int:
    """One real `fn_clock_tick` as `svc_worker`. Returns `o_slot_jobs`."""
    row = fetch_one(
        world["worker"],
        "SELECT o_slot_jobs FROM fn_clock_tick(%s, %s::interval, %s::jsonb)",
        (budget, REFRESH_CADENCE, NO_RECURRING),
    )
    return int(row[0])


def _owner(world, sql: str, params=()):
    return fetch_one(world["stream"], sql, params)


#: The schedule a back-date walks: `eff(tz, hs, he, ppd, inst)` for the account
#: `%(id)s` and the instant `%(at)s`, each setting the account's own or else its
#: workspace's, as `fn_clock_tick` resolves them.
_EFF = """
eff AS (
  SELECT COALESCE(a.tz, w.tz) AS tz,
         COALESCE(a.posting_hours_start, w.posting_hours_start) AS hs,
         COALESCE(a.posting_hours_end, w.posting_hours_end) AS he,
         COALESCE(a.posts_per_day, w.posts_per_day) AS ppd,
         CAST(%(at)s AS timestamptz) AS inst
    FROM ig_accounts a JOIN workspaces w ON w.id = a.workspace_id
   WHERE a.id = %(id)s
)"""

#: The latest slot of the account's schedule at or before the instant, walked
#: slot by slot with `fn_next_slot` from two days before it.
_BACKDATE = f"""
WITH RECURSIVE {_EFF}, grid(at) AS (
  SELECT fn_next_slot(inst - interval '2 days', tz, hs, he, ppd) FROM eff
  UNION ALL
  SELECT fn_next_slot(grid.at, eff.tz, eff.hs, eff.he, eff.ppd)
    FROM grid, eff
   WHERE grid.at <= eff.inst
)
SELECT max(grid.at) FROM grid, eff WHERE grid.at <= eff.inst
"""


def _make_due(world, account_id: str) -> None:
    """Back-date the cursor so the next tick finds this account due.

    This does NOT weaken the claim, and the distinction matters: the writer's
    job is to put a real value in `next_slot_at`, and `fn_next_slot` correctly
    returns a FUTURE slot — a destination created at 10:00 is due at its next
    posting slot, not immediately. Back-dating tests reachability given a
    value. The rows that have NO value are tested unchanged, and no amount of
    waiting or back-dating can help them, which is exactly the point.

    The back-date is a slot of the account's own schedule, the latest at or
    before now (`_BACKDATE`). The tick that plans it moves the cursor to the
    next slot, which is after now, so a second tick finds nothing for the
    account at any time of day (short of a slot falling in the moment between
    this back-date and the tick). A time off the schedule does not do that: a
    minute ago, in the minute after the day's first slot, is before that slot,
    so the tick moves the cursor onto it and the account is due again.
    """
    conn = psycopg2.connect(world["stream"])
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                f"UPDATE ig_accounts SET next_slot_at = ({_BACKDATE}) WHERE id = %(id)s",
                {"id": account_id, "at": "now"},
            )
        conn.commit()
    finally:
        conn.close()


def _slot_jobs(world, account_id: str) -> int:
    """The `plan_slot` jobs minted for one account, which a test about it counts rather than the tick's total."""
    return _owner(
        world,
        "SELECT count(*) FROM jobs WHERE kind = 'plan_slot' AND serialization_key = %s",
        (f"acct:{account_id}",),
    )[0]


def _force_state(world, table: str, row_id: str, state: str) -> None:
    """Put a row into *state* by hand — the fixture for an edge the drivers
    above cannot reach (an offboarding workspace, a disabled destination)."""
    conn = psycopg2.connect(world["stream"])
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(f"UPDATE {table} SET state = %s WHERE id = %s", (state, row_id))
        conn.commit()
    finally:
        conn.close()


def _pause_workspace(world, ws_id: str, paused: bool) -> None:
    """Pause or resume a workspace by hand, as `_force_state` puts a row in a
    state: the edge the clock reads (`NOT w.is_paused`), with no service call
    in between."""
    conn = psycopg2.connect(world["stream"])
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE workspaces SET is_paused = %s WHERE id = %s", (paused, ws_id)
            )
        conn.commit()
    finally:
        conn.close()


def _ref(tag: str) -> str:
    return f"17841{uuid.uuid4().hex[:12]}-{tag}"


# --- the before-state: what a raw INSERT leaves behind ------------------------


class TestTheGapThisCloses:
    def test_the_fixtures_own_account_is_invisible_to_the_clock(self, world):
        """The negative control, and it is not synthetic.

        `conftest.seed_intent_chain` creates its `ig_accounts` row by raw
        INSERT. That row has a NULL cursor, so `fn_clock_tick` cannot see it
        however often it runs — asserted rather than described.
        """
        row = _owner(
            world,
            "SELECT next_slot_at FROM ig_accounts WHERE id = %s",
            (str(world["a"]["iga"]),),
        )
        assert row[0] is None

        # And the clock agrees: with only NULL-cursor accounts present, a real
        # tick mints nothing at all.
        assert tick(world) == 0


# --- destinations ------------------------------------------------------------


class TestADestinationIsScheduledIntoExistence:
    def test_the_row_lands_with_a_seeded_cursor(self, world):
        ref = _ref("lands")
        account_id, created = destination(world, ref=ref, handle="thehandle")
        assert created is True

        row = _owner(
            world,
            "SELECT workspace_id, provider_account_ref, handle, state, next_slot_at"
            "  FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert str(row[0]) == str(world["a"]["ws"])
        assert row[1] == ref
        assert row[2] == "thehandle"
        assert row[3] == "active"
        # THE assertion this whole build exists for.
        assert row[4] is not None, "next_slot_at was not seeded — plan_slot stays dead"

    def test_the_seeded_cursor_is_a_real_slot_not_a_sentinel(self, world):
        """Within a day, and in the future.

        A writer that "seeded" the cursor with `now()` or epoch would pass a
        NOT NULL check and then post immediately or never, so the value is
        asserted to be a plausible slot rather than merely present.
        """
        account_id, _ = destination(world, ref=_ref("slot"))
        row = _owner(
            world,
            "SELECT next_slot_at > now() AS future,"
            "       next_slot_at < now() + interval '1 day' AS soon"
            "  FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert row[0] is True, "the seeded slot is in the past"
        assert row[1] is True, "the seeded slot is more than a day out"

    def test_the_clock_mints_a_plan_slot_job_for_it(self, world):
        """END TO END: the destination is what makes `plan_slot` reachable.

        Before, the tick mints nothing (the class above). Here the same real
        door, called the same way, mints exactly one job — and the job names
        THIS account, so the count is not being satisfied by something else in
        the database.
        """
        ref = _ref("tick")
        account_id, _ = destination(world, ref=ref)
        _make_due(world, account_id)

        tick(world)
        assert _slot_jobs(world, account_id) == 1

        row = _owner(
            world,
            "SELECT kind, lane, serialization_key, payload->>'ig_account_id'"
            "  FROM jobs WHERE payload->>'ig_account_id' = %s",
            (account_id,),
        )
        assert row[0] == "plan_slot"
        assert row[1] == "bulk"
        assert row[2] == f"acct:{account_id}"

    def test_the_cursor_advances_rather_than_repeating(self, world):
        """A tick that did not advance the cursor would mint a plan_slot job
        every tick forever. The advance is `fn_clock_tick`'s, not this
        module's, but a destination that could not be advanced would be a
        destination this writer seeded wrongly."""
        account_id, _ = destination(world, ref=_ref("advance"))
        _make_due(world, account_id)
        tick(world)
        assert _slot_jobs(world, account_id) == 1
        # Immediately again: the cursor moved forward, so nothing new is due.
        tick(world)
        assert _slot_jobs(world, account_id) == 1

    def test_schedule_false_leaves_it_permanently_invisible(self, world):
        """The opt-out, and the proof that seeding is the load-bearing part.

        A parked destination is a real row that the clock can never reach —
        which is the same state the raw-INSERT rows are in, chosen on purpose
        this time.
        """
        account_id, created = destination(world, ref=_ref("parked"), schedule=False)
        assert created is True
        row = _owner(
            world, "SELECT next_slot_at FROM ig_accounts WHERE id = %s", (account_id,)
        )
        assert row[0] is None
        tick(world)
        assert _slot_jobs(world, account_id) == 0


#: The instants the back-date is checked at, each with the slot it must be on
#: the fixture workspace's default schedule (UTC, posting from 14:00 to 02:00,
#: three slots a day: 14:00, 18:00 and 22:00): the day's first slot, the second
#: before it and the minute after it, the day's other slots, and times outside
#: the posting window.
BACKDATE_INSTANTS = [
    ("2026-10-26T13:59:59Z", "2026-10-25T22:00:00Z"),
    ("2026-10-26T14:00:00Z", "2026-10-26T14:00:00Z"),
    ("2026-10-26T14:00:15Z", "2026-10-26T14:00:00Z"),
    ("2026-10-26T14:00:45Z", "2026-10-26T14:00:00Z"),
    ("2026-10-26T16:30:00Z", "2026-10-26T14:00:00Z"),
    ("2026-10-26T18:00:30Z", "2026-10-26T18:00:00Z"),
    ("2026-10-26T22:00:00Z", "2026-10-26T22:00:00Z"),
    ("2026-10-27T02:00:00Z", "2026-10-26T22:00:00Z"),
    ("2026-10-27T09:00:00Z", "2026-10-26T22:00:00Z"),
]


class TestTheBackdateIsPlannedOnce:
    @pytest.mark.parametrize(
        ("at", "slot"), BACKDATE_INSTANTS, ids=[at for at, _ in BACKDATE_INSTANTS]
    )
    def test_a_tick_at_the_instant_plans_the_backdate_once(self, world, at, slot):
        """`_make_due`'s back-date at an instant is the schedule's latest slot
        at or before it, and the slot after that is later than the instant, so
        one tick plans the account and the next finds nothing for it. The
        tick's clock cannot be set, so this checks the back-date's query
        and the tick's own slot arithmetic (`fn_next_slot`) at fixed instants;
        it does not run a tick at them."""
        row = _owner(
            world,
            f"WITH {_EFF}, backdate(at) AS ({_BACKDATE})"
            " SELECT backdate.at,"
            "        fn_next_slot(backdate.at, eff.tz, eff.hs, eff.he, eff.ppd)"
            "          > eff.inst"
            "   FROM backdate, eff",
            {"id": str(world["a"]["iga"]), "at": at},
        )
        assert row[0] == datetime.fromisoformat(slot.replace("Z", "+00:00")), (
            "the back-date is not the schedule's latest slot at or before the instant"
        )
        assert row[1] is True, (
            "the back-date's next slot is due at the instant too, so a second"
            " tick would plan the account again"
        )


# --- the first slot, at a time the test sets ----------------------------------


@pytest.fixture(scope="module")
def set_clock(world):
    """A `now()` that answers the time a test sets. A session finds it only when
    its search path names this schema before `pg_catalog` (`_cursor_at`)."""
    execute(
        world["stream"],
        "CREATE SCHEMA set_clock;"
        " CREATE FUNCTION set_clock.now() RETURNS timestamptz LANGUAGE sql STABLE"
        "   AS $$ SELECT current_setting('set_clock.now')::timestamptz $$;"
        " GRANT USAGE ON SCHEMA set_clock TO svc_ingress",
    )


def _cursor_at(world, ids, at: str, write) -> datetime:
    """Where *write* puts its account's cursor when the clock says *at*. The
    write is taken back: other tests tick the real clock, and to it an account
    left on that day would be due."""

    async def go(session):
        await session.execute(
            text(
                "SELECT set_config('search_path', 'set_clock, pg_catalog, public', true),"
                "       set_config('set_clock.now', :at, true)"
            ),
            {"at": at},
        )
        async with session.begin_nested() as written:
            account_id, _ = await write(session)
            cursor = await session.scalar(
                text("SELECT next_slot_at FROM ig_accounts WHERE id = :id"),
                {"id": account_id},
            )
            await written.rollback()
        return cursor

    return asyncio.run(
        in_tenant(world["ingress"], str(ids["ws"]), str(ids["user"]), go)
    )


def _put_on(world, table: str, row_id, schedule) -> None:
    """Give a workspace or an account *schedule* for its own."""
    execute(
        world["stream"],
        "SET app.actor_kind = 'migration';"
        f" UPDATE {table} SET tz = %s, posting_hours_start = %s,"
        " posting_hours_end = %s, posts_per_day = %s WHERE id = %s",
        (*schedule, row_id),
    )


def _workspace_on(world, schedule) -> dict:
    """A workspace that posts on *schedule*, with an account in it."""
    conn = psycopg2.connect(world["stream"])
    try:
        ids = seed_workspace_chain(conn, "first-slot")
    finally:
        conn.close()
    _put_on(world, "workspaces", ids["ws"], schedule)
    return ids


UTC_EVENINGS = ("UTC", 14, 2)
NY_NIGHTS = ("America/New_York", 22, 10)
#: A schedule that has none of the first slots below.
ALL_DAY = ("UTC", 0, 0, 50)

#: A schedule (zone, first hour, last hour, slots a day), the time an account is
#: connected, and its first slot from then on.
FIRST_SLOTS = {
    "three-a-day": (
        (*UTC_EVENINGS, 3),
        "2026-10-26T20:30+00:00",
        "2026-10-26T22:00+00:00",
    ),
    "a-minute-before": (
        (*UTC_EVENINGS, 3),
        "2026-10-26T21:59+00:00",
        "2026-10-26T22:00+00:00",
    ),
    "on-the-minute": (
        (*UTC_EVENINGS, 3),
        "2026-10-26T22:00+00:00",
        "2026-10-26T22:00+00:00",
    ),
    "one-a-day": (
        (*UTC_EVENINGS, 1),
        "2026-10-26T20:30+00:00",
        "2026-10-27T14:00+00:00",
    ),
    "hours-over-midnight": (
        (*NY_NIGHTS, 3),
        "2026-10-27T00:30-04:00",
        "2026-10-27T02:00-04:00",
    ),
    # There is no 2:00 that night. Its slot comes at 3:00.
    "the-clocks-go-forward": (
        (*NY_NIGHTS, 3),
        "2026-03-08T00:30-05:00",
        "2026-03-08T03:00-04:00",
    ),
    # 1:00 comes twice that night. Its slot is the second.
    "the-clocks-go-back": (
        (*NY_NIGHTS, 4),
        "2026-11-01T01:30-04:00",
        "2026-11-01T01:00-05:00",
    ),
}


@pytest.mark.parametrize(
    "schedule, at, first", list(FIRST_SLOTS.values()), ids=list(FIRST_SLOTS)
)
class TestTheFirstSlotIsTheVeryNext:
    """An account that is connected starts at its first slot from then on, a new
    one and one that comes back. `fn_next_slot` rounds to the nearest slot, so
    asked for that moment it can pass over a slot less than half a gap ahead."""

    def test_a_new_account(self, world, set_clock, schedule, at, first):
        """On its workspace's schedule, not on the one the account beside it has."""
        ids = _workspace_on(world, schedule)
        _put_on(world, "ig_accounts", ids["iga"], ALL_DAY)

        cursor = _cursor_at(
            world,
            ids,
            at,
            lambda s: provisioning.create_destination(
                s, workspace_id=str(ids["ws"]), provider_account_ref=_ref("first")
            ),
        )

        assert cursor == datetime.fromisoformat(first)

    @pytest.mark.parametrize("parked", ["reauth_required", "disabled"])
    def test_an_account_that_comes_back(
        self, world, set_clock, schedule, at, first, parked
    ):
        """On its own schedule, not on its workspace's."""
        ids = _workspace_on(world, ALL_DAY)
        ref = _ref("back")
        account_id, _ = destination(world, ids=ids, ref=ref)
        _put_on(world, "ig_accounts", account_id, schedule)
        _force_state(world, "ig_accounts", account_id, parked)

        cursor = _cursor_at(
            world,
            ids,
            at,
            lambda s: provisioning.connect_destination(
                s,
                workspace_id=str(ids["ws"]),
                provider_account_ref=ref,
                handle=None,
            ),
        )

        assert cursor == datetime.fromisoformat(first)


class TestDestinationsAreIdempotentAndTenantBound:
    def test_the_same_handle_twice_is_one_destination(self, world):
        """Two rows for one real Instagram feed would be two schedules posting
        to it — the failure this idempotency exists to prevent, not a tidiness
        preference."""
        ref = _ref("twice")
        first, created_first = destination(world, ref=ref)
        second, created_second = destination(world, ref=ref)
        assert created_first is True
        assert created_second is False
        assert first == second

        row = _owner(
            world,
            "SELECT count(*) FROM ig_accounts"
            " WHERE workspace_id = %s AND provider_account_ref = %s",
            (str(world["a"]["ws"]), ref),
        )
        assert row[0] == 1

    def test_a_repeat_does_not_reseed_the_cursor(self, world):
        """Re-adding an existing destination must not move its schedule. A
        writer that reseeded on conflict would let anyone reset a live posting
        cadence by adding the handle again."""
        ref = _ref("noreseed")
        account_id, _ = destination(world, ref=ref)
        before = _owner(
            world, "SELECT next_slot_at FROM ig_accounts WHERE id = %s", (account_id,)
        )[0]
        _make_due(world, account_id)
        destination(world, ref=ref)
        after = _owner(
            world, "SELECT next_slot_at FROM ig_accounts WHERE id = %s", (account_id,)
        )[0]
        assert after != before, "sanity: the back-date should still be in place"
        assert after < before, "the repeat reseeded the cursor"

    def test_a_repeat_does_not_blank_a_handle_we_already_had(self, world):
        ref = _ref("keephandle")
        account_id, _ = destination(world, ref=ref, handle="original")
        destination(world, ref=ref, handle=None)
        row = _owner(
            world, "SELECT handle FROM ig_accounts WHERE id = %s", (account_id,)
        )
        assert row[0] == "original"

    def test_the_same_handle_in_another_workspace_is_another_destination(self, world):
        """Independent connections: the same real account in two workspaces is
        two rows, and this pins that the writer implements the DDL's choice
        rather than a global uniqueness nobody asked for."""
        ref = _ref("shared")
        in_a, _ = destination(world, ids=world["a"], ref=ref)
        in_b, _ = destination(world, ids=world["b"], ref=ref)
        assert in_a != in_b

    def test_a_destination_is_not_visible_from_the_other_tenant(self, world):
        """RLS, asserted through the production role rather than assumed."""
        ref = _ref("isolated")
        account_id, _ = destination(world, ids=world["a"], ref=ref)

        async def read(session):
            return (
                await session.execute(
                    text("SELECT count(*) FROM ig_accounts WHERE id = :id"),
                    {"id": account_id},
                )
            ).scalar()

        seen = asyncio.run(
            in_tenant(
                world["ingress"],
                str(world["b"]["ws"]),
                str(world["b"]["user"]),
                read,
            )
        )
        assert seen == 0


class TestATypedHandleBecomesADestination:
    """— the settings form's path. It has no Meta id to send, so the port
    derives a provisional reference. Everything here is about what LANDS."""

    def test_a_handle_alone_creates_a_scheduled_destination(self, world):
        account_id, created = destination(world, ref=None, handle="@TheHandle")
        assert created is True

        row = _owner(
            world,
            "SELECT provider_account_ref, handle, state, next_slot_at"
            "  FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        # NAMESPACED, not the bare handle: shape (b). Bare, the day OAuth
        # supplies the real Meta id the same feed arrives under a second
        # reference — two destinations, two schedules, one Instagram account.
        assert row[0] == "manual:thehandle"
        # The display column keeps the caller's casing; the `@` does not survive.
        assert row[1] == "TheHandle"
        assert row[2] == "active"
        # Creating a destination is what SCHEDULES it. Without this the clock
        # cannot see the row at all and the whole path is inert.
        assert row[3] is not None, "next_slot_at was not seeded"

    def test_two_spellings_of_one_handle_are_ONE_destination(self, world):
        """The reason `manual_ref_for` case-folds. `uq_ig_account_live` is a
        byte comparison, so without folding this is two schedules against one
        real Instagram feed — the exact failure the index exists to prevent."""
        first, created_first = destination(world, ref=None, handle="@Repeated")
        second, created_second = destination(world, ref=None, handle="repeated")

        assert created_first is True
        assert created_second is False
        assert second == first

    def test_an_explicit_reference_still_wins_over_a_handle(self, world):
        """The OAuth path is untouched: a caller holding a real Meta id is
        never second-guessed, and the handle is stored as the display value."""
        ref = _ref("explicit")
        account_id, _ = destination(world, ref=ref, handle="thehandle")

        row = _owner(
            world,
            "SELECT provider_account_ref, handle FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert row[0] == ref
        assert row[1] == "thehandle"

    def test_a_typed_handle_is_pickable_by_the_clock(self, world):
        """End to end, and the point of the whole build: a destination created
        from a typed handle is one `plan_slot` the dispatcher can mint.

        Asserted against THIS account's own job rather than the tick's count. A
        count is order-coupled to every other tick in the module and cannot tell
        "my row minted" from "somebody's did"."""
        account_id, _ = destination(world, ref=None, handle="clockvisible")
        _make_due(world, account_id)
        tick(world)

        assert _slot_jobs(world, account_id) == 1, (
            "the clock minted no plan_slot for the typed handle"
        )

    def test_an_explicit_reference_is_not_gated_by_its_display_handle(self, world):
        """An explicit reference wins for validation as well as for storage:
        the handle is normalised only on the manual branch, so a decorative
        display column cannot refuse an identity-bearing create whose identity
        came from OAuth."""
        ref = _ref("decorative")
        account_id, created = destination(world, ref=ref, handle="two words")

        assert created is True
        row = _owner(
            world,
            "SELECT provider_account_ref, handle FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert row[0] == ref
        # Stored as given: on this path the handle is decorative and the port
        # does not own its shape.
        assert row[1] == "two words"


class TestDestinationRefusals:
    @pytest.mark.parametrize("bad", ["", "   ", None, 17841, {"a": 1}])
    def test_a_missing_reference_is_refused_by_name(self, world, bad):
        """With no handle supplied's derivation never applies: every
        one of these lands on `account_ref_from`, so a caller who supplies
        nothing sees `account_ref_required`."""
        with pytest.raises(ProvisioningRefused) as exc:
            destination(world, ref=bad)
        assert exc.value.reason == "account_ref_required"

    def test_a_malformed_reference_beside_a_handle_is_REFUSED_not_derived(self, world):
        """The branch tests whether a reference was SUPPLIED, never whether it
        is well-formed. An unquoted Meta id is an ordinary JSON mistake, and a
        shape test here would silently derive `manual:<handle>` for a caller who
        plainly meant to send a real id — while refusing a too-long string on
        the same path, two answers to one class of error."""
        with pytest.raises(ProvisioningRefused) as exc:
            destination(world, ref=17841, handle="thehandle")
        assert exc.value.reason == "account_ref_required"

    def test_a_handle_refusal_escapes_before_any_sql_runs(self, world):
        """ONE case, deliberately. `handle_from`'s whole table is pinned at the
        unit tier; what this tier adds is the single fact that a refusal
        propagates out of `create_destination` rather than reaching Postgres,
        and one case proves that."""
        with pytest.raises(ProvisioningRefused) as exc:
            destination(world, ref=None, handle="two words")
        assert exc.value.reason == "handle_malformed"

    def test_an_absurd_reference_is_refused_by_name(self, world):
        with pytest.raises(ProvisioningRefused) as exc:
            destination(world, ref="1" * 300)
        assert exc.value.reason == "account_ref_too_long"

    def test_surrounding_whitespace_does_not_fork_a_destination(self, world):
        """`uq_ig_account_live` is exact, so `"123 "` and `"123"` would be two
        destinations for one feed. Proven at the DATABASE, not just in the
        parser: the second call must find the first row."""
        ref = _ref("trim")
        first, _ = destination(world, ref=ref)
        second, created = destination(world, ref=f"  {ref}  ")
        assert second == first
        assert created is False


# --- sources -----------------------------------------------------------------


class TestSourcesLandInTheShapeTheSchemaDocuments:
    def test_the_row_lands_with_the_documented_config(self, world):
        folder = f"folder-{uuid.uuid4().hex[:8]}"
        source_id, created = source(world, folder=folder, root_name="Stories")
        assert created is True
        row = _owner(
            world,
            "SELECT provider, config->>'v', config->>'folder_ref',"
            "       config->>'root_name', state, next_sync_at"
            "  FROM media_sources WHERE id = %s",
            (source_id,),
        )
        assert row[0] == "gdrive"
        assert row[1] == "1"
        assert row[2] == folder
        assert row[3] == "Stories"
        assert row[4] == "active"
        # Not due: the Drive seam is what schedules a first ingest, and
        # a source that queued a sync nothing can run would park a job forever.
        assert row[5] is None

    def test_a_pasted_folder_url_is_the_same_source_as_its_bare_id(self, world):
        """The parser is load-bearing at the DATABASE, not only in isolation:
        two spellings of one folder must not become two sources ingesting it
        twice."""
        folder = f"folder-{uuid.uuid4().hex[:8]}"
        bare, created_first = source(world, folder=folder)
        pasted, created_second = source(
            world, folder=f"https://drive.google.com/drive/folders/{folder}?usp=sharing"
        )
        assert created_first is True
        assert created_second is False
        assert pasted == bare

    def test_the_same_folder_in_another_workspace_is_another_source(self, world):
        folder = f"folder-{uuid.uuid4().hex[:8]}"
        in_a, _ = source(world, ids=world["a"], folder=folder)
        in_b, _ = source(world, ids=world["b"], folder=folder)
        assert in_a != in_b

    @pytest.mark.parametrize(
        "bad", ["", "   ", None, 12, "https://drive.google.com/drive/folders/"]
    )
    def test_a_missing_folder_is_refused_by_name(self, world, bad):
        with pytest.raises(ProvisioningRefused) as exc:
            source(world, folder=bad)
        assert exc.value.reason == "folder_required"

    def test_a_source_is_not_visible_from_the_other_tenant(self, world):
        folder = f"folder-{uuid.uuid4().hex[:8]}"
        source_id, _ = source(world, ids=world["a"], folder=folder)

        async def read(session):
            return (
                await session.execute(
                    text("SELECT count(*) FROM media_sources WHERE id = :id"),
                    {"id": source_id},
                )
            ).scalar()

        seen = asyncio.run(
            in_tenant(
                world["ingress"], str(world["b"]["ws"]), str(world["b"]["user"]), read
            )
        )
        assert seen == 0


# ---: the sources payload can say whether a source is CONNECTED ---------


def _sources(world, ids=None):
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: workspaces.list_sources(s, workspace_id=str(ids["ws"])),
        )
    )


def _credential(world, *, state="active", expires_at=None, ids=None):
    """Set the WORKSPACE's gdrive credential straight in — one row per
    workspace (workspace Drive grant, `uq_credential_per_workspace`), so this upserts: each test
    below puts the workspace's grant in the state it needs."""
    ids = ids or world["a"]

    async def go(s):
        await s.execute(
            text(
                "INSERT INTO oauth_credentials"
                " (workspace_id, provider, encrypted_payload, state, expires_at)"
                " VALUES (:ws, 'gdrive', :payload, :state, :exp)"
                " ON CONFLICT (workspace_id, provider)"
                "   WHERE ig_account_id IS NULL AND media_source_id IS NULL"
                " DO UPDATE SET state = EXCLUDED.state, expires_at = EXCLUDED.expires_at,"
                "               encrypted_payload = EXCLUDED.encrypted_payload"
            ),
            {
                "ws": str(ids["ws"]),
                "payload": "not-a-real-token",
                "state": state,
                "exp": expires_at,
            },
        )

    asyncio.run(in_tenant(world["ingress"], str(ids["ws"]), str(ids["user"]), go))


def _drive(world, ids=None) -> dict:
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: workspaces.drive_status(s, workspace_id=str(ids["ws"])),
        )
    )


class TestTheWorkspaceDriveStatus:
    """The WORKSPACE answers "is Google connected" (workspace Drive grant):
    one grant, every folder under it. `media_sources.state` still cannot
    answer it — a folder picked and then paused is `paused`, a healthy one
    `active` — and the source list does not pretend to: it carries the
    folder, and `drive_status` carries the grant."""

    def test_a_workspace_with_no_grant_reads_none(self, world):
        b = world["b"]
        assert _drive(world, b) == {"status": "none", "connected_at": None}

    def test_a_grant_reads_active_and_carries_when_it_was_granted(self, world):
        _credential(world)
        status = _drive(world)
        assert status["status"] == "active" and status["connected_at"] is not None

    def test_a_past_access_token_expiry_still_reads_active(self, world):
        """For `gdrive`, `expires_at` is the ACCESS token's hourly
        expiry and the read door refreshes it on demand, so the projection
        reads `state` alone — a grant whose token lapsed is still connected.
        (The Instagram projection keeps its expiry clause: its refresh is the
        clock's.)"""
        _credential(
            world,
            state="active",
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        assert _drive(world)["status"] == "active"

    def test_a_null_expiry_is_not_an_expiry(self, world):
        _credential(world, state="active", expires_at=None)
        assert _drive(world)["status"] == "active"

    def test_a_revoked_grant_reads_revoked_not_none(self, world):
        """Revoked and never-connected are different user actions — reconnect
        versus connect — and collapsing them is the defect this field fixes."""
        _credential(world, state="revoked")
        assert _drive(world)["status"] == "revoked"

    def test_the_source_list_carries_the_folder_and_no_credential(self, world):
        _credential(world, state="active")
        sid, _ = source(world, folder="stat-folder")
        row = next(r for r in _sources(world) if str(r["id"]) == str(sid))
        assert row["folder_ref"] == "stat-folder"
        assert "folder_name" in row
        assert "credential_status" not in row and "credential_connected_at" not in row

    def test_no_token_or_envelope_is_ever_returned(self, world):
        _credential(world, state="active")
        for row in [_drive(world)] + _sources(world):
            assert "encrypted_payload" not in row
            assert not any("not-a-real-token" == str(v) for v in row.values())


# ---: is scheduling still advancing? -----------------------------------


def _rewind(world, account_id, *, hours):
    """Put a cursor in the past — the footprint a stopped advance leaves,
    whatever stopped it. Written directly because no code path produces it:
    every writer of `next_slot_at` in the schema ADVANCES it."""
    ids = world["a"]

    async def go(s):
        await s.execute(
            text(
                "UPDATE ig_accounts SET next_slot_at = now() - make_interval(hours => :h)"
                " WHERE id = :a AND workspace_id = :ws"
            ),
            {"h": hours, "a": str(account_id), "ws": str(ids["ws"])},
        )

    asyncio.run(in_tenant(world["ingress"], str(ids["ws"]), str(ids["user"]), go))


def _set_state(world, account_id, state):
    ids = world["a"]

    async def go(s):
        await s.execute(
            text(
                "UPDATE ig_accounts SET state = :st"
                " WHERE id = :a AND workspace_id = :ws"
            ),
            {"st": state, "a": str(account_id), "ws": str(ids["ws"])},
        )

    asyncio.run(in_tenant(world["ingress"], str(ids["ws"]), str(ids["user"]), go))


def _lag(world, ids=None):
    ids = ids or world["a"]
    return asyncio.run(
        in_tenant(
            world["ingress"],
            str(ids["ws"]),
            str(ids["user"]),
            lambda s: scheduling_health.scheduling_lag(s),
        )
    )


class TestSchedulingLagSeesBothOutageShapes:
    """The scheduling-lag detector, gated against the two outage shapes.

    They have OPPOSITE mechanisms — a dead worker, and a live worker
    whose every tick aborts — and exactly one observable in common, which is
    what these pin. A test that only reproduces one of them would certify the
    detector that misses the other, which is the whole failure mode here.
    """

    def test_a_fresh_destination_is_not_stalled(self, world):
        """The positive control. `create_destination` seeds a cursor in the
        FUTURE, so a healthy estate reads zero — and a detector that always
        alarmed would pass every test below without this one."""
        before = _lag(world)["stalled"]
        destination(world, ref="lag-fresh")
        # A DELTA, for the same reason the non-active test needs one: the
        # fixture is module-scoped, so a sibling that rewinds a cursor leaves
        # a stalled row behind, and an absolute `== 0` would pass when this
        # class runs ALONE and fail in the full gate.
        assert _lag(world)["stalled"] == before

    def test_a_cursor_left_in_the_past_is_stalled(self, world):
        """The shape BOTH outages produce, and the only thing they share.

        Whatever stops the advance — a dead worker or a tick that runs
        and aborts — the cursor sits due and unmoved. This asserts the
        footprint, not either cause, which is why one test covers both.
        """
        acct = destination(world, ref="lag-stalled")[0]
        _rewind(world, acct, hours=3)
        lag = _lag(world)
        assert lag["stalled"] >= 1
        assert lag["max_lag_seconds"] >= 3 * 3600 - 60

    def test_a_non_active_account_is_not_stalled(self, world):
        """`fn_clock_tick` only selects `state = 'active'`, so an account in any
        other state is not owed a tick and must not read as an outage —
        otherwise every deliberately disabled account is a permanent false
        alarm and someone eventually silences the check, taking the real
        signal with it.

        `disabled`, not `paused`: `ck_ig_accounts_state` admits
        active | reauth_required | disabled | moved. `paused` is
        `media_sources`' vocabulary; the two tables do not share one.
        """
        acct = destination(world, ref="lag-paused")[0]
        _rewind(world, acct, hours=5)
        before = _lag(world)["stalled"]
        _set_state(world, acct, "disabled")
        after = _lag(world)["stalled"]
        # A DELTA, not an absolute: the fixture is module-scoped so earlier
        # tests leave stalled accounts behind, and `scheduling_lag` returns
        # aggregates with no identifiers by design. An absolute `== 0` here
        # would be a tautology dressed as an assertion.
        assert after == before - 1

    def test_a_paused_workspaces_account_is_not_stalled(self, world):
        """`fn_clock_tick` advances only the accounts of an active, unpaused
        workspace, so a paused workspace's due cursor is not owed a tick and
        must not read as an outage: pausing the only workspace would page
        STALLED on its first reading and every 6 h after.

        Deltas, as above. While the workspace is paused, leaving one of its
        cursors due changes nothing. Once it is resumed, every one of its
        accounts counts again, that cursor among them: the control.
        """
        acct = destination(world, ref="lag-workspace-paused")[0]
        ws = str(world["a"]["ws"])
        unpaused = _lag(world)["stalled"]
        _pause_workspace(world, ws, True)
        try:
            before = _lag(world)["stalled"]
            _rewind(world, acct, hours=5)
            assert _lag(world)["stalled"] == before
        finally:
            _pause_workspace(world, ws, False)
        assert _lag(world)["stalled"] == unpaused + 1

    def test_it_distinguishes_nothing_stalled_from_nothing_to_stall(self, world):
        """An estate with no active accounts is healthy AND unmonitorable, and
        those must not read the same. `accounts_active` is what tells them
        apart — without it a zero is ambiguous in the reassuring direction."""
        lag = _lag(world)
        assert "accounts_active" in lag
        assert lag["accounts_active"] >= 1


class TestConnectingAdoptsOrCreates:
    """Destinations are added by CONNECTING. The identity Instagram returns
    lands on the one row this account already has in the workspace, or
    becomes a new scheduled destination under its real id — never a second
    row for one feed."""

    def test_a_fresh_account_becomes_a_scheduled_destination_under_its_real_id(
        self, world
    ):
        ref = _ref("fresh")
        account_id, created = connect(world, ref=ref, handle="Fresh")
        assert created is True
        row = _owner(
            world,
            "SELECT provider_account_ref, handle, state, next_slot_at"
            "  FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert row[0] == ref
        assert row[1] == "Fresh"
        assert row[2] == "active"
        assert row[3] is not None, "a connected destination must be scheduled"

    def test_a_typed_handle_is_adopted_and_flipped_to_the_real_id(self, world):
        typed, _ = destination(world, ref=None, handle="@Example.Brand")
        ref = _ref("adopt")
        account_id, created = connect(world, ref=ref, handle="example.brand")
        assert (account_id, created) == (typed, False)
        row = _owner(
            world,
            "SELECT provider_account_ref, handle FROM ig_accounts WHERE id = %s",
            (account_id,),
        )
        assert row == (ref, "example.brand")
        live = _owner(
            world,
            "SELECT count(*) FROM ig_accounts WHERE workspace_id = %s"
            "   AND state <> 'moved'"
            "   AND provider_account_ref IN (%s, 'manual:example.brand')",
            (str(world["a"]["ws"]), ref),
        )
        assert live[0] == 1

    def test_connecting_the_same_account_twice_is_one_destination(self, world):
        ref = _ref("twice")
        first, created_first = connect(world, ref=ref, handle="Twice")
        second, created_second = connect(world, ref=ref, handle="Twice")
        assert first == second
        assert (created_first, created_second) == (True, False)

    def test_a_workspace_that_is_closing_refuses_a_new_destination(self, world):
        """The guard the pinned path gets from `attach_connected_identity`'s
        WHERE, on the create path too: a state issued before an offboard must
        not land a destination (and then a credential) in a workspace being
        deleted."""
        _force_state(world, "workspaces", str(world["b"]["ws"]), "offboarding")
        try:
            ref = _ref("closing")
            with pytest.raises(ProvisioningRefused) as info:
                connect(world, ids=world["b"], ref=ref, handle="Closing")
            assert info.value.reason == "workspace_inactive"
        finally:
            # `world` outlives this test; B must be active again for the rest.
            _force_state(world, "workspaces", str(world["b"]["ws"]), "active")
        count = _owner(
            world,
            "SELECT count(*) FROM ig_accounts WHERE provider_account_ref = %s",
            (ref,),
        )
        assert count[0] == 0

    def test_a_grant_without_a_username_creates_then_adopts_by_real_id(self, world):
        """The NULL-bound shapes against real PostgreSQL: `:manual_ref` NULL in
        the lookup, `:handle` NULL in the attach — the driver-typing class: a
        NULL parameter whose type the driver cannot infer is cast explicitly in
        the SQL."""
        ref = _ref("nameless")
        first, created_first = connect(world, ref=ref, handle=None)
        second, created_second = connect(world, ref=ref, handle=None)
        assert first == second
        assert (created_first, created_second) == (True, False)
        row = _owner(
            world, "SELECT handle, state FROM ig_accounts WHERE id = %s", (first,)
        )
        assert row == (None, "active")

    def test_connecting_a_disabled_destination_brings_it_back(self, world):
        """The remove edge's inverse: connecting IS the enable (the active ↔
        disabled edge). A disabled row must not swallow a fresh credential and
        stay hidden from the clock."""
        typed, _ = destination(world, ref=None, handle="@Parked")
        _force_state(world, "ig_accounts", typed, "disabled")
        ref = _ref("revive")
        account_id, created = connect(world, ref=ref, handle="parked")
        assert (account_id, created) == (typed, False)
        row = _owner(
            world,
            "SELECT state, provider_account_ref FROM ig_accounts WHERE id = %s",
            (typed,),
        )
        assert row == ("active", ref)

    def test_adoption_never_reaches_across_workspaces(self, world):
        elsewhere, _ = destination(world, ids=world["b"], ref=None, handle="Shared")
        ref = _ref("tenant")
        account_id, created = connect(world, ref=ref, handle="shared")
        assert created is True and account_id != elsewhere
        untouched = _owner(
            world,
            "SELECT provider_account_ref FROM ig_accounts WHERE id = %s",
            (elsewhere,),
        )
        assert untouched == ("manual:shared",)


class TestRemovingADestination:
    """Remove = `disable_account`. What it must change, measured against the
    real schema: the clock's predicate, the accounts list, the credential, the
    live intents — and what it must not: the row itself, which the connect
    that brings the account back needs."""

    def _credential(self, world, account_id: str, *, tenant="a") -> str:
        """An `ig_login` credential row for *account_id*, written by hand — the
        gate tests the state flip, not the token round trip (that is
        `test_l6_ig_login_oauth.py`'s)."""
        conn = psycopg2.connect(world["stream"])
        try:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute("SET app.actor_kind = 'migration'")
                cur.execute(
                    "INSERT INTO oauth_credentials"
                    " (workspace_id, ig_account_id, provider, encrypted_payload, state)"
                    " VALUES (%s, %s, 'ig_login', 'ciphertext', 'active') RETURNING id",
                    (str(world[tenant]["ws"]), account_id),
                )
                cred_id = cur.fetchone()[0]
            conn.commit()
            return str(cred_id)
        finally:
            conn.close()

    def test_a_shared_instagram_account_stays_connected_to_the_other_workspace(
        self, world
    ):
        ref = _ref("shared")
        first, _ = destination(world, ref=ref)
        second, _ = destination(world, ref=ref, ids=world["b"])
        self._credential(world, first)
        other = self._credential(world, second, tenant="b")
        assert disable(world, account_id=first)["manual_meta_withdrawal_required"]
        assert _owner(
            world, "SELECT state FROM oauth_credentials WHERE id=%s", (other,)
        ) == ("active",)
        assert _owner(
            world,
            "SELECT count(*) FROM jobs WHERE workspace_id=%s AND kind='revoke_workspace_credentials'",
            (world["a"]["ws"],),
        ) == (0,)

    def test_the_destination_leaves_the_clock_and_the_list_and_its_credential_is_revoked(
        self, world
    ):
        account_id, _ = destination(world, ref=_ref("remove"), handle="Leaving")
        cred_id = self._credential(world, account_id)
        _make_due(world, account_id)

        effects = disable(world, account_id=account_id)
        assert effects == {
            "credential_revoked": True,
            "manual_meta_withdrawal_required": True,
            "intents_flagged": 0,
            "states_retired": 0,
        }

        row = _owner(
            world,
            "SELECT a.state, c.state FROM ig_accounts a"
            "  JOIN oauth_credentials c ON c.ig_account_id = a.id"
            " WHERE a.id = %s AND c.id = %s",
            (account_id, cred_id),
        )
        assert row == ("disabled", "revoked")
        assert _owner(
            world,
            "SELECT count(*) FROM audit_events WHERE entity_id=%s"
            " AND detail->>'event'='manual_withdrawal_required'",
            (cred_id,),
        ) == (1,)
        # Out of the clock's scan: due, and still nothing minted for it.
        tick(world)
        minted = _owner(
            world,
            "SELECT count(*) FROM jobs WHERE payload->>'ig_account_id' = %s",
            (account_id,),
        )
        assert minted[0] == 0
        # Out of the list the settings page renders.
        listed = asyncio.run(
            in_tenant(
                world["ingress"],
                str(world["a"]["ws"]),
                str(world["a"]["user"]),
                lambda s: workspaces.list_accounts(
                    s, workspace_id=str(world["a"]["ws"])
                ),
            )
        )
        assert account_id not in {r["id"] for r in listed}
        # The row itself stays — history hangs off it, and connect revives it.
        assert (
            _owner(
                world, "SELECT count(*) FROM ig_accounts WHERE id = %s", (account_id,)
            )[0]
            == 1
        )

    def test_live_intents_are_flagged_for_the_worker_never_terminalized_here(
        self, world
    ):
        """The seeded account carries a live intent (`scheduled`); removing the
        account flags it the way `cancel` would — the user never
        writes a terminal state — and leaves the edge to the worker."""
        seeded = str(world["a"]["iga"])
        effects = disable(world, account_id=seeded)
        assert effects["intents_flagged"] >= 1
        row = _owner(
            world,
            "SELECT state, cancel_requested FROM post_intents WHERE id = %s",
            (str(world["a"]["intent"]),),
        )
        assert row == ("scheduled", True)

    def test_a_grant_issued_before_the_removal_is_retired(self, world):
        account_id, _ = destination(world, ref=_ref("granted"))
        conn = psycopg2.connect(world["stream"])
        try:
            with conn.cursor() as cur:
                cur.execute("SET app.actor_kind = 'migration'")
                cur.execute(
                    "INSERT INTO oauth_states"
                    " (state, user_id, workspace_id, provider, purpose, reconnect_target,"
                    "  expires_at)"
                    " VALUES ('st-before', %s, %s, 'ig_login', 'connect', %s,"
                    "         now() + interval '15 minutes')",
                    (str(world["a"]["user"]), str(world["a"]["ws"]), account_id),
                )
            conn.commit()
        finally:
            conn.close()
        effects = disable(world, account_id=account_id)
        assert effects["states_retired"] == 1
        consumed = _owner(
            world,
            "SELECT consumed_at IS NOT NULL FROM oauth_states WHERE state = %s",
            ("st-before",),
        )
        assert consumed == (True,)

    @pytest.mark.parametrize("parked", ["disabled", "reauth_required"])
    def test_a_revived_destination_gets_a_fresh_cursor_not_a_catch_up_burst(
        self, world, parked
    ):
        ref, handle = _ref("revive-cursor"), f"dormant_{parked}"
        # A removed row may still be a typed handle; an expired one was connected.
        dormant, _ = destination(
            world, ref=None if parked == "disabled" else ref, handle=handle
        )
        _force_state(world, "ig_accounts", dormant, parked)
        # Parked a while ago: the cursor points a month back.
        conn = psycopg2.connect(world["stream"])
        try:
            with conn.cursor() as cur:
                cur.execute("SET app.actor_kind = 'migration'")
                cur.execute(
                    "UPDATE ig_accounts SET next_slot_at = now() - interval '30 days'"
                    " WHERE id = %s",
                    (dormant,),
                )
            conn.commit()
        finally:
            conn.close()
        assert connect(world, ref=ref, handle=handle) == (dormant, False)
        row = _owner(
            world,
            "SELECT state, next_slot_at > now() FROM ig_accounts WHERE id = %s",
            (dormant,),
        )
        assert row == ("active", True)

    def test_removing_twice_is_refused_by_name(self, world):
        account_id, _ = destination(world, ref=_ref("twice-removed"))
        disable(world, account_id=account_id)
        with pytest.raises(ProvisioningRefused) as info:
            disable(world, account_id=account_id)
        assert info.value.reason == "already_disabled"

    def test_another_workspaces_destination_is_not_found_here(self, world):
        elsewhere, _ = destination(world, ids=world["b"], ref=_ref("theirs"))
        with pytest.raises(ProvisioningRefused) as info:
            disable(world, account_id=elsewhere)
        assert info.value.reason == "not_found"
        assert _owner(
            world, "SELECT state FROM ig_accounts WHERE id = %s", (elsewhere,)
        ) == ("active",)

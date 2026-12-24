"""Gate — the worker composition against the real machinery.

The unit tier proves the loop's logic against fakes; this proves the assembled
thing against the replayed schema and the real doors: fn_claim_job grants the
lease, the adapter resolves and mints, finalize/reschedule CAS on the token,
parking leaves the job alive with its attempt restored, and a lost fence is
counted rather than fatal. Every scenario ends with the no-stranded-lease
assertion — a leased row nobody owns is the failure class the whole design
exists to prevent.
"""

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from src.services.target import commands, jobs, scheduler
from src.services.target.commands import Command
from src.services.target.work_loop import WorkerConfig
from src.worker import compose
from tests.scripts.conftest import (
    as_user,
    async_url,
    fetch_one,
    in_tenant,
    ingress_engine,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration]


def _insert_job(
    conn,
    *,
    kind: str,
    workspace_id,
    lane: str = "bulk",
    serialization_key: str | None = None,
    payload: str = '{"v": 1}',
):
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "INSERT INTO jobs (kind, workspace_id, lane, serialization_key,"
            " run_at, max_attempts, payload)"
            " VALUES (%s, %s, %s, %s, now(), 3, %s::jsonb) RETURNING id",
            (
                kind,
                workspace_id,
                lane,
                serialization_key or f"{kind}:{uuid.uuid4()}",
                payload,
            ),
        )
        job_id = cur.fetchone()[0]
    conn.commit()
    return job_id


def _deadline_and_run_at(conn, job_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT deadline_at, run_at FROM jobs WHERE id = %s", (str(job_id),)
        )
        return cur.fetchone()


def _job_row(conn, job_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state, attempts, run_at, lease_token FROM jobs WHERE id = %s",
            (str(job_id),),
        )
        state, attempts, run_at, token = cur.fetchone()
    return {
        "state": state,
        "attempts": attempts,
        "run_at": run_at,
        "lease_token": token,
    }


def _assert_no_stranded_lease(conn, *, allowed: int = 0):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM jobs WHERE state = 'leased'")
        leased = cur.fetchone()[0]
    assert leased == allowed, f"{leased} leased rows linger (allowed {allowed})"


async def _run_once(world_db, *, registry_override=None, config=None):
    """One WorkLoop cycle on the bulk lane against the real database."""
    engine = create_async_engine(async_url(world_db))
    try:
        app = compose(engine=engine, config=config or WorkerConfig(), env={})
        wl = next(wl_ for wl_ in app.loops if wl_.lane == "bulk")
        if registry_override:
            wl._registry = {**app.registry, **registry_override}
        conn = await engine.connect()
        try:
            wl.bind_claim_conn(conn)
            claimed = await wl.run_once()
        finally:
            await conn.close()
        return wl, claimed
    finally:
        await engine.dispose()


class TestPlanSlotEndToEnd:
    async def test_a_claimed_plan_slot_job_mints_the_intent_and_finalizes(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1gate")
        # The chain's one media item is bound to the chain's own live intent;
        # selection wants an eligible free item, so seed a second one.
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " VALUES (%s, %s, 'hash-w1gate-free', 'g.jpg', 'image', 'ref-w1gate-free')",
                (chain["ws"], chain["src"]),
            )
        sync_conn.commit()
        slot = datetime.now(timezone.utc) + timedelta(hours=1)
        job_id = _insert_job(
            sync_conn,
            kind="plan_slot",
            workspace_id=chain["ws"],
            serialization_key=f"acct:{chain['iga']}",
            payload='{"v": 1, "ig_account_id": "%s", "slot_at": "%s"}'
            % (chain["iga"], slot.isoformat()),
        )

        wl, claimed = await _run_once(world_db)

        assert claimed is True and wl.processed == 1
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "succeeded"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM post_intents WHERE ig_account_id = %s"
                " AND schedule_slot_at = %s",
                (chain["iga"], slot),
            )
            minted = cur.fetchall()
        assert minted == [("scheduled",)]
        _assert_no_stranded_lease(sync_conn)

    async def test_a_mint_whose_runway_notice_reaches_nobody_still_succeeds(
        self, world_db, sync_conn
    ):
        """The runway notice never decides the slot, end to end at the
        worker's default level. Minting the world's one free file leaves the
        account no content, so the notice is owed, and the workspace has no
        push binding to hear it. The mint is the job's work, so the job
        succeeds and counts as processed, not undeliverable; the crossing is
        latched with nobody told, and nothing is queued to any chat."""
        from src.services.target.content_runway import NOTICE_EVENT

        chain = seed_workspace_chain(sync_conn, "w1runway")
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " VALUES (%s, %s, 'hash-w1runway-free', 'g.jpg', 'image',"
                " 'ref-w1runway-free')",
                (chain["ws"], chain["src"]),
            )
            cur.execute(
                "SELECT count(*) FROM channel_bindings WHERE workspace_id = %s",
                (chain["ws"],),
            )
            assert cur.fetchone()[0] == 0, "precondition: nobody to tell"
        sync_conn.commit()
        slot = datetime.now(timezone.utc) + timedelta(hours=1)
        job_id = _insert_job(
            sync_conn,
            kind="plan_slot",
            workspace_id=chain["ws"],
            serialization_key=f"acct:{chain['iga']}",
            payload='{"v": 1, "ig_account_id": "%s", "slot_at": "%s"}'
            % (chain["iga"], slot.isoformat()),
        )

        wl, claimed = await _run_once(world_db)

        assert claimed is True
        assert (wl.processed, wl.undeliverable) == (1, 0)
        assert _job_row(sync_conn, job_id)["state"] == "succeeded"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM post_intents WHERE ig_account_id = %s"
                " AND schedule_slot_at = %s",
                (chain["iga"], slot),
            )
            assert cur.fetchall() == [("scheduled",)], "the slot minted"
            cur.execute(
                "SELECT detail->>'told' FROM audit_events"
                " WHERE workspace_id = %s AND entity_kind = 'ig_account'"
                "   AND entity_id = %s AND detail->>'event' = %s",
                (chain["ws"], chain["iga"], NOTICE_EVENT),
            )
            assert cur.fetchall() == [("0",)], "the crossing is latched, told 0"
            cur.execute(
                "SELECT count(*) FROM channel_outbox WHERE workspace_id = %s",
                (chain["ws"],),
            )
            assert cur.fetchone()[0] == 0, "nothing was queued to any chat"
        _assert_no_stranded_lease(sync_conn)


class TestParkingOnTheRealMachinery:
    async def test_an_executor_less_kind_is_rescheduled_alive_with_attempt_restored(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1park")
        job_id = _insert_job(
            sync_conn,
            kind="sync_media_source",
            workspace_id=chain["ws"],
            payload='{"v": 1, "source_id": "%s", "reason": "baseline"}' % uuid.uuid4(),
        )

        wl, claimed = await _run_once(world_db)

        assert claimed is True and wl.parked == 1
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "ready", "a parked job must stay claimable"
        assert row["attempts"] == 0, "parking is not a failure; the attempt is restored"
        assert row["lease_token"] is None
        eta = (row["run_at"] - datetime.now(timezone.utc)).total_seconds()
        assert 800 < eta <= WorkerConfig().park_seconds + 60
        _assert_no_stranded_lease(sync_conn)

    async def test_a_parked_job_carries_its_deadline_past_the_reaper(
        self, world_db, sync_conn
    ):
        """A deferral moves the job's deadline with its `run_at`, so the
        parking contract's "never finalized dead" survives the reaper's
        deadline leg (`fn_reaper_sweep` deadline leg). Seeded a minute past its deadline, the parked job's
        deadline moves exactly as far as its `run_at`, and a sweep leaves it
        `ready`."""
        chain = seed_workspace_chain(sync_conn, "w1parkdl")
        job_id = _insert_job(
            sync_conn,
            kind="sync_media_source",
            workspace_id=chain["ws"],
            payload='{"v": 1, "source_id": "%s", "reason": "baseline"}' % uuid.uuid4(),
        )
        _set(
            sync_conn,
            job_id,
            "run_at = now() - interval '2 minutes',"
            " deadline_at = now() - interval '1 minute'",
        )
        deadline, run_at = _deadline_and_run_at(sync_conn, job_id)

        wl, claimed = await _run_once(world_db)

        assert claimed is True and wl.parked == 1
        moved_deadline, moved_run_at = _deadline_and_run_at(sync_conn, job_id)
        assert moved_deadline - deadline == moved_run_at - run_at
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT fn_reaper_sweep(50, '72 hours'::interval, '72 hours'::interval)"
            )
        sync_conn.commit()
        assert _job_row(sync_conn, job_id)["state"] == "ready", (
            "the reaper leaves a parked job alone"
        )


class TestFailureBackoffOnTheRealMachinery:
    async def test_an_adapter_failure_keeps_the_consumed_attempt_and_backs_off(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1fail")
        job_id = _insert_job(
            sync_conn,
            kind="plan_slot",
            workspace_id=chain["ws"],
            payload='{"v": 1, "ig_account_id": "%s", "slot_at": "2026-01-01T00:00:00+00:00"}'
            % uuid.uuid4(),  # no such account -> the adapter raises
        )

        wl, claimed = await _run_once(world_db)

        assert claimed is True and wl.failures == 1
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "ready"
        assert row["attempts"] == 1, "a retryable failure keeps its consumed attempt"
        eta = (row["run_at"] - datetime.now(timezone.utc)).total_seconds()
        first_rung = jobs.BACKOFF_SECONDS["bulk"][0]
        # ±20 % jitter (`jobs.backoff_seconds`), plus the clock between the
        # reschedule and this read. `_insert_job` seeds the bulk lane, which is
        # the lane `_run_once` drives.
        assert 0.8 * first_rung - 5 < eta <= 1.2 * first_rung + 30
        _assert_no_stranded_lease(sync_conn)


class TestFencingOnTheRealMachinery:
    async def test_a_lease_lost_mid_run_is_counted_and_the_row_left_to_its_new_owner(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1fence")
        job_id = _insert_job(
            sync_conn,
            kind="plan_slot",
            workspace_id=chain["ws"],
            payload='{"v": 1, "ig_account_id": "%s", "slot_at": "2026-01-01T00:00:00+00:00"}'
            % chain["iga"],
        )
        foreign = str(uuid.uuid4())

        async def usurped(session, job):
            with psycopg2.connect(world_db) as c2, c2.cursor() as cur:
                cur.execute(
                    "UPDATE jobs SET lease_token = %s WHERE id = %s",
                    (foreign, str(job["id"])),
                )
                c2.commit()

        wl, claimed = await _run_once(
            world_db, registry_override={"plan_slot": usurped}
        )

        assert claimed is True and wl.fenced == 1 and wl.processed == 0
        row = _job_row(sync_conn, job_id)
        assert row["lease_token"] == foreign, "the row belongs to its new owner"
        assert row["state"] == "leased"
        _assert_no_stranded_lease(sync_conn, allowed=1)  # the usurper's, not ours


class TestIdleClaim:
    async def test_an_empty_lane_claims_nothing_and_strands_nothing(
        self, world_db, sync_conn
    ):
        wl, claimed = await _run_once(world_db)
        assert claimed is False and wl.processed == 0
        _assert_no_stranded_lease(sync_conn)


class TestTheWorkerIdlesVisibly:
    """The whole worker in miniature: the ASSEMBLED worker — clock election,
    tick, mint, claim, execute, park, heartbeat — against the real database,
    ending with a clean stop and zero stranded leases. The Neon-branch soak is
    this same shape at full scale."""

    async def test_clock_mints_loops_process_parked_parks_and_nothing_strands(
        self, world_db, sync_conn
    ):
        import asyncio

        chain = seed_workspace_chain(sync_conn, "w1soak")
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " VALUES (%s, %s, 'hash-w1soak-free', 'g.jpg', 'image', 'ref-w1soak-free')",
                (chain["ws"], chain["src"]),
            )
            cur.execute(
                "UPDATE ig_accounts SET next_slot_at = now() - interval '1 minute'"
                " WHERE id = %s",
                (chain["iga"],),
            )
        sync_conn.commit()
        _insert_job(
            sync_conn,
            kind="sync_media_source",
            workspace_id=chain["ws"],
            payload='{"v": 1, "source_id": "%s", "reason": "baseline"}' % uuid.uuid4(),
        )

        from src.worker import run

        cfg = WorkerConfig(
            lease_seconds=10.0,
            claim_idle_seconds=0.2,
            clock_interval_seconds=0.5,
            heartbeat_interval_seconds=0.5,
            loop_beat_seconds=0.5,
        )
        engine = create_async_engine(async_url(world_db))
        app = compose(engine=engine, config=cfg, env={})
        stop = asyncio.Event()
        runner = asyncio.create_task(run(app, stop=stop))
        try:
            await asyncio.sleep(6.0)
        finally:
            stop.set()
            # run() raising WorkerTaskDied here would mean a background task
            # died mid-soak — the supervision converts silence into failure.
            await asyncio.wait_for(runner, timeout=15.0)

        assert app.clock is not None and app.clock.elected is True
        assert app.clock.ticks >= 3, "the clock must tick on its cadence"
        # `ticks` counts ATTEMPTS — it increments before the try, so a clock
        # failing every single tick satisfies the line above. The
        # counter that moves when the clock is broken is this one, and the
        # heartbeat two lines down was already asserted this way while the
        # clock was not.
        assert app.clock.consecutive_failures == 0, (
            "the clock ticked but every tick failed — `ticks` cannot see this"
        )
        # Positive controls: counters whose ABSENCE of movement
        # is a failure — a dead task cannot hide behind a quiet pass.
        assert app.sweeper is not None and app.sweeper.sweeps >= 2, (
            "the sender sweeper must be alive and sweeping for the whole run"
        )
        assert app.prompt_sweeper is not None and app.prompt_sweeper.sweeps >= 1, (
            "the prompt sweeper must be alive too"
        )
        # K loops per lane: the lane's counters are their sum.
        bulk = [wl_ for wl_ in app.loops if wl_.lane == "bulk"]
        assert sum(wl_.processed for wl_ in bulk) >= 1, (
            "the clock-minted plan_slot job must be run"
        )
        assert sum(wl_.parked for wl_ in bulk) >= 1, (
            "the executor-less kind must park, not vanish"
        )
        assert app.heartbeat.consecutive_failures == 0
        # The event-loop watchdog rides the run and ends with it: the
        # same positive control. A thread still armed here would outlive the
        # worker it guards.
        assert app.watchdog is not None and app.watchdog.beats >= 3, (
            "run() must arm the loop watchdog for the whole run"
        )
        assert not app.watchdog.armed, "run() must disarm the watchdog when it ends"

        with sync_conn.cursor() as cur:
            # The slot was due when it was minted, so the fast path prompted
            # it in the minting pass — and the web queue is a
            # surface every workspace has, so a workspace with no push binding
            # (this one) still advances to `awaiting_approval` there and then.
            cur.execute(
                "SELECT count(*) FROM post_intents WHERE ig_account_id = %s"
                " AND state = 'awaiting_approval'",
                (chain["iga"],),
            )
            minted = cur.fetchone()[0]
        assert minted >= 1, (
            "clock -> plan_slot -> intent -> prompted and actionable on the web"
            " must complete unaided"
        )
        _assert_no_stranded_lease(sync_conn)


class TestAScheduleThatStoodStillDoesNotCatchUp:
    """While a workspace is paused or being deleted, and while the worker is
    down, the clock leaves its accounts' cursors where they stand. Started
    again, the clock walks a cursor on from there, one slot a tick. A slot
    more than the late window past brings no story, whatever had stopped the
    clock. One from inside the window still brings its story, late.

    The commands are a person's, as `svc_ingress`; the clock and the lane run
    as `svc_worker`, as deployed. The days pass by putting the cursor back on
    the slot where a clock that stood still would have left it."""

    async def _send(self, world_db, chain, kind) -> None:
        command = Command(
            kind=kind,
            workspace_id=chain["ws"],
            actor_user_id=chain["user"],
            channel="web",
            args={"confirm": True} if kind == "offboard_workspace" else {},
        )
        await in_tenant(
            as_user(world_db, "svc_ingress"),
            chain["ws"],
            chain["user"],
            lambda session: commands.execute(session, command),
        )

    async def _tick(self, world_db) -> int:
        """One tick of the clock. Returns the slots it planned."""
        async with ingress_engine(as_user(world_db, "svc_worker")) as engine:
            async with engine.begin() as conn:
                made = await scheduler.tick(
                    conn,
                    max_inserts=WorkerConfig().clock_max_inserts,
                    refresh_cadence_seconds=WorkerConfig().refresh_cadence_seconds,
                    recurring={"v": 1},
                )
        return made["slot_jobs"]

    async def _work(self, world_db) -> int:
        """The clock and the bulk lane in turn, as they run beside each other,
        until no slot is due. Returns the ticks that found one."""
        for ticks in range(40):  # thirty slots, and some to spare
            if not await self._tick(world_db):
                return ticks
            while (await _run_once(as_user(world_db, "svc_worker")))[1]:
                pass
        raise AssertionError("the cursor never came past now")

    def _around_the_clock(self, conn, chain, start, *, posts_per_day=None) -> None:
        """Slots spread over the whole day from *start*'s hour, the workspace's
        three or the account's own number, and thirty files it can post."""
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE ig_accounts SET posts_per_day = %s, posting_hours_start = %s,"
                " posting_hours_end = %s WHERE id = %s",
                (posts_per_day, start.hour, start.hour, chain["iga"]),
            )
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " SELECT %s, %s, 'hash-s' || n, 's.jpg', 'image', 'ref-s' || n"
                "   FROM generate_series(1, 30) AS n",
                (chain["ws"], chain["src"]),
            )
        conn.commit()

    def _three_a_day(self, conn, chain) -> datetime:
        """A slot every eight hours, the latest six hours before this one.
        Returns it.

        At any time of day the next slot is then two hours away at most, nearer
        than the latest one: `fn_next_slot`, which rounds to the nearest slot,
        passes it over when it is asked from now."""
        hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        latest = hour - timedelta(hours=6)
        self._around_the_clock(conn, chain, latest)
        return latest

    def _twenty_a_day(self, conn, chain) -> datetime:
        """A slot every 72 minutes, the latest 20 to 32 minutes ago. Returns it.

        The n-th slot comes n hours and n times twelve minutes after the start,
        so a start n hours back puts one on that minute of the hour."""
        latest = datetime.now(timezone.utc) - timedelta(minutes=20)
        n = latest.minute // 12
        latest = latest.replace(minute=12 * n, second=0, microsecond=0)
        self._around_the_clock(
            conn, chain, latest - timedelta(hours=n), posts_per_day=20
        )
        return latest

    def _stand_at(self, conn, chain, slot: datetime) -> None:
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE ig_accounts SET next_slot_at = %s WHERE id = %s",
                (slot, chain["iga"]),
            )
        conn.commit()

    def _cursor_and_stories(self, world_db, chain) -> tuple[datetime, list]:
        """Where the account's cursor stands, and the slots that brought a story."""
        return fetch_one(
            world_db,
            "SELECT a.next_slot_at, ARRAY(SELECT i.schedule_slot_at FROM post_intents i"
            "   WHERE i.ig_account_id = a.id AND i.id <> %s ORDER BY 1)"
            "  FROM ig_accounts a WHERE a.id = %s",
            (chain["intent"], chain["iga"]),
        )

    @pytest.mark.parametrize(
        "stop, start",
        [
            pytest.param("pause_workspace", "resume_workspace", id="paused"),
            pytest.param("offboard_workspace", "restore_workspace", id="being-deleted"),
            pytest.param(None, None, id="the-worker-down"),
        ],
    )
    async def test_ten_days_of_missed_slots_bring_no_story(
        self, world_db, sync_conn, stop, start
    ):
        chain = seed_workspace_chain(sync_conn, "w1stood")
        latest = self._three_a_day(sync_conn, chain)
        if stop:
            await self._send(world_db, chain, stop)
        # Ten days of three slots each, from the one it stands at to the latest.
        self._stand_at(sync_conn, chain, latest - 29 * timedelta(hours=8))
        if start:
            assert await self._tick(world_db) == 0, "the clock leaves it alone"
            await self._send(world_db, chain, start)

        ticks = await self._work(world_db)

        cursor, stories = self._cursor_and_stories(world_db, chain)
        assert not stories, f"{len(stories)} missed slots made up in {ticks} ticks"
        assert ticks == 1, "the first missed slot moves the cursor past them all"
        assert cursor == latest + timedelta(hours=8), "the first slot after now"
        _assert_no_stranded_lease(sync_conn)

    @pytest.mark.parametrize(
        "past_the_window, stories",
        [
            pytest.param(-90, 1, id="inside-the-late-window"),
            pytest.param(1, 0, id="past-the-late-window"),
        ],
    )
    async def test_the_late_window_is_how_late_a_slot_is_still_served(
        self, world_db, sync_conn, past_the_window, stories
    ):
        """The window is the worker's, the one a planned story is judged by, so a
        worker down for less than it loses no slot."""
        chain = seed_workspace_chain(sync_conn, "w1late")
        self._three_a_day(sync_conn, chain)
        late = WorkerConfig().planned_late_seconds + past_the_window
        self._stand_at(
            sync_conn, chain, datetime.now(timezone.utc) - timedelta(seconds=late)
        )

        assert await self._work(world_db) == 1

        cursor, made = self._cursor_and_stories(world_db, chain)
        assert len(made) == stories
        assert cursor > datetime.now(timezone.utc)
        _assert_no_stranded_lease(sync_conn)

    @pytest.mark.parametrize(
        "missed",
        [
            pytest.param(2, id="the-clock-stands-at-it"),
            pytest.param(4, id="the-job-comes-to-it"),
        ],
    )
    async def test_a_slot_from_the_last_hour_still_brings_its_story(
        self, world_db, sync_conn, missed
    ):
        """Several slots missed, and only the latest from the last hour. The job
        for the first one leaves that one to the clock, so a slot is judged by
        its own age and never by an older one's."""
        chain = seed_workspace_chain(sync_conn, "w1hour")
        latest = self._twenty_a_day(sync_conn, chain)
        self._stand_at(sync_conn, chain, latest - (missed - 1) * timedelta(minutes=72))

        ticks = await self._work(world_db)

        cursor, stories = self._cursor_and_stories(world_db, chain)
        assert stories == [latest], "the one from the last hour, and no other"
        assert ticks == 2, "one job for the first missed slot, one for the latest"
        assert cursor == latest + timedelta(minutes=72), "the first slot after now"
        _assert_no_stranded_lease(sync_conn)

    @pytest.mark.parametrize(
        "ahead",
        [
            pytest.param(timedelta(hours=5), id="after-now"),
            pytest.param(timedelta(minutes=-20), id="inside-the-late-window"),
        ],
    )
    async def test_a_cursor_not_that_far_back_is_left_alone(
        self, world_db, sync_conn, ahead
    ):
        """Before the missed slot's job ran, a reconnect gave the account a fresh
        cursor, or the clock went on to a slot it can still plan. The job leaves
        that cursor be."""
        chain = seed_workspace_chain(sync_conn, "w1ahead")
        missed = self._three_a_day(sync_conn, chain)
        stands = datetime.now(timezone.utc) + ahead
        self._stand_at(sync_conn, chain, stands)
        _insert_job(
            sync_conn,
            kind="plan_slot",
            workspace_id=chain["ws"],
            payload='{"v": 1, "ig_account_id": "%s", "slot_at": "%s"}'
            % (chain["iga"], missed.isoformat()),
        )

        wl, claimed = await _run_once(as_user(world_db, "svc_worker"))

        assert claimed is True and wl.processed == 1
        assert self._cursor_and_stories(world_db, chain) == (stands, [])
        _assert_no_stranded_lease(sync_conn)


class TestJsonbTimestampWidths:
    """— deterministic by construction: Postgres strips trailing zeros
    rendering timestamptz into jsonb, and CPython's fromisoformat is version-
    sensitive about fraction widths (3.10, the declared floor, rejects most
    of them), so a parse in Python strands ticks on backoff. The resolve query
    casts server-side; every width that Postgres can render must mint. A
    5-digit fraction is among the constructed cases."""

    #: A second's fraction, in every width.
    FRACTIONS = ["", ".1", ".05", ".123", ".1234", ".05024", ".123456"]

    async def test_every_fraction_width_postgres_renders_mints_the_intent(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1widths")
        # Slots that have just come: one past the late window mints nothing.
        second = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        widths = [f"{second}{fraction}+00:00" for fraction in self.FRACTIONS]
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            for i in range(len(widths)):
                cur.execute(
                    "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                    " file_name, media_kind, provider_file_ref)"
                    " VALUES (%s, %s, %s, 'w.jpg', 'image', %s)",
                    (chain["ws"], chain["src"], f"hash-w{i}", f"ref-w{i}"),
                )
        sync_conn.commit()

        for width in widths:
            _insert_job(
                sync_conn,
                kind="plan_slot",
                workspace_id=chain["ws"],
                serialization_key=f"acct:{chain['iga']}:{width[-12:]}",
                payload='{"v": 1, "ig_account_id": "%s", "slot_at": "%s"}'
                % (chain["iga"], width),
            )

        for _ in widths:
            wl, claimed = await _run_once(world_db)
            assert claimed is True
            assert wl.failures == 0, (
                "a fraction width Postgres rendered must never strand the clock"
            )

        with sync_conn.cursor() as cur:
            # Assert each CONSTRUCTED slot minted exactly once — the seed
            # chain carries its own intent, so a bare count would be off-by-one.
            # No state predicate: every slot here is in the past, so the
            # fast path prompts and advances each intent in the
            # minting pass; the question this test asks is whether it MINTED.
            for width in widths:
                cur.execute(
                    "SELECT count(*) FROM post_intents WHERE ig_account_id = %s"
                    " AND schedule_slot_at = CAST(%s AS timestamptz)",
                    (chain["iga"], width),
                )
                assert cur.fetchone()[0] == 1, f"width {width!r} did not mint"
        _assert_no_stranded_lease(sync_conn)


def _binding(conn, workspace_id) -> str:
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "INSERT INTO channel_bindings (workspace_id, channel, external_ref)"
            " VALUES (%s, 'telegram_group', %s) RETURNING id",
            (workspace_id, f"tg-{uuid.uuid4().hex[:10]}"),
        )
        binding_id = cur.fetchone()[0]
    conn.commit()
    return str(binding_id)


def _notices(conn, workspace_id) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT payload->>'text' FROM channel_outbox"
            " WHERE workspace_id = %s AND kind = 'notification' AND state = 'pending'",
            (workspace_id,),
        )
        return [r[0] for r in cur.fetchall()]


def _set(conn, job_id, sql_fragment):
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(f"UPDATE jobs SET {sql_fragment} WHERE id = %s", (str(job_id),))
    conn.commit()


class TestTheBudgetCeilingOnTheRealMachinery:
    """The retry budget, enforced by the loop on real rows: `budget_exhausted`
    reads `max_attempts` and `deadline_at`, so a failing job ends `failed` once
    its budget is spent instead of retrying forever."""

    async def test_the_last_attempt_ends_failed_and_the_workspace_hears(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1ceil")
        _binding(sync_conn, chain["ws"])
        job_id = _insert_job(
            sync_conn, kind="sync_media_source", workspace_id=chain["ws"]
        )
        _set(sync_conn, job_id, "max_attempts = 1")

        async def failing(session, job):
            raise RuntimeError("the adapter is down")

        wl, claimed = await _run_once(
            world_db, registry_override={"sync_media_source": failing}
        )

        assert claimed is True and wl.failures == 1 and wl.exhausted == 1
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "failed", row
        notices = _notices(sync_conn, chain["ws"])
        assert len(notices) == 1 and "will try again tomorrow" in notices[0], notices
        assert "adapter is down" not in notices[0]
        _assert_no_stranded_lease(sync_conn)

    async def test_a_notice_that_cannot_be_written_keeps_the_re_arm(
        self, world_db, sync_conn, monkeypatch
    ):
        """The notice rides a savepoint and the re-arm does not. When the
        notice cannot be written, PostgreSQL rolls its savepoint back, and the
        source the job carried is still re-armed for tomorrow, in the same
        transaction that ends the job: never left active with no next sync."""
        from src.services.target import outbox, work_loop

        chain = seed_workspace_chain(sync_conn, "w1rearm")
        _binding(sync_conn, chain["ws"])
        job_id = _insert_job(
            sync_conn,
            kind="sync_media_source",
            workspace_id=chain["ws"],
            payload='{"v": 1, "source_id": "%s"}' % chain["src"],
        )
        _set(sync_conn, job_id, "max_attempts = 1")

        async def failing(session, job):
            raise RuntimeError("the adapter is down")

        async def refused(*args, **kwargs):
            raise RuntimeError("the outbox refused the notice")

        monkeypatch.setattr(outbox, "fanout_notification", refused)
        wl, claimed = await _run_once(
            world_db, registry_override={"sync_media_source": failing}
        )

        assert claimed is True and wl.exhausted == 1
        assert _job_row(sync_conn, job_id)["state"] == "failed"
        assert _notices(sync_conn, chain["ws"]) == []
        with sync_conn.cursor() as cur:
            # The jobs row's touch trigger stamps `updated_at` with the
            # transaction's now(), so the span is exact only when the re-arm
            # committed with the finalize. NULL is the re-arm rolled back.
            cur.execute(
                "SELECT s.next_sync_at - j.updated_at FROM media_sources s, jobs j"
                " WHERE s.id = %s AND j.id = %s",
                (str(chain["src"]), str(job_id)),
            )
            (span,) = cur.fetchone()
        assert span == timedelta(seconds=work_loop.REARM_AFTER_SECONDS), (
            f"the re-arm did not commit with the finalize: {span}"
        )
        _assert_no_stranded_lease(sync_conn)

    async def test_a_fenced_finalize_takes_the_re_arm_back(self, world_db, sync_conn):
        """The re-arm commits only with the finalize. A worker that lost its
        lease finds the finalize fenced and its whole transaction rolled back:
        it must not re-arm a source whose job now belongs to another owner."""
        chain = seed_workspace_chain(sync_conn, "w1fencerearm")
        job_id = _insert_job(
            sync_conn,
            kind="sync_media_source",
            workspace_id=chain["ws"],
            payload='{"v": 1, "source_id": "%s"}' % chain["src"],
        )
        _set(sync_conn, job_id, "max_attempts = 1")
        foreign = str(uuid.uuid4())

        async def usurped_then_failing(session, job):
            with psycopg2.connect(world_db) as c2, c2.cursor() as cur:
                cur.execute(
                    "UPDATE jobs SET lease_token = %s WHERE id = %s",
                    (foreign, str(job["id"])),
                )
                c2.commit()
            raise RuntimeError("the adapter is down")

        wl, claimed = await _run_once(
            world_db, registry_override={"sync_media_source": usurped_then_failing}
        )

        assert claimed is True and wl.fenced == 1 and wl.exhausted == 0
        assert _job_row(sync_conn, job_id)["lease_token"] == foreign
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT next_sync_at FROM media_sources WHERE id = %s",
                (str(chain["src"]),),
            )
            (armed,) = cur.fetchone()
        assert armed is None, "a worker that lost the job re-armed its source"
        _assert_no_stranded_lease(sync_conn, allowed=1)  # the usurper's, not ours

    async def test_a_passed_deadline_ends_the_job_on_its_first_failure(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1dead")
        job_id = _insert_job(
            sync_conn, kind="sync_media_source", workspace_id=chain["ws"]
        )
        _set(sync_conn, job_id, "deadline_at = now() - interval '1 minute'")

        async def failing(session, job):
            raise RuntimeError("still down")

        wl, _ = await _run_once(
            world_db, registry_override={"sync_media_source": failing}
        )

        assert wl.exhausted == 1
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "failed" and row["attempts"] == 1
        _assert_no_stranded_lease(sync_conn)

    async def test_under_budget_the_backoff_is_the_lane_s_rung_with_jitter(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w1rung")
        job_id = _insert_job(
            sync_conn, kind="sync_media_source", workspace_id=chain["ws"]
        )

        async def failing(session, job):
            raise RuntimeError("down")

        _set(sync_conn, job_id, "deadline_at = now() + interval '1 hour'")
        deadline, _ = _deadline_and_run_at(sync_conn, job_id)
        wl, _ = await _run_once(
            world_db, registry_override={"sync_media_source": failing}
        )

        assert wl.exhausted == 0
        assert _deadline_and_run_at(sync_conn, job_id)[0] == deadline, (
            "a failure keeps its deadline, as it keeps its attempt (#1429)"
        )
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "ready" and row["attempts"] == 1
        eta = (row["run_at"] - datetime.now(timezone.utc)).total_seconds()
        assert 40 < eta <= 75, f"bulk rung 1 is 60 s ± 20 %, got {eta}"
        assert _notices(sync_conn, chain["ws"]) == []

    async def test_a_re_minted_kind_fails_without_a_notice(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w1quiet")
        _binding(sync_conn, chain["ws"])
        job_id = _insert_job(sync_conn, kind="plan_slot", workspace_id=chain["ws"])
        _set(sync_conn, job_id, "max_attempts = 1")

        async def failing(session, job):
            raise RuntimeError("down")

        wl, _ = await _run_once(world_db, registry_override={"plan_slot": failing})

        assert wl.exhausted == 1 and _job_row(sync_conn, job_id)["state"] == "failed"
        assert _notices(sync_conn, chain["ws"]) == []

    async def test_enqueue_writes_the_lane_s_deadline_and_ceiling(
        self, world_db, sync_conn
    ):
        from sqlalchemy import text as _t
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from src.services.target import jobs

        chain = seed_workspace_chain(sync_conn, "w1mint")
        engine = create_async_engine(async_url(world_db))
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                await session.execute(_t("SET app.actor_kind = 'migration'"))
                job_id = await jobs.enqueue(
                    session,
                    kind="sync_media_source",
                    workspace_id=chain["ws"],
                    serialization_key=f"sync:{uuid.uuid4()}",
                    payload={"v": 1},
                    lane="bulk",
                )
                interactive_id = await jobs.enqueue(
                    session,
                    kind="reauth_prompt",
                    workspace_id=chain["ws"],
                    serialization_key=f"reauth:{uuid.uuid4()}",
                    payload={"v": 1},
                    lane="interactive",
                )
                publish_id = await jobs.enqueue(
                    session,
                    kind="publish_pipeline",
                    workspace_id=chain["ws"],
                    serialization_key=f"ig:{uuid.uuid4()}",
                    payload={"v": 1},
                    deadline_seconds=jobs.NO_DEADLINE,
                )
                await session.commit()
        finally:
            await engine.dispose()

        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT max_attempts, EXTRACT(EPOCH FROM deadline_at - run_at)"
                " FROM jobs WHERE id = %s",
                (str(job_id),),
            )
            bulk = cur.fetchone()
            cur.execute(
                "SELECT max_attempts, EXTRACT(EPOCH FROM deadline_at - run_at)"
                " FROM jobs WHERE id = %s",
                (str(interactive_id),),
            )
            interactive = cur.fetchone()
        assert (bulk[0], int(bulk[1])) == (5, 6 * 3600)
        assert (interactive[0], int(interactive[1])) == (3, 600)
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT max_attempts, deadline_at FROM jobs WHERE id = %s",
                (str(publish_id),),
            )
            publish = cur.fetchone()
        assert publish == (5, None), (
            "a publish job's ceiling is the pipeline's own (slot end);"
            " the loop's deadline must not end a deferred publish"
        )


class TestTheBackpressureSignalOnRealRows:
    """The four statements behind the status line and
    the operating details (`/api/v1/ops/health`), run against seeded rows — the unit test only
    proves the shape."""

    async def test_depth_age_pending_hold_and_oldest_wait_read_true(
        self, world_db, sync_conn
    ):
        from sqlalchemy import text as _t

        from src.services.target import backpressure, outbox

        chain = seed_workspace_chain(sync_conn, "w1press")
        binding = _binding(sync_conn, chain["ws"])
        old = _insert_job(sync_conn, kind="sync_media_source", workspace_id=chain["ws"])
        _set(sync_conn, old, "run_at = now() - interval '90 seconds'")
        _insert_job(sync_conn, kind="plan_slot", workspace_id=chain["ws"])
        future = _insert_job(sync_conn, kind="plan_slot", workspace_id=chain["ws"])
        _set(sync_conn, future, "run_at = now() + interval '1 hour'")  # not runnable
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO channel_outbox (workspace_id, binding_id, kind, payload)"
                ' VALUES (%s, %s, \'notification\', \'{"v": 1, "text": "hi"}\')',
                (chain["ws"], binding),
            )
        sync_conn.commit()

        now = datetime.now(timezone.utc)
        engine = create_async_engine(async_url(world_db))
        try:
            async with engine.connect() as conn:
                await conn.execute(_t("SET app.actor_kind = 'migration'"))
                held = await outbox.write_pacing_hold(
                    conn,
                    scope="tg_global",
                    key="",
                    now=now,
                    seconds=5,
                    limit=30,
                    window_seconds=1,
                )
                await conn.commit()
                snap = await backpressure.snapshot(
                    conn,
                    now=now,
                    global_limit=30,
                    global_window_seconds=1,
                    identify=True,
                )
                later = await backpressure.snapshot(
                    conn,
                    now=now + timedelta(seconds=5),
                    global_limit=30,
                    global_window_seconds=1,
                )
        finally:
            await engine.dispose()

        assert held == 6, "now through now + 5 s is six 1 s windows"
        bulk = snap["lanes"]["bulk"]
        assert bulk["ready"] >= 2, snap
        assert bulk["oldest_age_s"] >= 89.0, snap
        assert snap["outbox_pending"] >= 1
        assert snap["tg_global"]["hold_active"] is True
        # Spent windows are counted up to NOW — a hold's future windows are
        # not "paced in the last minute" until they arrive.
        assert snap["tg_global"]["paced_windows_last_minute"] == 1
        assert later["tg_global"]["paced_windows_last_minute"] >= 6
        assert later["tg_global"]["hold_active"] is True
        oldest = snap["ws_oldest_wait"]
        assert oldest is not None and oldest["wait_s"] >= 89.0
        assert oldest["workspace_id"] == str(chain["ws"])


class TestASenderPacedByTheProvider:
    """On the real executor, a 429 from the transport writes
    the durable hold, returns the row to `pending`, and the sender job
    reschedules ITSELF at `now + retry_after` with its attempt restored —
    no failure counted, no second finalize, no in-task sleep."""

    async def test_the_sender_job_comes_back_when_telegram_said(
        self, world_db, sync_conn
    ):
        from src.services.target.outbox import ChannelPaced
        from src.services.target.work_loop import WorkerDeps, build_registry

        chain = seed_workspace_chain(sync_conn, "w1paced")
        binding = _binding(sync_conn, chain["ws"])
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO channel_outbox (workspace_id, binding_id, kind, payload)"
                ' VALUES (%s, %s, \'notification\', \'{"v": 1, "text": "hi"}\')'
                " RETURNING id",
                (chain["ws"], binding),
            )
            row_id = cur.fetchone()[0]
        sync_conn.commit()
        job_id = _insert_job(
            sync_conn,
            kind="deliver_outbox",
            workspace_id=chain["ws"],
            serialization_key=f"tg:{binding}",
            payload='{"v": 1, "binding_id": "%s"}' % binding,
        )
        reached: list = []

        class _Flooding:
            def for_chat(self, external_ref):
                async def send(row):
                    reached.append(row["id"])
                    raise ChannelPaced("429", retry_after_s=9, scope="chat")

                return send

        engine = create_async_engine(async_url(world_db))
        try:
            cfg = WorkerConfig(poller_interval_seconds=0.05, sender_hold_seconds=5.0)
            registry = build_registry(
                WorkerDeps(engine=engine, transport=_Flooding(), config=cfg)
            )
            app = compose(engine=engine, config=cfg, env={})
            wl = next(wl_ for wl_ in app.loops if wl_.lane == "bulk")
            wl._registry = {
                **app.registry,
                "deliver_outbox": registry["deliver_outbox"],
            }
            conn = await engine.connect()
            try:
                wl.bind_claim_conn(conn)
                started = datetime.now(timezone.utc)
                claimed = await wl.run_once()
            finally:
                await conn.close()
        finally:
            await engine.dispose()

        assert claimed is True
        assert reached == [str(row_id)], reached
        assert (wl.failures, wl.fenced, wl.exhausted) == (0, 0, 0)
        row = _job_row(sync_conn, job_id)
        assert row["state"] == "ready", row
        assert row["attempts"] == 0, "a provider's limit costs the job no attempt"
        eta = (row["run_at"] - started).total_seconds()
        assert 8.5 <= eta <= 12.0, f"back at now + retry_after (9 s), got {eta}"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT state, attempts FROM channel_outbox WHERE id = %s", (row_id,)
            )
            assert cur.fetchone() == ("pending", 0), (
                "the row keeps its ambiguity budget: a 429 is the provider's"
                " limit, not this row's failure"
            )
            cur.execute(
                "SELECT count(*) FROM rate_counters WHERE scope = 'tg_global'"
                " AND key = '' AND count >= %s AND window_start >= %s",
                (cfg.global_limit, started - timedelta(seconds=1)),
            )
            # A chat-scoped 429 brakes the fleet's row for 2 s (three 1 s
            # windows, inclusive); the chat's row carries the whole 9 s.
            assert cur.fetchone()[0] >= 3, "the global brake spans its windows"
            cur.execute(
                "SELECT count(*) FROM rate_counters WHERE scope = 'tg_chat'"
                " AND key = %s AND count >= %s",
                (binding, cfg.chat_limit),
            )
            assert cur.fetchone()[0] >= 1, "a chat-scoped 429 holds the chat's row"
        _assert_no_stranded_lease(sync_conn)


class TestKLoopsOnOneLane:
    """K claim-and-run tasks on one lane, each claiming on
    a pooled checkout it returns at once. The unique leased index is what
    keeps one serialization key on one runner; K makes the race real, so
    the property is proven under it — never two runs of one key overlapping,
    at least two runs overlapping at all (the K tasks are concurrent), and
    the pool's measured peak recorded."""

    async def test_k_tasks_claim_distinct_keys_and_never_two_of_one(
        self, world_db, sync_conn
    ):
        from src.services.target import unit_of_work
        from src.services.target.work_loop import WorkerConfig as _Cfg

        chain = seed_workspace_chain(sync_conn, "w1k")
        keys = ["dup", "dup", "b", "c", "d", "e"]
        job_ids = [
            _insert_job(
                sync_conn,
                kind="sync_media_source",
                workspace_id=chain["ws"],
                serialization_key=f"k:{k}:{chain['ws']}",
            )
            for k in keys
        ]
        runs: list = []

        async def slow(session, job):
            started = time.monotonic()
            await asyncio.sleep(0.3)
            runs.append((job["serialization_key"], started, time.monotonic()))

        engine = create_async_engine(async_url(world_db), pool_size=10, max_overflow=0)
        watch = unit_of_work.PoolWatch(engine)
        try:
            # The most bulk tasks the pinned pool admits beside the one task
            # every other lane keeps: 1 + 2×2 + 1 + 3 reserved = 9 of 10.
            cfg = _Cfg(
                lane_concurrency={"interactive": 1, "bulk": 2, "media": 1},
                ws_lane_cap_bulk=3,
                claim_idle_seconds=0.05,
            )
            app = compose(engine=engine, config=cfg, env={})
            bulk = [wl for wl in app.loops if wl.lane == "bulk"]
            assert len(bulk) == 2
            for wl in bulk:
                wl._registry = {**app.registry, "sync_media_source": slow}
            tasks = [asyncio.create_task(wl.run()) for wl in bulk]
            deadline = time.monotonic() + 8
            while len(runs) < len(keys) and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            for wl in bulk:
                wl.stop()
            await asyncio.gather(*tasks)
        finally:
            await engine.dispose()

        assert len(runs) == len(keys), runs
        dup = sorted((s, e) for k, s, e in runs if k.startswith("k:dup:"))
        assert len(dup) == 2 and dup[0][1] <= dup[1][0], (
            "two runs of one serialization key overlapped — the leased index"
            " no longer keeps one key on one runner"
        )
        overlaps = sum(
            1
            for i, (_, s1, e1) in enumerate(runs)
            for (_, s2, e2) in runs[i + 1 :]
            if s1 < e2 and s2 < e1
        )
        assert overlaps >= 2, "K tasks never ran concurrently"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM jobs WHERE id = ANY(%s::uuid[]) AND state = 'succeeded'",
                ([str(j) for j in job_ids],),
            )
            assert cur.fetchone()[0] == len(keys)
        _assert_no_stranded_lease(sync_conn)
        # The measurement: with K=2 bulk tasks and no other holder
        # (the heartbeat is built but not started here) the pool's peak is
        # exactly K — a claim's checkout returns before its job session opens.
        assert watch.checked_out_peak <= 2, watch.checked_out_peak


class TestNoLeaseExpiresDuringAWait:
    """The heartbeat extends every registered lease while a task
    waits on a provider — a 4 s executor under a 3 s lease finishes with its
    lease intact and finalizes unfenced."""

    async def test_the_heartbeat_outlives_the_lease_during_a_slow_run(
        self, world_db, sync_conn
    ):
        from src.services.target.work_loop import WorkerConfig as _Cfg

        chain = seed_workspace_chain(sync_conn, "w1beat")
        job_id = _insert_job(
            sync_conn, kind="sync_media_source", workspace_id=chain["ws"]
        )

        async def waits(session, job):
            await asyncio.sleep(4.0)

        engine = create_async_engine(async_url(world_db))
        try:
            cfg = _Cfg(
                lease_seconds=3.0,
                heartbeat_interval_seconds=0.5,
                lane_concurrency={"interactive": 1, "bulk": 1},
            )
            app = compose(engine=engine, config=cfg, env={})
            wl = next(wl_ for wl_ in app.loops if wl_.lane == "bulk")
            wl._registry = {**app.registry, "sync_media_source": waits}
            hb = asyncio.create_task(app.heartbeat.run())
            try:
                claimed = await wl.run_once()
            finally:
                await app.heartbeat.stop()
                await hb
        finally:
            await engine.dispose()

        assert claimed is True
        assert wl.fenced == 0 and wl.processed == 1
        assert app.heartbeat.beats >= 4, app.heartbeat.beats
        # THE proof: `fn_extend_leases` extends only a lease with
        # `locked_until > now()`, so a lease that expired mid-run makes a
        # SHORT beat — none means every beat found the lease alive, i.e. it
        # was extended before the 3 s ran out.
        assert app.heartbeat.short_beats == 0, app.heartbeat.short_beats
        assert _job_row(sync_conn, job_id)["state"] == "succeeded"
        _assert_no_stranded_lease(sync_conn)

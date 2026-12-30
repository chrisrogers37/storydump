"""Gate — scheduler-as-clock, dispatcher, recurring system jobs.

*"Clock tick is O(due) by EXPLAIN; killing the clock mid-tick loses nothing; a
duplicate `plan_slot` execution mints no second intent (key 1 proves it); the
slot-storm scenario inserts within bounds; reaper sweeps proven bounded on
seeded fixtures, riding the reap indexes by EXPLAIN."*

THE CLAIM THIS GATE EXISTS TO TEST. The outbox needs no guard of its own
because `uq_jobs_serialized_lease` admits one live sender and holding the lease
proves the predecessor does not. **That argument does not extend to
recurring work**, and `TestTheClockElectionIsExclusive` proves the gap rather
than asserting it: `fn_clock_tick`'s recurring leg guards on
`NOT EXISTS (… state IN ('ready','leased'))`, a SNAPSHOT read, and the index
that rescues `fn_claim_job` is partial on `state = 'leased'` while the
double-insert happens at `state = 'ready'`. Two concurrent ticks both insert —
measured here with the election removed — so the election is the mechanism, and
it is proven by removal like every other guard in this suite.

Concurrency rules:

* Every race runs on REAL concurrent connections at **READ COMMITTED**,
  asserted in its own test — a race test can pass at REPEATABLE READ while
  production races at READ COMMITTED, so a concurrency test at the wrong
  level proves nothing.
* No refusal is inferred from a bare rowcount. Where a refusal is named, it is
  matched on `diag.constraint_name`.
* Every refusal carries a rowcount positive control.
* Every guard is proven load-bearing by removal.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import uuid
from datetime import timedelta

import psycopg2
import pytest

from src.services.target import jobs
from psycopg2 import errors as pg_errors

from tests.scripts.conftest import (
    _scratch,
    as_user,
    async_url,
    build_world,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

#: tick every 15 s, <= 500 inserts/tick (p_max, a TOTAL across classes);
#: reaper every 60 s at 500 (p_lim, likewise a total). Parameters, never
#: hardcoded in src — the gate uses small values so the bounds are reachable.
TICK_MAX, REFRESH_CADENCE_S = 500, 7 * 24 * 3600
REAPER_LIM, APPROVAL_TTL_S, APPROVED_TTL_S = 500, 24 * 3600, 24 * 3600


@contextlib.contextmanager
def _indexes_dropped(clock_db, *names):
    """Drop *names* for a proof, and restore each from its own catalog
    definition (`pg_indexes.indexdef`) afterwards, so no test carries a copy of
    DDL the advertised stream owns. A row the proof left behind is the
    caller's to remove INSIDE the block: a unique index cannot be rebuilt over
    the duplicates its absence let in."""
    definitions = [
        _owner_exec(
            clock_db,
            "SELECT indexdef FROM pg_indexes"
            " WHERE schemaname = 'public' AND indexname = %s",
            (name,),
            fetch=True,
        )[0][0]
        for name in names
    ]
    for name in names:
        _owner_exec(clock_db, f"DROP INDEX {name}")
    try:
        yield
    finally:
        for definition in definitions:
            _owner_exec(clock_db, definition)


@pytest.fixture(scope="module")
def clock_db(admin_conn, owner_actor):
    """Replayed schema + one workspace chain, once.

    Module-scoped for the same reason as the lease and outbox gates (a
    role-carrying template cannot be held); scenarios keep it safe by
    minting their own accounts, kinds and slots rather than sharing.
    """
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        dsn = build_world(db, owner_actor, admin_conn)
        conn = psycopg2.connect(dsn)
        try:
            chain = seed_workspace_chain(conn, "l7-gate")
        finally:
            conn.close()
        yield {
            "worker": as_user(db, "svc_worker"),
            "owner_stream": dsn,
            "ws": str(chain["ws"]),
            "iga": str(chain["iga"]),
            "src": str(chain["src"]),
        }
    finally:
        gen.close()


def _owner_exec(clock_db, sql, params=None, fetch=False):
    """One statement as the schema owner (bypasses RLS; owns every guard)."""
    conn = psycopg2.connect(clock_db["owner_stream"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(sql, params)
            if fetch:
                return cur.fetchall()
            return cur.rowcount
    finally:
        conn.close()


def _worker_conn(clock_db, *, autocommit=True):
    conn = psycopg2.connect(clock_db["worker"])
    conn.autocommit = autocommit
    with conn.cursor() as cur:
        cur.execute("SET app.tenant_id = %s", (clock_db["ws"],))
        cur.execute("SET app.actor_kind = 'system'")
    if not autocommit:
        conn.commit()
    return conn


def _kind() -> str:
    """A recurring system kind the registry already allows."""
    return "retention_sweep"


def _raw_tick(cur, *, max_inserts=TICK_MAX, recurring=None):
    """`fn_clock_tick` from a plain cursor — the door, not the wrapper."""
    cur.execute(
        "SELECT o_slot_jobs, o_refresh_jobs, o_sync_jobs, o_recurring_jobs"
        " FROM fn_clock_tick(%s, make_interval(secs => %s), %s::jsonb)",
        (max_inserts, REFRESH_CADENCE_S, json.dumps(recurring or {"v": 1})),
    )
    return cur.fetchone()


def _jobs_of_kind(clock_db, kind):
    return _owner_exec(
        clock_db,
        "SELECT count(*) FROM jobs WHERE kind = %s AND state IN ('ready','leased')",
        (kind,),
        fetch=True,
    )[0][0]


def _new_account(clock_db, *, due_seconds_ago=60):
    """An active account whose slot cursor is already due."""
    return str(
        _owner_exec(
            clock_db,
            "INSERT INTO ig_accounts (workspace_id, provider_account_ref, state,"
            " next_slot_at) VALUES (%s, %s, 'active',"
            " now() - make_interval(secs => %s)) RETURNING id",
            (clock_db["ws"], f"acct-{uuid.uuid4().hex[:10]}", due_seconds_ago),
            fetch=True,
        )[0][0]
    )


def _new_media(clock_db):
    tag = uuid.uuid4().hex[:12]
    return str(
        _owner_exec(
            clock_db,
            "INSERT INTO media_items (workspace_id, source_id, content_hash,"
            " file_name, media_kind, provider_file_ref)"
            " VALUES (%s, %s, %s, %s, 'image', %s) RETURNING id",
            (clock_db["ws"], clock_db["src"], tag, f"{tag}.jpg", tag),
            fetch=True,
        )[0][0]
    )


class TestTheLevelIsReadCommitted:
    """Pinned as a fact: every concurrency claim below holds at the level
    production runs, and most such proofs keep passing at stricter levels
    — so without this they could stop describing production."""

    def test_worker_connections_run_read_committed(self, clock_db):
        conn = _worker_conn(clock_db)
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW transaction_isolation")
                assert cur.fetchone()[0] == "read committed"
                cur.execute("SHOW default_transaction_isolation")
                assert cur.fetchone()[0] == "read committed"
        finally:
            conn.close()


class TestTheClockElectionIsExclusive:
    """The answer to "does the lease argument extend to recurring work".

    It does not, and this class shows both halves: the hazard is real when the
    election is absent, and the election is what removes it.
    """

    def test_two_concurrent_ticks_WITHOUT_the_election_double_insert(self, clock_db):
        """The hazard, measured. This is the drop-the-guard proof for the
        election: with no election, `fn_clock_tick`'s `NOT EXISTS` cannot
        serialize two callers, because it is a snapshot read and
        `uq_jobs_serialized_lease` is partial on `state = 'leased'` while the
        insert lands at `state = 'ready'`.
        """
        kind = _kind()
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        assert _jobs_of_kind(clock_db, kind) == 0, "positive control: none live"

        recurring = {"v": 1, kind: 3600}
        c1 = _worker_conn(clock_db, autocommit=False)
        c2 = _worker_conn(clock_db, autocommit=False)
        second: dict = {}

        def contender():
            with c2.cursor() as cur:
                second["counts"] = _raw_tick(cur, recurring=recurring)
            c2.commit()

        try:
            with c1.cursor() as cur:
                first = _raw_tick(cur, recurring=recurring)
            # BOTH ticks are in flight; neither can see the other's insert.
            t = threading.Thread(target=contender)
            t.start()
            t.join(timeout=20)
            assert not t.is_alive(), "the second tick never returned"
            c1.commit()
        finally:
            c1.close()
            c2.close()

        assert first[3] == 1 and second["counts"][3] == 1, (
            "both ticks must believe they scheduled the singleton — that is"
            " the double-fire this test exists to expose"
        )
        assert _jobs_of_kind(clock_db, kind) == 2, (
            "two live rows for one recurring kind — a clock that can"
            " double-fire is the same defect class as an outbox that can"
            " double-send (#897), and the lease does NOT cover it"
        )
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))

    @pytest.mark.asyncio
    async def test_the_election_admits_exactly_one_clock(self, clock_db):
        """And the mechanism that closes it: the loser does not tick at all."""
        from src.services.target.scheduler import ClockElection

        engine_a, engine_b = self._engine(clock_db), self._engine(clock_db)
        try:
            async with engine_a.connect() as a, engine_b.connect() as b:
                first, second = ClockElection(a), ClockElection(b)
                assert await first.try_acquire() is True, "positive control"
                assert await second.try_acquire() is False, (
                    "two processes both elected themselves clock"
                )
                # And it is genuinely handed over rather than held forever.
                await first.release()
                assert await second.try_acquire() is True
                await second.release()
        finally:
            await engine_a.dispose()
            await engine_b.dispose()

    @pytest.mark.asyncio
    async def test_a_loser_ticks_nothing_and_it_is_not_a_failure(self, clock_db):
        """Losing the election must not move `consecutive_failures`: on a
        three-replica deployment two processes lose every interval, and a
        supervisor restarting them for it would be the defect."""
        from src.services.target.scheduler import Clock, ClockElection

        kind = _kind()
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        holder_engine = self._engine(clock_db)
        loser_engine = self._engine(clock_db)
        try:
            async with holder_engine.connect() as held, loser_engine.connect() as lost:
                holder = ClockElection(held)
                assert await holder.try_acquire() is True
                clock = Clock(
                    lost,
                    self._factory(loser_engine, clock_db),
                    interval_seconds=0.05,
                    max_inserts=TICK_MAX,
                    refresh_cadence_seconds=REFRESH_CADENCE_S,
                    recurring={"v": 1, kind: 3600},
                )
                assert await clock.tick_once() is None
                assert await clock.tick_once() is None
                assert clock.ticks == 0, "a loser must not tick"
                assert clock.lost_elections == 2
                assert clock.consecutive_failures == 0, (
                    "losing the election moved the failure counter — every"
                    " non-clock replica would read as dying"
                )
                await holder.release()
        finally:
            await holder_engine.dispose()
            await loser_engine.dispose()
        assert _jobs_of_kind(clock_db, kind) == 0, "the loser inserted nothing"

    @pytest.mark.asyncio
    async def test_a_clock_that_ticked_many_times_hands_over_at_release(self, clock_db):
        """Re-electing every tick must not stack holds. The holder's connection
        stays OPEN across the release, as a transaction pooler keeps a server
        session open after its client leaves, so only the unlock can hand
        over: one unlock must free the key after any number of ticks."""
        from src.services.target.scheduler import ClockElection

        ticks = 5
        engine_a, engine_b = self._engine(clock_db), self._engine(clock_db)
        try:
            async with engine_a.connect() as a, engine_b.connect() as b:
                holder, successor = ClockElection(a), ClockElection(b)
                for _ in range(ticks):
                    assert await holder.try_acquire() is True
                assert await successor.try_acquire() is False, "positive control: held"
                await holder.release()
                assert await successor.try_acquire() is True, (
                    "one release left the election held: each tick's"
                    " re-election stacked a hold, so a clean shutdown handed"
                    " nothing over and the successor waits for the old"
                    " session to end"
                )
                await successor.release()
        finally:
            await engine_a.dispose()
            await engine_b.dispose()

    @pytest.mark.asyncio
    async def test_a_ticking_clock_hands_over_the_moment_it_stops(
        self, clock_db, monkeypatch
    ):
        """The same through the loop the worker runs: elected ticks through
        `Clock.tick_once`, then `Clock.stop()`, and a successor elects on its
        next try. The tick body is stubbed: the property is the election
        connection's, and a real tick would mint into the shared module
        database."""
        from src.services.target import scheduler
        from src.services.target.scheduler import Clock, ClockElection

        async def no_work(session, **_kwargs):
            return {"slot_jobs": 0}

        monkeypatch.setattr(scheduler, "tick", no_work)
        engine_a, engine_b = self._engine(clock_db), self._engine(clock_db)
        try:
            async with engine_a.connect() as a, engine_b.connect() as b:
                clock = Clock(
                    a,
                    self._factory(engine_a, clock_db),
                    interval_seconds=0.05,
                    max_inserts=TICK_MAX,
                    refresh_cadence_seconds=REFRESH_CADENCE_S,
                    recurring={"v": 1},
                )
                for _ in range(5):
                    assert await clock.tick_once() is not None
                assert clock.elected is True and clock.ticks == 5
                successor = ClockElection(b)
                assert await successor.try_acquire() is False, "positive control: held"
                await clock.stop()
                assert await successor.try_acquire() is True, (
                    "the stopped clock still held its election: no successor"
                    " can become the clock until the old session ends"
                )
                await successor.release()
        finally:
            await engine_a.dispose()
            await engine_b.dispose()

    @pytest.mark.asyncio
    async def test_a_lock_the_session_lost_is_reported_lost(self, clock_db):
        """The database decides, not the `held` flag. An election whose session
        lost the lock (dropped here behind its back) while another session took
        it must answer False on its next try, not True from memory: two
        clocks would mint twice. Green on `main` too; it is here so that the
        fix confirms with the server rather than trusting its flag."""
        from sqlalchemy import text as _t

        from src.services.target.scheduler import ClockElection

        engine_a, engine_b = self._engine(clock_db), self._engine(clock_db)
        try:
            async with engine_a.connect() as a, engine_b.connect() as b:
                first, second = ClockElection(a), ClockElection(b)
                assert await first.try_acquire() is True
                await a.execute(_t("SELECT pg_advisory_unlock_all()"))
                assert await second.try_acquire() is True
                assert await first.try_acquire() is False
                assert first.held is False
                await second.release()
        finally:
            await engine_a.dispose()
            await engine_b.dispose()

    def _engine(self, clock_db):
        from sqlalchemy.ext.asyncio import create_async_engine

        return create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=2,
            max_overflow=0,
        )

    def _factory(self, engine, clock_db):
        from contextlib import asynccontextmanager

        from sqlalchemy import text as _t
        from sqlalchemy.ext.asyncio import async_sessionmaker

        maker = async_sessionmaker(engine, expire_on_commit=False)

        @asynccontextmanager
        async def _f():
            async with maker() as session:
                await session.execute(
                    _t("SELECT set_config('app.tenant_id', :v, false)"),
                    {"v": clock_db["ws"]},
                )
                yield session

        return _f


class TestAFailingTickIsVisibleInBothTheCounterAndTheLog:
    """A failing tick shows in both a counter and the log.

    `ticks` increments BEFORE the try, so it counts ATTEMPTS: a clock failing
    every single tick satisfies an assertion on `ticks`, a check which cannot
    fail in the direction it exists to detect. `consecutive_failures` counts
    the failures and the log names the kind and the constraint, so a failing
    tick does not surface five layers away as `assert bulk.processed >= 1`
    failing `0 >= 1` instead of as a named constraint violation.

    The failure is induced with a recurring kind absent from `ck_jobs_kind`,
    exercising a worker that is alive but cannot dispatch jobs.
    """

    def _clock(self, engine, clock_db, conn, *, recurring):
        from contextlib import asynccontextmanager

        from src.services.target.scheduler import Clock

        from sqlalchemy import text as _t
        from sqlalchemy.ext.asyncio import async_sessionmaker

        maker = async_sessionmaker(engine, expire_on_commit=False)

        @asynccontextmanager
        async def _factory():
            async with maker() as session:
                await session.execute(
                    _t("SELECT set_config('app.tenant_id', :v, false)"),
                    {"v": clock_db["ws"]},
                )
                yield session

        return Clock(
            conn,
            _factory,
            interval_seconds=0.05,
            max_inserts=TICK_MAX,
            refresh_cadence_seconds=REFRESH_CADENCE_S,
            recurring=recurring,
        )

    @pytest.mark.asyncio
    async def test_a_failing_tick_moves_the_counter_the_gate_asserts(
        self, clock_db, caplog
    ):
        """BOTH directions, which an assertion on `ticks` alone lacks.

        `ticks` is asserted to move TOO — not because that is desirable, but
        because it is the proof that `ticks >= 3` would pass here. A test that
        only showed `consecutive_failures` moving would leave the reader to
        take the blindness of `ticks` on trust.
        """
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=2,
            max_overflow=0,
        )
        try:
            async with engine.connect() as conn:
                clock = self._clock(
                    engine,
                    clock_db,
                    conn,
                    # Absent from ck_jobs_kind — leg 1 tries to INSERT it and
                    # the CHECK aborts the whole transaction, all five legs.
                    recurring={"v": 1, "no_such_job_kind": 3600},
                )
                with caplog.at_level(logging.ERROR):
                    assert await clock.tick_once() is None
                    assert await clock.tick_once() is None

                assert clock.consecutive_failures == 2, (
                    "the counter the worker gate asserts must move"
                )
                assert clock.ticks == 2, (
                    "and `ticks` moved identically — this is exactly why"
                    " `assert clock.ticks >= 3` passes on a clock that never"
                    " successfully ticks"
                )
                assert clock.inserts == 0, "nothing was minted"

                blob = "\n".join(
                    r.getMessage() + str(r.exc_info) for r in caplog.records
                )
                assert "no_such_job_kind" in blob, (
                    "the offending kind must survive the swallow — a count"
                    " cannot say WHICH leg or which value failed, and the"
                    " five legs share one transaction so any of them aborts"
                    " all five identically"
                )
                assert "ck_jobs_kind" in blob, "and the constraint that refused it"
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_a_recovering_clock_clears_the_counter(self, clock_db):
        """The negative half: the counter must not latch, or a clock that
        recovers reads as permanently broken and the gate's `== 0` becomes
        unsatisfiable for the wrong reason."""
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=2,
            max_overflow=0,
        )
        try:
            async with engine.connect() as conn:
                broken = self._clock(
                    engine, clock_db, conn, recurring={"v": 1, "no_such_job_kind": 3600}
                )
                assert await broken.tick_once() is None
                assert broken.consecutive_failures == 1

                # Same election connection, a recurring set the schema admits.
                healthy = self._clock(
                    engine, clock_db, conn, recurring={"v": 1, "reap_expired": 3600}
                )
                assert await healthy.tick_once() is not None
                assert healthy.consecutive_failures == 0
        finally:
            await engine.dispose()


class TestKillingTheClockMidTickLosesNothing:
    """The gate's second clause, both halves: no partial state, and the
    election is genuinely released rather than held by a corpse."""

    def test_an_aborted_tick_leaves_no_partial_state(self, clock_db):
        kind = _kind()
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        account = _new_account(clock_db)
        before = _owner_exec(
            clock_db,
            "SELECT next_slot_at FROM ig_accounts WHERE id = %s",
            (account,),
            fetch=True,
        )[0][0]

        conn = _worker_conn(clock_db, autocommit=False)
        try:
            with conn.cursor() as cur:
                counts = _raw_tick(cur, recurring={"v": 1, kind: 3600})
                assert counts[0] >= 1 and counts[3] == 1, (
                    "positive control: the tick did real work before the kill"
                )
            conn.rollback()  # the kill: the transaction never commits
        finally:
            conn.close()

        assert _jobs_of_kind(clock_db, kind) == 0, "a recurring job survived a kill"
        after = _owner_exec(
            clock_db,
            "SELECT next_slot_at FROM ig_accounts WHERE id = %s",
            (account,),
            fetch=True,
        )[0][0]
        assert after == before, (
            "the slot cursor advanced without the job that advance accounts"
            " for — the account would silently skip a slot"
        )
        assert (
            _owner_exec(
                clock_db,
                "SELECT count(*) FROM jobs WHERE kind = 'plan_slot'"
                " AND payload->>'ig_account_id' = %s",
                (account,),
                fetch=True,
            )[0][0]
            == 0
        )

    @pytest.mark.asyncio
    async def test_a_dead_clocks_election_is_released_by_its_session(self, clock_db):
        """Session-scoped, deliberately: a SIGKILLed clock runs no `finally`,
        so the lock must die with the connection or a successor never runs.

        The kill is `pg_terminate_backend` on the clock's own backend rather
        than an engine dispose. Disposing is a graceful close the pool may
        defer, so a dispose-based kill proves nothing about the case that
        matters. Terminating the backend is what the server sees when the
        process is SIGKILLed.
        """
        from sqlalchemy import text as _t
        from sqlalchemy.ext.asyncio import create_async_engine

        from src.services.target.scheduler import ClockElection

        def _engine():
            return create_async_engine(
                async_url(clock_db["worker"]),
                pool_size=1,
                max_overflow=0,
            )

        dead, successor = _engine(), _engine()
        try:
            conn = await dead.connect()
            held = ClockElection(conn)
            assert await held.try_acquire() is True, "positive control: it elected"
            pid = (await conn.execute(_t("SELECT pg_backend_pid()"))).scalar()

            async with successor.connect() as other:
                assert await ClockElection(other).try_acquire() is False, (
                    "positive control: while the clock lives, nobody else elects"
                )

            # THE KILL. From another session, so nothing in the dead clock
            # runs — and as the SAME role, because terminating another role's
            # backend needs pg_signal_backend membership the owner does not
            # have here. Measured: the owner-issued form raises
            # InsufficientPrivilege, which would have made this test fail for
            # a reason that has nothing to do with the property.
            killer = _worker_conn(clock_db)
            try:
                with killer.cursor() as cur:
                    # A zero timeout confirms signal delivery, not backend exit.
                    cur.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,))
                    assert cur.fetchone()[0] is True, (
                        "the clock backend did not terminate"
                    )
            finally:
                killer.close()

            async with successor.connect() as other:
                taken = await ClockElection(other).try_acquire()
                assert taken is True, (
                    "the dead clock's election outlived its session — no"
                    " successor could ever take over, and a SIGKILLed clock"
                    " would freeze the deployment's scheduling"
                )
                await other.execute(_t("SELECT pg_advisory_unlock_all()"))

            # Retire the killed connection DETERMINISTICALLY. Left to the
            # garbage collector it raises inside a finalizer, which pytest
            # escalates to PytestUnraisableExceptionWarning and an rc of 1 —
            # every test green and a red exit, which CI reads as a failure.
            with contextlib.suppress(Exception):
                await conn.invalidate()
            with contextlib.suppress(Exception):
                await conn.close()
        finally:
            await dead.dispose()
            await successor.dispose()


class TestADuplicatePlanSlotMintsNoSecondIntent:
    """The gate's third clause. Key 1 is the guard, and the election does not
    cover this edge — a duplicate `plan_slot` JOB is legal and harmless
    precisely because the INTENT insert is idempotent."""

    def _engine(self, clock_db):
        from sqlalchemy.ext.asyncio import create_async_engine

        return create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=2,
            max_overflow=0,
        )

    async def _tenant(self, conn, clock_db):
        from sqlalchemy import text as _t

        await conn.execute(
            _t("SELECT set_config('app.tenant_id', :v, false)"), {"v": clock_db["ws"]}
        )
        await conn.execute(_t("SELECT set_config('app.actor_kind', 'system', false)"))

    @pytest.mark.asyncio
    async def test_running_the_executor_twice_mints_one_intent(self, clock_db):
        from src.services.target import content_runway
        from src.services.target.scheduler import execute_plan_slot

        account = _new_account(clock_db)
        _new_media(clock_db)
        slot = _owner_exec(clock_db, "SELECT now()", fetch=True)[0][0]

        engine = self._engine(clock_db)
        try:
            async with engine.connect() as conn:
                await self._tenant(conn, clock_db)
                first = await execute_plan_slot(
                    conn,
                    workspace_id=clock_db["ws"],
                    ig_account_id=account,
                    slot_at=slot,
                    provider_account_ref=f"ref-{uuid.uuid4().hex[:8]}",
                    no_media_notice_after_seconds=24 * 3600,
                    low_runway_days=content_runway.LOW_RUNWAY_DAYS,
                )
                await conn.commit()
            assert first.intent_id is not None, "positive control: the first run minted"

            async with engine.connect() as conn:
                await self._tenant(conn, clock_db)
                second = await execute_plan_slot(
                    conn,
                    workspace_id=clock_db["ws"],
                    ig_account_id=account,
                    slot_at=slot,
                    provider_account_ref=f"ref-{uuid.uuid4().hex[:8]}",
                    no_media_notice_after_seconds=24 * 3600,
                    low_runway_days=content_runway.LOW_RUNWAY_DAYS,
                )
                await conn.commit()
        finally:
            await engine.dispose()

        assert second.intent_id is None, (
            "the duplicate execution minted a second intent"
        )
        assert (
            _owner_exec(
                clock_db,
                "SELECT count(*) FROM post_intents WHERE ig_account_id = %s"
                " AND schedule_slot_at = %s",
                (account, slot),
                fetch=True,
            )[0][0]
            == 1
        )

    def test_key_1_is_what_refuses_and_it_refuses_BY_NAME(self, clock_db):
        """Raw SQL against the shipped index, plus the drop proof."""
        account = _new_account(clock_db)
        media_a, media_b = _new_media(clock_db), _new_media(clock_db)
        slot = _owner_exec(clock_db, "SELECT now()", fetch=True)[0][0]
        insert = (
            "INSERT INTO post_intents (workspace_id, ig_account_id, media_item_id,"
            " provider_account_ref, approval_mode, schedule_slot_at, state)"
            " VALUES (%s, %s, %s, %s, 'manual', %s, 'scheduled')"
        )
        assert (
            _owner_exec(
                clock_db,
                insert,
                (clock_db["ws"], account, media_a, f"r-{uuid.uuid4().hex[:8]}", slot),
            )
            == 1
        ), "positive control: the first slot insert lands"

        conn = psycopg2.connect(clock_db["owner_stream"])
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute("SET app.actor_kind = 'migration'")
                with pytest.raises(pg_errors.UniqueViolation) as exc:
                    cur.execute(
                        insert,
                        (
                            clock_db["ws"],
                            account,
                            media_b,
                            f"r-{uuid.uuid4().hex[:8]}",
                            slot,
                        ),
                    )
                assert exc.value.diag.constraint_name == "uq_intent_slot", (
                    exc.value.diag.constraint_name
                )
        finally:
            conn.close()

        with _indexes_dropped(clock_db, "uq_intent_slot"):
            try:
                assert (
                    _owner_exec(
                        clock_db,
                        insert,
                        (
                            clock_db["ws"],
                            account,
                            media_b,
                            f"r-{uuid.uuid4().hex[:8]}",
                            slot,
                        ),
                    )
                    == 1
                ), "with key 1 gone the second slot row must insert — that is what"
                " proves the index was load-bearing"
            finally:
                _owner_exec(
                    clock_db,
                    "DELETE FROM post_intents WHERE ig_account_id = %s",
                    (account,),
                )

    def test_the_shipped_key_is_cadence_only(self, clock_db):
        """`fn_planned_serve` / `fn_planned_misses`'s contract, read from the catalog: one slot key,
        `uq_intent_slot`, with the cadence predicate."""
        defs = _owner_exec(
            clock_db,
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
            " AND tablename = 'post_intents'"
            " AND indexdef LIKE '%(workspace_id, ig_account_id, schedule_slot_at)%'",
            fetch=True,
        )
        assert len(defs) == 1, defs
        ((name, definition),) = defs
        assert name == "uq_intent_slot"
        assert definition.startswith("CREATE UNIQUE INDEX uq_intent_slot ON ")
        assert definition.endswith("WHERE (origin = 'cadence'::text)"), definition

    #: `plan_slot`'s insert as raw SQL, paired with an invalid conflict target
    #: that omits the partial index's origin predicate.
    SLOT_INSERT = (
        "INSERT INTO post_intents (workspace_id, ig_account_id, media_item_id,"
        " provider_account_ref, approval_mode, schedule_slot_at, origin)"
        " VALUES (%s, %s, %s, %s, 'manual', %s, %s)"
    )
    BARE = (
        " ON CONFLICT (workspace_id, ig_account_id, schedule_slot_at)"
        " DO NOTHING RETURNING id"
    )

    def _slot_row(self, clock_db, account, slot, origin="cadence"):
        ref = f"r-{uuid.uuid4().hex[:8]}"
        return (clock_db["ws"], account, _new_media(clock_db), ref, slot, origin)

    def test_on_the_cadence_key_alone_the_bare_spelling_raises(self, clock_db):
        """Why `fn_planned_serve` / `fn_planned_misses` ships only once every worker runs `post_intents.origin`'s spelling: against
        the partial key alone the predicate-less one finds no arbiter, so every
        cadence mint of a worker still running it raises."""
        account = _new_account(clock_db)
        slot = _owner_exec(clock_db, "SELECT now()", fetch=True)[0][0]
        row = self._slot_row(clock_db, account, slot)
        with pytest.raises(psycopg2.Error) as exc:
            _owner_exec(clock_db, self.SLOT_INSERT + self.BARE, row)
        assert "no unique or exclusion constraint matching" in str(exc.value)

    @pytest.mark.asyncio
    async def test_the_executor_holds_on_the_cadence_key_alone(self, clock_db):
        """`post_intents.origin`'s spelling as `plan_slot` runs it, on `fn_planned_serve` / `fn_planned_misses`'s cadence-only key: a
        duplicate execution still mints one intent, and a planned row at the
        slot's instant does not absorb the cadence mint. The predicate-less
        spelling would raise on the first execution here: no arbiter is left
        for it to infer."""
        account = _new_account(clock_db)
        _new_media(clock_db)  # the item plan_slot draws; the planned row brings its own
        slot = _owner_exec(clock_db, "SELECT now()", fetch=True)[0][0]
        try:
            assert (
                _owner_exec(
                    clock_db,
                    self.SLOT_INSERT,
                    self._slot_row(clock_db, account, slot, "planned"),
                )
                == 1
            ), "positive control: the planned row lands at the slot's instant"
            outcomes = [
                await _plan_slot(clock_db, account, 0, slot_at=slot) for _ in range(2)
            ]
            by_origin = dict(
                _owner_exec(
                    clock_db,
                    "SELECT origin, count(*) FROM post_intents"
                    " WHERE ig_account_id = %s AND schedule_slot_at = %s"
                    " GROUP BY origin",
                    (account, slot),
                    fetch=True,
                )
            )
        finally:
            _owner_exec(
                clock_db,
                "DELETE FROM post_intents WHERE ig_account_id = %s",
                (account,),
            )

        assert outcomes[0].intent_id is not None, "the planned row absorbed the mint"
        assert outcomes[1].intent_id is None, "the duplicate minted a second intent"
        assert by_origin == {"cadence": 1, "planned": 1}, by_origin


class TestEveryLegMintsWithADeadline:
    """fn_clock_tick deadlines: the clock's five legs mint `deadline_at`, from `run_at`.

    `jobs.enqueue` writes a deadline and `budget_exhausted` ends a job
    on either bound; `fn_clock_tick` hand-writes its INSERTs, so its legs mint
    the deadline themselves.

    THE ASSERTION IS THE ORIGIN, not the presence. A deadline of
    `now() + 6 hours` is also non-NULL, and for four of the five legs it is
    even correct, because they mint at `now()`. The singleton leg is the one
    that separates them: its `run_at` is the last completion plus the cadence,
    so a deadline anchored at mint is spent before the job is claimable and
    ends the job on its first run. The offboarding successor guards against
    the same defect, and the only way to see it here is to tick a
    clock whose next singleton is due well in the FUTURE.
    """

    def test_a_future_singleton_carries_its_deadline_from_run_at(self, clock_db):
        kind = _kind()
        cadence_s = 7 * 24 * 3600
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        # A completed run just now, so the next one is due a week out and the
        # two candidate anchors are a week apart rather than coincident.
        _owner_exec(
            clock_db,
            "INSERT INTO jobs (kind, workspace_id, lane, serialization_key,"
            " run_at, max_attempts, payload, state, updated_at)"
            " VALUES (%s, NULL, 'bulk', %s, now(), 3, '{\"v\": 1}'::jsonb,"
            "         'succeeded', now())",
            (kind, kind),
        )

        conn = _worker_conn(clock_db, autocommit=True)
        try:
            with conn.cursor() as cur:
                _raw_tick(cur, recurring={"v": 1, kind: cadence_s})
        finally:
            conn.close()

        row = _owner_exec(
            clock_db,
            "SELECT run_at > now() + interval '6 days',"
            "       deadline_at IS NOT NULL,"
            "       deadline_at - run_at,"
            "       deadline_at > now() + interval '6 days'"
            "  FROM jobs WHERE kind = %s AND state = 'ready'",
            (kind,),
            fetch=True,
        )
        assert len(row) == 1, "the tick minted exactly one successor"
        due_ahead, has_deadline, span, beyond_mint = row[0]

        assert due_ahead is True, (
            "positive control: this singleton must be due a week out, or the"
            " two anchors coincide and the test cannot tell them apart"
        )
        assert has_deadline is True, "083: every leg mints a deadline"
        assert span == timedelta(seconds=jobs.LANE_BUDGETS["bulk"][1]), (
            "the span is the bulk lane's budget — SQL cannot read"
            " LANE_BUDGETS, so this is what holds the copy in 083 to it"
        )
        assert beyond_mint is True, (
            "measured from RUN_AT, not from now(): a deadline anchored at mint"
            " would already be spent when this job first becomes claimable,"
            " and budget_exhausted would end the workflow on its first run"
        )
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))


class TestTheTickAndTheSweepAreBounded:
    """The gate's O(due), slot-storm and bounded-reaper clauses."""

    def _plan(self, clock_db, sql):
        conn = psycopg2.connect(clock_db["owner_stream"])
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute("SET enable_seqscan = off")
                cur.execute("EXPLAIN " + sql)
                return "\n".join(r[0] for r in cur.fetchall())
        finally:
            conn.close()

    def _index_def(self, clock_db, name):
        rows = _owner_exec(
            clock_db,
            "SELECT indexdef FROM pg_indexes WHERE indexname = %s",
            (name,),
            fetch=True,
        )
        return rows[0][0] if rows else None

    def test_the_due_scan_is_index_served_by_ix_ig_accounts_due(self, clock_db):
        """The O(due) clause, scoped to what a gate-sized table can show.

        Two claims, and the split is deliberate. That the predicate is
        INDEX-SERVABLE rather than a sequential scan is checkable here. That
        the planner PICKS a particular index is not — on a handful of rows it
        will choose whatever is cheapest, which can be an unrelated index.
        Production plan choice is not claimed.
        """
        _new_account(clock_db)
        plan = self._plan(
            clock_db,
            "SELECT a.id FROM ig_accounts a"
            " WHERE a.state = 'active' AND a.next_slot_at IS NOT NULL"
            "   AND a.next_slot_at <= now() ORDER BY a.next_slot_at",
        )
        assert "Seq Scan" not in plan, plan
        definition = self._index_def(clock_db, "ix_ig_accounts_due")
        assert definition is not None, "ix_ig_accounts_due is missing entirely"
        assert "next_slot_at" in definition, definition

    def test_a_slot_storm_inserts_within_the_tick_budget(self, clock_db):
        """More due accounts than `p_max`: the tick must stop at the budget,
        and the budget is a TOTAL across all four classes."""
        kind = _kind()
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = 'plan_slot'")
        for _ in range(7):
            _new_account(clock_db)

        budget = 3
        conn = _worker_conn(clock_db)
        try:
            with conn.cursor() as cur:
                counts = _raw_tick(
                    cur, max_inserts=budget, recurring={"v": 1, kind: 3600}
                )
        finally:
            conn.close()

        total = sum(counts)
        assert total <= budget, (
            f"the tick inserted {total} against a budget of {budget} —"
            f" {counts} — the bound is a TOTAL across classes, not per-leg"
        )
        assert counts[3] == 1, "positive control: the recurring leg did run"
        assert counts[0] >= 1, "positive control: the slot leg did run"
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))

    @pytest.mark.asyncio
    async def test_the_storm_is_bounded_THROUGH_THE_SERVICE_WRAPPER_TOO(self, clock_db):
        """The same bound, driven through `tick()` rather than the raw door.

        Without it, a wrapper that ignored its `max_inserts` and passed 10000
        would leave the whole gate green, because the storm test above calls
        the door directly. A wrapper whose parameter
        nothing exercises is a parameter in name only.
        """
        from sqlalchemy import text as _t
        from sqlalchemy.ext.asyncio import create_async_engine

        from src.services.target.scheduler import tick as service_tick

        kind = _kind()
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = 'plan_slot'")
        for _ in range(7):
            _new_account(clock_db)

        budget = 3
        engine = create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=1,
            max_overflow=0,
        )
        try:
            async with engine.connect() as conn:
                await conn.execute(
                    _t("SELECT set_config('app.tenant_id', :v, false)"),
                    {"v": clock_db["ws"]},
                )
                counts = await service_tick(
                    conn,
                    max_inserts=budget,
                    refresh_cadence_seconds=REFRESH_CADENCE_S,
                    recurring={"v": 1, kind: 3600},
                )
                await conn.commit()
        finally:
            await engine.dispose()

        total = sum(counts.values())
        assert total <= budget, (
            f"the wrapper inserted {total} against max_inserts={budget}"
            f" — {counts} — its budget parameter is not reaching the door"
        )
        assert counts["recurring_jobs"] == 1, "positive control: the tick ran"
        _owner_exec(clock_db, "DELETE FROM jobs WHERE kind = %s", (kind,))

    @pytest.mark.asyncio
    async def test_the_reaper_sweep_is_bounded_on_seeded_fixtures(self, clock_db):
        """More expired work than `p_lim`, one sweep, bounded."""
        from src.services.target.scheduler import execute_reap_expired
        from sqlalchemy.ext.asyncio import create_async_engine

        account = _new_account(clock_db)
        for _ in range(6):
            media = _new_media(clock_db)
            _owner_exec(
                clock_db,
                "INSERT INTO post_intents (workspace_id, ig_account_id, media_item_id,"
                " provider_account_ref, approval_mode, schedule_slot_at, state)"
                " VALUES (%s, %s, %s, %s, 'manual', now() - interval '2 hours',"
                " 'scheduled')",
                (
                    clock_db["ws"],
                    account,
                    media,
                    f"r-{uuid.uuid4().hex[:8]}",
                ),
            )
        overdue = _owner_exec(
            clock_db,
            "SELECT count(*) FROM post_intents WHERE ig_account_id = %s"
            " AND state = 'scheduled' AND schedule_slot_at < now()",
            (account,),
            fetch=True,
        )[0][0]
        assert overdue >= 6, "positive control: there is more work than the bound"

        engine = create_async_engine(
            async_url(clock_db["worker"]),
            pool_size=1,
            max_overflow=0,
        )
        try:
            touched = await execute_reap_expired(
                engine,
                limit=2,
                approval_ttl_seconds=APPROVAL_TTL_S,
                approved_ttl_seconds=APPROVED_TTL_S,
            )
        finally:
            await engine.dispose()

        assert touched <= 2, (
            f"the sweep touched {touched} rows against p_lim=2 — the bound is"
            " the sweep's TOTAL, and independent per-leg limits are the"
            " defect the door's own comment records"
        )
        assert touched >= 1, "positive control: the sweep did reap something"

    def test_the_intent_reap_leg_is_index_served_by_ix_intents_reap_slot(
        self, clock_db
    ):
        """Same scoping as the tick's. With `enable_seqscan` off on a
        handful of rows the planner can choose `uq_intent_live_subject`
        over `ix_intents_reap_slot`, which is a perfectly good plan and
        says nothing about production. Asserting a planner choice at gate
        scale is asserting an artifact of the fixture.
        """
        plan = self._plan(
            clock_db,
            "SELECT id FROM post_intents"
            " WHERE state IN ('scheduled','prompt_pending')"
            "   AND schedule_slot_at < now()"
            "   AND origin = 'cadence'",  # `fn_planned_serve` / `fn_planned_misses`: the leg takes cadence rows only
        )
        assert "Seq Scan" not in plan, plan
        definition = self._index_def(clock_db, "ix_intents_reap_slot")
        assert definition is not None, "ix_intents_reap_slot is missing entirely"
        assert "schedule_slot_at" in definition, definition


class TestTheClockReadsTheDatabaseClock:
    """The skew decision, asserted rather than left to a docstring.

    Host clocks skew (an RTC-less host does after a reboot), so "the scheduler
    is immune to host clock jumps" is a claim that must be checkable. It is:
    the door takes no timestamp, so every `<= now()` is evaluated in Postgres
    and a host whose wall clock moves cannot change which rows are due.
    """

    def test_fn_clock_tick_takes_no_timestamp_argument(self, clock_db):
        args = _owner_exec(
            clock_db,
            "SELECT pg_get_function_arguments(oid) FROM pg_proc"
            " WHERE proname = 'fn_clock_tick'",
            fetch=True,
        )[0][0]
        assert "timestamp" not in args.lower(), (
            f"the tick accepts a caller-supplied time ({args}) — the host's"
            " clock would then decide what is due, and host clocks skew"
        )
        assert "p_max" in args and "interval" in args

    def test_fn_reaper_sweep_takes_no_timestamp_argument_either(self, clock_db):
        args = _owner_exec(
            clock_db,
            "SELECT pg_get_function_arguments(oid) FROM pg_proc"
            " WHERE proname = 'fn_reaper_sweep'",
            fetch=True,
        )[0][0]
        assert "timestamp" not in args.lower(), args


def _new_source(clock_db, name):
    """A second connected folder (the connected folder is the group the mix
    weights)."""
    return str(
        _owner_exec(
            clock_db,
            "INSERT INTO media_sources (workspace_id, provider, config)"
            " VALUES (%s, 'gdrive', %s) RETURNING id",
            (
                clock_db["ws"],
                '{"v": 1, "folder_ref": "'
                + uuid.uuid4().hex[:10]
                + '", "folder_name": "'
                + name
                + '"}',
            ),
            fetch=True,
        )[0][0]
    )


def _new_media_in(clock_db, source_id, category=None):
    tag = uuid.uuid4().hex[:12]
    return str(
        _owner_exec(
            clock_db,
            "INSERT INTO media_items (workspace_id, source_id, content_hash,"
            " file_name, media_kind, provider_file_ref, category)"
            " VALUES (%s, %s, %s, %s, 'image', %s, %s) RETURNING id",
            (clock_db["ws"], source_id, tag, f"{tag}.jpg", tag, category),
            fetch=True,
        )[0][0]
    )


async def _plan_slot(clock_db, account, seed, *, slot_at=None):
    """One `plan_slot` for *account* at a slot *seed* seconds out (or at
    *slot_at*, to run one slot twice), drawn with a generator seeded by
    *seed*, as the worker."""
    import random

    from sqlalchemy import text as _t
    from sqlalchemy.ext.asyncio import create_async_engine

    from src.services.target import content_runway
    from src.services.target.scheduler import execute_plan_slot

    slot = (
        slot_at
        if slot_at is not None
        else _owner_exec(
            clock_db, "SELECT now() + make_interval(secs => %s)", (seed,), fetch=True
        )[0][0]
    )
    engine = create_async_engine(async_url(clock_db["worker"]))
    try:
        async with engine.connect() as conn:
            await conn.execute(
                _t("SELECT set_config('app.tenant_id', :v, false)"),
                {"v": clock_db["ws"]},
            )
            await conn.execute(
                _t("SELECT set_config('app.actor_kind', 'system', false)")
            )
            out = await execute_plan_slot(
                conn,
                workspace_id=clock_db["ws"],
                ig_account_id=account,
                slot_at=slot,
                provider_account_ref=f"ref-{uuid.uuid4().hex[:8]}",
                no_media_notice_after_seconds=24 * 3600,
                low_runway_days=content_runway.LOW_RUNWAY_DAYS,
                rng=random.Random(seed),
            )
            await conn.commit()
    finally:
        await engine.dispose()
    return out


def _set_mix(clock_db, mix, *, automatic=()):
    """`[(source_id, ratio)]`; the label rides along as `category`. The pool
    is workspace-wide and every earlier test leaves sources with media behind,
    and an unweighted folder is AUTOMATIC (it takes a share) — so every other
    connected folder is set Off here, except the ones named `automatic`."""
    _owner_exec(
        clock_db,
        "UPDATE category_post_case_mix SET effective_to = now()"
        " WHERE workspace_id = %s AND effective_to IS NULL",
        (clock_db["ws"],),
    )
    named = {str(s) for s, _ in mix} | {str(s) for s in automatic}
    others = _owner_exec(
        clock_db,
        "SELECT id FROM media_sources WHERE workspace_id = %s",
        (clock_db["ws"],),
        fetch=True,
    )
    rows = list(mix) + [(str(r[0]), 0.0) for r in others if str(r[0]) not in named]
    for source_id, ratio in rows:
        _owner_exec(
            clock_db,
            "INSERT INTO category_post_case_mix (workspace_id, source_id, category, ratio)"
            " VALUES (%s, %s, 'label', %s)",
            (clock_db["ws"], source_id, ratio),
        )


class TestTheCategoryMixShapesTheDraw:
    """On the real table (a two-folder mix, news 70 / tips 30): the draw
    is weighted over the mix categories that have eligible media; a weighted
    category with nothing to post is never drawn; no mix means the whole
    pool, oldest first."""

    async def _tenant(self, conn, clock_db):
        from sqlalchemy import text as _t

        await conn.execute(
            _t("SELECT set_config('app.tenant_id', :v, false)"), {"v": clock_db["ws"]}
        )
        await conn.execute(_t("SELECT set_config('app.actor_kind', 'system', false)"))

    def _engine(self, clock_db):
        from sqlalchemy.ext.asyncio import create_async_engine

        return create_async_engine(async_url(clock_db["worker"]))

    async def _plan(self, clock_db, account, seed):
        return await _plan_slot(clock_db, account, seed)

    def _source_of(self, clock_db, intent_id):
        return str(
            _owner_exec(
                clock_db,
                "SELECT m.source_id FROM post_intents p JOIN media_items m ON m.id = p.media_item_id"
                " WHERE p.id = %s",
                (intent_id,),
                fetch=True,
            )[0][0]
        )

    @pytest.mark.asyncio
    async def test_a_one_folder_mix_draws_only_that_folder(self, clock_db):
        account = _new_account(clock_db)
        news, tips = _new_source(clock_db, "news"), _new_source(clock_db, "tips")
        for _ in range(3):
            _new_media_in(clock_db, news)
            _new_media_in(clock_db, tips)
        _set_mix(clock_db, [(tips, 1.0)])
        drawn = set()
        for seed in range(3):
            out = await self._plan(clock_db, account, seed)
            assert out.intent_id is not None
            drawn.add(self._source_of(clock_db, out.intent_id))
        assert drawn == {tips}

    @pytest.mark.asyncio
    async def test_a_weighted_folder_with_no_media_yields_to_the_others(self, clock_db):
        account = _new_account(clock_db)
        news, ghosts = _new_source(clock_db, "news"), _new_source(clock_db, "ghosts")
        _new_media_in(clock_db, news)
        _set_mix(clock_db, [(news, 0.3), (ghosts, 0.7)])
        out = await self._plan(clock_db, account, 7)
        assert out.intent_id is not None
        assert self._source_of(clock_db, out.intent_id) == news

    @pytest.mark.asyncio
    async def test_an_off_folder_is_never_drawn(self, clock_db):
        account = _new_account(clock_db)
        news, archive = (
            _new_source(clock_db, "news"),
            _new_source(clock_db, "archive"),
        )
        # One file per draw: a drawn file carries a live intent for this
        # account and leaves the eligible pool until it resolves.
        for _ in range(4):
            _new_media_in(clock_db, news)
            _new_media_in(clock_db, archive)
        _set_mix(clock_db, [(news, 1.0), (archive, 0.0)])
        for seed in range(4):
            out = await self._plan(clock_db, account, seed)
            assert out.intent_id is not None
            assert self._source_of(clock_db, out.intent_id) != archive

    @pytest.mark.asyncio
    async def test_a_locked_item_is_never_drawn(self, clock_db):
        """The draw excludes workspace-wide locks. Every item of the weighted
        folder is put on hold, so it has nothing eligible and the pool answers
        with something from another folder."""
        account = _new_account(clock_db)
        news, tips = _new_source(clock_db, "news"), _new_source(clock_db, "tips")
        _new_media_in(clock_db, news)
        _new_media_in(clock_db, tips)
        _owner_exec(
            clock_db,
            "INSERT INTO post_locks (workspace_id, media_item_id, kind)"
            " SELECT workspace_id, id, 'hold' FROM media_items"
            " WHERE workspace_id = %s AND source_id = %s",
            (clock_db["ws"], news),
        )
        _set_mix(clock_db, [(news, 1.0)], automatic=[tips])
        out = await self._plan(clock_db, account, 11)
        assert out.intent_id is not None
        assert self._source_of(clock_db, out.intent_id) != news

    @pytest.mark.asyncio
    async def test_an_unweighted_folder_is_automatic_and_shares_by_its_media(
        self, clock_db
    ):
        """A folder with no row posts in proportion to its
        files, capped at the smallest explicit weight on the final split."""
        account = _new_account(clock_db)
        news, events = _new_source(clock_db, "news"), _new_source(clock_db, "events")
        for _ in range(8):
            _new_media_in(clock_db, news)
            _new_media_in(clock_db, events)
        _set_mix(clock_db, [(news, 1.0)], automatic=[events])
        drawn = set()
        for seed in range(8):
            out = await self._plan(clock_db, account, seed)
            assert out.intent_id is not None
            drawn.add(self._source_of(clock_db, out.intent_id))
        assert drawn == {news, events}, "the automatic folder posts too, never alone"

    @pytest.mark.asyncio
    async def test_a_removed_folders_media_never_posts(self, clock_db):
        """Remove is a pause with a flag; the media rows stay. They are not a
        pool to fall back on — that is the whole point."""
        account = _new_account(clock_db)
        news, gone = _new_source(clock_db, "news"), _new_source(clock_db, "gone")
        _new_media_in(clock_db, gone)
        _owner_exec(
            clock_db,
            "UPDATE media_sources SET state = 'paused',"
            " config = config || '{\"removed\": true}'::jsonb WHERE id = %s",
            (gone,),
        )
        _set_mix(clock_db, [(news, 1.0)])
        out = await self._plan(clock_db, account, 2)
        assert out.intent_id is None, "news is empty and the removed folder is no pool"

    @pytest.mark.asyncio
    async def test_a_folder_paused_by_a_disconnect_is_not_drawn_until_drive_is_back(
        self, clock_db
    ):
        """A disconnected Drive leaves its folders paused and connected. Nothing in
        them can be fetched, so a slot spent on one is lost: the others take its
        share, and a reconnect gives it back."""
        account = _new_account(clock_db)
        news, events = _new_source(clock_db, "news"), _new_source(clock_db, "events")
        for _ in range(8):
            _new_media_in(clock_db, news)
            _new_media_in(clock_db, events)
        _set_mix(clock_db, [(news, 0.5), (events, 0.5)])

        async def drawn(seeds):
            minted = [await self._plan(clock_db, account, seed) for seed in seeds]
            return {self._source_of(clock_db, out.intent_id) for out in minted}

        def folder(state):
            _owner_exec(
                clock_db,
                "UPDATE media_sources SET state = %s WHERE id = %s",
                (state, events),
            )

        folder("paused")
        assert await drawn(range(6)) == {news}
        folder("active")
        assert await drawn(range(10, 18)) == {news, events}

    @pytest.mark.asyncio
    async def test_a_name_keyed_row_from_before_071_is_ignored(self, clock_db):
        """A name-keyed mix row (no source_id) shapes nothing: every
        folder is automatic while the mix holds no source-keyed row."""
        account = _new_account(clock_db)
        news = _new_source(clock_db, "news")
        _new_media_in(clock_db, news)
        _owner_exec(
            clock_db,
            "INSERT INTO category_post_case_mix (workspace_id, category, ratio)"
            " VALUES (%s, 'ghost', 1.0)",
            (clock_db["ws"],),
        )
        out = await self._plan(clock_db, account, 5)
        assert out.intent_id is not None


class TestNeverPostedFilesGoInTheFoldersShuffledOrder:
    """Never-posted files go in the folder's shuffled order — the row's
    random id — and once everything has posted, the least-recently-posted
    file goes first so a small folder rotates."""

    async def _plan(self, clock_db, account, seed):
        return await _plan_slot(clock_db, account, seed)

    def _media_of(self, clock_db, intent_id):
        return str(
            _owner_exec(
                clock_db,
                "SELECT media_item_id FROM post_intents WHERE id = %s",
                (intent_id,),
                fetch=True,
            )[0][0]
        )

    @pytest.mark.asyncio
    async def test_the_draw_follows_the_shuffle_key_not_the_index_order(self, clock_db):
        account = _new_account(clock_db)
        folder = _new_source(clock_db, "batch")
        indexed = [_new_media_in(clock_db, folder) for _ in range(8)]
        _set_mix(clock_db, [(folder, 1.0)])
        drawn = []
        for seed in range(8):
            out = await self._plan(clock_db, account, 100 + seed)
            assert out.intent_id is not None
            drawn.append(self._media_of(clock_db, out.intent_id))
        # The row's random id is the shuffle key: every file once, in id
        # order — which has nothing to do with the order they were indexed.
        assert drawn == sorted(indexed), "the folder's fixed shuffled order"

    @pytest.mark.asyncio
    async def test_once_everything_has_posted_the_least_recent_goes_first(
        self, clock_db
    ):
        account = _new_account(clock_db)
        folder = _new_source(clock_db, "rotating")
        files = [_new_media_in(clock_db, folder) for _ in range(3)]
        _set_mix(clock_db, [(folder, 1.0)])
        # Posted on three different days; the middle one longest ago.
        for media, days in zip(files, (2, 9, 5)):
            _owner_exec(
                clock_db,
                "UPDATE media_items SET last_posted_at = now() - make_interval(days => %s)"
                " WHERE id = %s",
                (days, media),
            )
        out = await self._plan(clock_db, account, 41)
        assert out.intent_id is not None
        assert self._media_of(clock_db, out.intent_id) == files[1]

"""Scheduler election and retention without a database.

The election's truth is PostgreSQL's (re-entrancy, sessions), and
`tests/scripts/test_scheduler_clock_gate.py` proves it there. This pins the
shape that keeps the hold count at one, so a change back to a bare
`pg_try_advisory_lock` per tick fails without a database too.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from src.services.target.scheduler import (
    CLOCK_ELECTION_KEY,
    ClockElection,
    execute_retention_sweep,
)


class _Conn:
    """Answers each `execute` from a queue and records what was sent."""

    def __init__(self, *answers):
        self.sent = []
        self._answers = list(answers)

    async def execute(self, statement, params=None):
        self.sent.append((str(statement), params))
        answer = self._answers.pop(0) if self._answers else None
        return SimpleNamespace(scalar=lambda: answer)


async def test_every_election_is_one_statement_that_confirms_before_it_takes():
    conn = _Conn(True, True, True)
    election = ClockElection(conn)
    for _ in range(3):
        assert await election.try_acquire() is True
    assert len(conn.sent) == 3, "one statement per tick, whether it takes or confirms"
    sql, params = conn.sent[0]
    assert "pg_locks" in sql and "pg_backend_pid()" in sql, (
        "it must confirm its own session's hold"
    )
    assert "pg_try_advisory_lock" in sql, "and take the lock only when it holds none"
    assert params == {"k": CLOCK_ELECTION_KEY}


async def test_the_database_answer_is_the_flag():
    conn = _Conn(True, False)
    election = ClockElection(conn)
    assert await election.try_acquire() is True and election.held is True
    assert await election.try_acquire() is False and election.held is False


async def test_release_unlocks_once_and_only_when_held():
    conn = _Conn(True, True)
    election = ClockElection(conn)
    await election.release()
    assert conn.sent == [], "nothing held, nothing sent"
    await election.try_acquire()
    await election.release()
    await election.release()  # idempotent
    unlocks = [sql for sql, _ in conn.sent if "pg_advisory_unlock" in sql]
    assert len(unlocks) == 1


async def test_slow_counters_leave_time_for_auth_cleanup(monkeypatch):
    loop = asyncio.get_running_loop()
    now = loop.time()
    monkeypatch.setattr(loop, "time", lambda: now)
    calls = []

    async def execute(statement, params):
        nonlocal now
        if "fn_retention_batch" in str(statement):
            calls.append("counters")
            # Advance past the first half without sleeping in real time.
            now += 2.6
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            pytest.fail("the counter transaction exceeded its share")
        assert "fn_auth_plane_sweep" in str(statement)
        calls.append("auth")
        return SimpleNamespace(scalar_one=lambda: 0)

    @asynccontextmanager
    async def session():
        try:
            yield SimpleNamespace(execute=execute)
        except asyncio.CancelledError:
            calls.append("rollback")
            raise

    assert (
        await execute_retention_sweep(
            session, keep_seconds=604800, batch=1, budget_seconds=5
        )
        == 0
    )
    assert calls == ["counters", "rollback", "auth"]


async def test_retention_propagates_an_independent_timeout():
    def session():
        raise TimeoutError("session unavailable")

    with pytest.raises(TimeoutError, match="session unavailable"):
        await execute_retention_sweep(
            session, keep_seconds=604800, batch=1, budget_seconds=5
        )


@pytest.mark.parametrize("batch", [None, 0, -1, True])
async def test_retention_refuses_an_invalid_limit_before_opening_a_session(batch):
    def session():
        pytest.fail("invalid batch reached the database")

    with pytest.raises(ValueError, match="positive batch"):
        await execute_retention_sweep(
            session, keep_seconds=604800, batch=batch, budget_seconds=5
        )

"""A transient failure must leave the lease heartbeat running."""

from unittest.mock import AsyncMock

from src.services.target import jobs


async def test_failed_beat_closes_connection_then_recovers(monkeypatch):
    failed, healthy = AsyncMock(), AsyncMock()
    connect = AsyncMock(side_effect=[failed, healthy])
    heartbeat = jobs.LeaseHeartbeat(connect, interval_seconds=1, lease_seconds=60)
    heartbeat.register("lease")
    extend = AsyncMock(side_effect=[ConnectionError(), 1])
    monkeypatch.setattr(jobs, "extend_leases", extend)

    # Observe the running loop between beats without relying on a wall clock.
    counts = []

    async def tick(stop, interval):
        counts.append(heartbeat.consecutive_failures)
        return len(counts) == 3

    monkeypatch.setattr(jobs, "wait_or_stop", tick)
    await heartbeat.run()
    assert counts == [0, 1, 0]
    assert heartbeat.beats == 1
    failed.close.assert_awaited_once()
    healthy.close.assert_awaited_once()

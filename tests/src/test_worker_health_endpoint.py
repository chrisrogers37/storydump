"""The target root's /health endpoint (#942).

The property these cover is not "the response is right" — it is that a
listener exists at all: Railway times the socket, so a root that binds no port
fails its deploy check however healthy it is. The load-bearing test is
`test_the_listener_answers_while_the_first_db_connection_is_still_blocking`:
it fails for any root that binds the port only after its first connection.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.target import unit_of_work as uow, worker_health
from tests.src.runtime_role import RoleProbe


class _Loop:
    def __init__(self, lane):
        self.lane = lane
        self.processed, self.parked, self.failures, self.fenced = 3, 1, 0, 0


@pytest.mark.parametrize("service", ["api", "worker"])
def test_refused_process_does_not_join_stalled_resolver(tmp_path, service):
    """Run only the refusal wrapper with a simulated checkout in a clean child."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[2])
    program = """
import asyncio, threading, sys
from src.services.target import unit_of_work as uow

class AuthFailure(Exception):
    sqlstate = "28P01"

class Offline:
    async def connect(self):
        # An earlier lookup is still in an OS thread when the next
        # checkout gets a definitive authentication rejection.
        asyncio.get_running_loop().run_in_executor(None, threading.Event().wait, 45)
        raise AuthFailure("private database address")

    async def dispose(self):
        pass

async def qualify():
    await uow.qualify_runtime(Offline(), expected="svc_worker")

uow.ROLE_CHECK_SECONDS = 0.1
if sys.argv[1] == "api":
    import uvicorn
    from uvicorn.lifespan.on import LifespanOn
    from src.api import app as api
    async def never(*args):
        raise AssertionError("unqualified startup")
    api._require_key_ring = lambda: None
    api._register_webhook = api._sample_webhook_live = never
    api.app.state.engine = Offline()
    cfg = uvicorn.Config("src.api.app:app", proxy_headers=False, log_config=None, ws="none")
    cfg.load()
    asyncio.run(LifespanOn(cfg).startup())
else:
    from src import worker
    asyncio.run(worker._process_lifetime(qualify()))
"""
    child = subprocess.run(
        [sys.executable, "-B", "-c", program, service],
        cwd=tmp_path,
        env={
            "HOME": str(tmp_path),
            "PYTHONPATH": root,
            "PATH": os.defpath,
            "RAILWAY_ENVIRONMENT_NAME": "production",
        },
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert child.returncode == 2
    assert b"database authentication rejected" in child.stderr
    assert b"private database address" not in child.stderr
    assert b"Traceback" not in child.stderr


class _Clock:
    def __init__(self, ticks=0):
        self.ticks = ticks
        self.inserts, self.elected, self.consecutive_failures = 0, True, 0


class _Heartbeat:
    beats, short_beats, consecutive_failures = 12, 0, 0


class _Config:
    clock_interval_seconds = 10.0
    # run() arms the loop watchdog from these before its first step.
    loop_stall_seconds = 300.0
    loop_beat_seconds = 5.0


class _App:
    def __init__(self, clock=None):
        self.loops = [_Loop("interactive"), _Loop("bulk")]
        self.clock = clock
        self.heartbeat = _Heartbeat()
        self.config = _Config()
        self.is_production = False
        self.deps = SimpleNamespace(transport=None, past_posts_client=None)


def _parse(raw: bytes):
    head, _, body = raw.partition(b"\r\n\r\n")
    return head.decode().splitlines()[0], json.loads(body)


class TestVerdict:
    def test_booting_is_healthy_with_no_grace_constant(self):
        # clock is None: connections and the election have not happened yet. No
        # grace is needed: at its first moment this root has nothing stale to
        # report, by construction.
        status, body = _parse(worker_health.HealthState(_App(clock=None)).response())
        assert "200" in status
        assert body["status"] == "healthy"
        assert body["observables"]["clock"] == "unstarted"

    def test_an_advancing_clock_is_healthy(self):
        clock = _Clock(ticks=5)
        state = worker_health.HealthState(_App(clock=clock))
        assert "200" in _parse(state.response())[0]
        clock.ticks = 6
        assert "200" in _parse(state.response())[0]

    def test_a_stuck_worker_503s_because_a_restart_repairs_it(self, monkeypatch):
        # Alive but not advancing: supervise() cannot see this — the task has
        # not exited — so it is the one failure this endpoint adds.
        clock = _Clock(ticks=5)
        state = worker_health.HealthState(_App(clock=clock))
        t = [1000.0]
        monkeypatch.setattr(worker_health, "monotonic", lambda: t[0])
        assert "200" in _parse(state.response())[0]  # first observation
        t[0] += 10.0 * worker_health.STALE_INTERVAL_MULTIPLE + 1
        status, body = _parse(state.response())  # ticks unchanged since
        assert "503" in status
        assert body["status"] == "unhealthy"
        assert body["stalled_seconds"] > 0

    def test_consecutive_failures_are_reported_but_do_NOT_gate(self):
        # Deliberate: a database blip would raise these on a worker that
        # recovers, and 503-ing would spend restartPolicyMaxRetries restarting
        # through an outage no restart fixes. Diagnostic, not a gate.
        clock = _Clock(ticks=5)
        clock.consecutive_failures = 99
        status, body = _parse(worker_health.HealthState(_App(clock=clock)).response())
        assert "200" in status
        assert body["observables"]["clock"]["consecutive_failures"] == 99

    def test_response_framing_is_valid_http(self):
        raw = worker_health.HealthState(_App(clock=_Clock(1))).response()
        head, _, body = raw.partition(b"\r\n\r\n")
        assert f"Content-Length: {len(body)}".encode() in head
        assert b"Content-Type: application/json" in head


class TestTheListenerBindsEarly:
    @pytest.mark.asyncio
    async def test_the_listener_answers_while_the_first_db_connection_is_still_blocking(
        self, monkeypatch
    ):
        """Railway times the socket, not the program.

        Drives the real `run()` with an engine whose first `connect()` never
        returns, and asserts /health is already answering: a listener bound
        only after the first connection cannot pass.
        """
        import src.worker as worker

        # Ephemeral port: a fixed one collides with a leaked listener from a
        # previous run and fails for a reason that has nothing to do with the
        # behaviour under test.
        monkeypatch.setenv("PORT", "0")
        monkeypatch.setenv("WORKER_HEALTH_HOST", "127.0.0.1")
        blocked = asyncio.Event()

        class _Engine:
            dispose = AsyncMock()

            async def connect(self):
                blocked.set()
                await asyncio.sleep(3600)  # the slow startup step, forever

        app = _App(clock=None)
        app.engine = _Engine()
        run_task = asyncio.create_task(worker.run(app, stop=asyncio.Event()))
        try:
            # Race the two: if run() dies before reaching connect(), surface ITS
            # exception rather than an opaque wait_for timeout.
            waiter = asyncio.create_task(blocked.wait())
            done, _ = await asyncio.wait(
                {waiter, run_task}, timeout=5, return_when=asyncio.FIRST_COMPLETED
            )
            if run_task in done:
                waiter.cancel()
                raise AssertionError(
                    f"run() exited before the first connect(): {run_task.exception()!r}"
                )
            assert waiter in done, "run() never reached the first connect()"

            port = app.health_server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /health HTTP/1.1\r\n\r\n")
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(4096), timeout=5)
            writer.close()
            await writer.wait_closed()
            status, body = _parse(raw)
            assert "200" in status, f"health must answer during startup, got {status}"
            assert body["observables"]["clock"] == "unstarted"
        finally:
            run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)
            assert not app.health_server.is_serving()
            app.engine.dispose.assert_awaited_once()


class TestProductionReadiness:
    @pytest.mark.parametrize(
        "environment, status", [(" Production ", "503"), ("local", "200")]
    )
    def test_composition_selects_the_hold(self, environment, status):
        from src import worker

        app = worker.compose(
            engine=object(),
            config=worker.WorkerConfig(),
            env={"RAILWAY_ENVIRONMENT_NAME": environment},
        )
        assert status in _parse(worker_health.HealthState(app).response())[0]

    @pytest.fixture
    async def startup(self, monkeypatch):
        import src.worker as worker

        probe = RoleProbe("svc_worker")
        app = _App()
        app.engine = SimpleNamespace(connect=probe.connect, dispose=probe.dispose)
        app.deps = SimpleNamespace(transport=AsyncMock(), past_posts_client=AsyncMock())
        app.is_production = True
        state = worker_health.HealthState(app)
        server = AsyncMock()
        work = AsyncMock()
        stop = asyncio.Event()

        async def serve(bound):
            assert bound is app
            assert "503" in _parse(state.response())[0]
            assert not probe.checkout.started.is_set()
            return server

        monkeypatch.setattr(
            asyncio.get_running_loop(), "add_signal_handler", lambda *args: None
        )
        monkeypatch.setattr(worker_health, "serve_health", serve)
        monkeypatch.setattr(worker, "_run_qualified", work)
        yield SimpleNamespace(
            start=lambda: asyncio.create_task(worker._run(app, stop=stop)),
            probe=probe,
            work=work,
            state=state,
            stop=stop,
            app=app,
        )
        server.__aexit__.assert_awaited_once()
        probe.dispose.assert_awaited_once()
        app.deps.transport.aclose.assert_awaited_once()
        app.deps.past_posts_client.aclose.assert_awaited_once()
        assert probe.close.await_count == int(probe.sample.started.is_set())

    @pytest.mark.parametrize("stop", [False, True])
    async def test_unavailable_worker_waits_without_starting_tasks(self, startup, stop):
        s = startup
        first = asyncio.Event()
        calls = 0

        async def recover():
            nonlocal calls
            calls += 1
            if calls == 1:
                first.set()
                raise ConnectionResetError("private endpoint")
            return await s.probe.connect()

        s.app.engine.connect = recover
        task = s.start()
        await asyncio.wait_for(first.wait(), 1)
        assert "503" in _parse(s.state.response())[0]
        s.work.assert_not_called()
        if stop:
            s.stop.set()
            with pytest.raises(uow.RuntimeRoleRefused):
                await asyncio.wait_for(task, 1)
            assert calls == 1
            s.work.assert_not_called()
        else:
            await asyncio.wait_for(task, 4)
            assert calls == 2
            s.work.assert_awaited_once()

    async def test_held_from_bind_through_both_stages(self, startup):
        s = startup

        async def observe(app, stop, conn):
            assert "200" in _parse(s.state.response())[0]
            s.probe.close.assert_not_called()

        s.work.side_effect = observe
        s.probe.checkout.release.clear()
        s.probe.sample.release.clear()
        task = s.start()
        for stage in (s.probe.checkout, s.probe.sample):
            await asyncio.wait_for(stage.started.wait(), 2)
            status, body = _parse(s.state.response())
            assert "503" in status and body["observables"]["clock"] == "unstarted"
            s.work.assert_not_called()
            stage.release.set()
        await asyncio.wait_for(task, 2)
        s.work.assert_awaited_once_with(s.app, s.stop, s.probe)

    @pytest.mark.parametrize("stage_name", ["checkout", "sample"])
    @pytest.mark.parametrize("failure", ["stop", "timeout", "cancel"])
    async def test_hanging_stage_is_cancelled_and_joined(
        self, startup, monkeypatch, stage_name, failure
    ):
        s = startup
        if failure == "timeout":
            monkeypatch.setattr(uow, "ROLE_CHECK_SECONDS", 0.05)
        stage = getattr(s.probe, stage_name)
        stage.release.clear()
        task = s.start()
        await asyncio.wait_for(stage.started.wait(), 2)
        assert "503" in _parse(s.state.response())[0]
        if failure == "stop":
            s.stop.set()
        elif failure == "cancel":
            task.cancel()
        if failure == "timeout":
            await asyncio.wait_for(stage.finished.wait(), 2)
            assert "503" in _parse(s.state.response())[0]
            s.stop.set()
        expected = (
            asyncio.CancelledError if failure == "cancel" else uow.RuntimeRoleRefused
        )
        with pytest.raises(expected):
            await asyncio.wait_for(task, 2)
        assert stage.finished.is_set()
        assert "503" in _parse(s.state.response())[0]
        s.work.assert_not_called()

    @pytest.mark.parametrize("failure", ["wrong", "query"])
    async def test_rejected_probe_stays_closed_through_cleanup(
        self, startup, failure, caplog
    ):
        s = startup
        if failure == "wrong":
            s.probe.row["user"] = "svc_ingress"
        else:
            s.probe.row = ValueError("private driver detail")
        closing, release = asyncio.Event(), asyncio.Event()

        async def hold():
            closing.set()
            await release.wait()

        s.probe.close.side_effect = hold
        task = s.start()
        await asyncio.wait_for(closing.wait(), 2)
        assert "503" in _parse(s.state.response())[0]
        release.set()
        with pytest.raises(uow.RuntimeRoleRefused) as caught:
            await asyncio.wait_for(task, 2)
        assert "private driver detail" not in str(caught.value) + caplog.text
        s.work.assert_not_called()

    async def test_cleanup_error_does_not_mask_refusal_or_skip_other_closes(
        self, startup, caplog
    ):
        s = startup
        s.probe.row = None
        s.probe.close.side_effect = RuntimeError("private close detail")
        with pytest.raises(uow.RuntimeRoleRefused) as error:
            await s.start()
        assert "private close detail" not in str(error.value) + caplog.text
        s.work.assert_not_called()

    async def test_cancel_acknowledgment_cannot_hold_worker_startup(
        self, startup, monkeypatch
    ):
        s = startup
        monkeypatch.setattr(uow, "ROLE_CHECK_SECONDS", 0.05)
        monkeypatch.setattr(uow, "_FAILED_STARTUP_CLOSE_SECONDS", 0.05)
        # Exercise one bounded attempt without the outer retry delay.
        monkeypatch.setattr(uow, "wait_for_runtime", uow.qualify_runtime)
        s.probe.sample.wait = s.probe.stalled_driver
        async with asyncio.timeout(1):
            with pytest.raises(uow.RuntimeRoleRefused, match="timed out"):
                await s.start()
        s.probe.terminate.assert_called_once()
        assert "503" in _parse(s.state.response())[0]
        s.work.assert_not_called()

    async def test_checkout_time_counts_against_the_sample(self, startup, monkeypatch):
        # Exercise one bounded attempt without the outer retry delay.
        monkeypatch.setattr(uow, "wait_for_runtime", uow.qualify_runtime)
        # Move the loop clock forward without scheduling a wall-clock race.
        s = startup
        loop = asyncio.get_running_loop()
        original = loop.time
        elapsed = 0.0
        monkeypatch.setattr(loop, "time", lambda: original() + elapsed)
        s.probe.checkout.release.clear()
        s.probe.sample.release.clear()
        task = s.start()
        await asyncio.wait_for(s.probe.checkout.started.wait(), 2)
        elapsed = 0.75 * uow.ROLE_CHECK_SECONDS
        s.probe.checkout.release.set()
        await asyncio.wait_for(s.probe.sample.started.wait(), 2)
        elapsed = 1.1 * uow.ROLE_CHECK_SECONDS
        with pytest.raises(uow.RuntimeRoleRefused, match="timed out"):
            await asyncio.wait_for(task, 2)
        assert s.probe.sample.finished.is_set()
        s.work.assert_not_called()


@pytest.mark.asyncio
async def test_idle_probe_expires_and_frees_capacity(monkeypatch):
    monkeypatch.setenv("PORT", "0")
    monkeypatch.setenv("WORKER_HEALTH_HOST", "127.0.0.1")
    monkeypatch.setattr(worker_health, "HEALTH_READ_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(worker_health, "MAX_HEALTH_CONNECTIONS", 1)
    async with await worker_health.serve_health(_App()) as server:
        address = server.sockets[0].getsockname()
        assert address[0] == "127.0.0.1"
        reader, writer = await asyncio.open_connection(*address)
        try:
            assert await asyncio.wait_for(reader.read(), 2) == b""
        finally:
            writer.close()
            await writer.wait_closed()

        reader, writer = await asyncio.open_connection(*address)
        try:
            writer.write(b"GET /health HTTP/1.1\r\n\r\n")
            assert b"200 OK" in await asyncio.wait_for(reader.read(), 2)
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.mark.asyncio
async def test_excess_probe_is_closed_before_idle_timeout(monkeypatch):
    monkeypatch.setenv("PORT", "0")
    monkeypatch.setenv("WORKER_HEALTH_HOST", "127.0.0.1")
    monkeypatch.setattr(worker_health, "HEALTH_READ_TIMEOUT_SECONDS", 30)
    monkeypatch.setattr(worker_health, "MAX_HEALTH_CONNECTIONS", 1)
    async with await worker_health.serve_health(_App()) as server:
        address = server.sockets[0].getsockname()
        first, idle = await asyncio.open_connection(*address)
        try:
            reader, writer = await asyncio.open_connection(*address)
            try:
                assert await asyncio.wait_for(reader.read(), 2) == b""
            finally:
                writer.close()
                await writer.wait_closed()
            idle.write(b"GET /health HTTP/1.1\r\n\r\n")
            assert b"200 OK" in await asyncio.wait_for(first.read(), 2)
        finally:
            idle.close()
            await idle.wait_closed()

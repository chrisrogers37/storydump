"""The WORKER root's raw-socket ``/health`` endpoint (#942).

Named `worker_health` rather than `health` because "health" already means
three other things in this package: the API's own ``/health`` route
(`src/api/app.py`), the CLI's `storydump health` verb, and the
`scheduling_health`/`posting_health` estate views sitting beside this file.
This one is neither a route nor a view — it is an `asyncio.start_server`
listener the worker process binds for Railway's probe, and nothing else
imports it (#1325).

`railway.toml` sets ``healthcheckPath = "/health"`` for both services; this
listener answers it for the worker (#1216; `src/main.py` dispatches here).

The rule this module applies to the target root: start the listener BEFORE
the slow steps, because Railway is timing the socket, not the program.

## What 200 means here

The target root is fail-fast: `supervise()` turns ANY supervised task
death into `WorkerTaskDied`, and `main()` turns that into `SystemExit(1)`. A
dead task therefore takes the process with it, and the socket stops answering —
a stronger signal than a 503, and one this endpoint could not improve on.

After production role verification, the failure this endpoint can see that
the supervisor cannot is a worker
that is ALIVE but STUCK: a task blocked forever inside its loop has not exited,
so `supervise` never fires, and the counters simply stop moving. That is the
condition a restart actually repairs.
(When the event loop itself stops turning, this listener stops with it: that
case is `loop_watchdog`'s.)

**Deliberately NOT a threshold on `consecutive_failures`.** Those counters are
documented as "what a liveness check reads" (`scheduler.Clock`,
`outbox.OutboxPoller`), and they are reported in the body — but a database blip
would raise them on a worker that is going to recover, and 503-ing would spend
`restartPolicyMaxRetries` restarting through an outage no restart can fix. They
are diagnostic here, not a gate.

The listener binds before checkout. In production it answers 503 until the
database login and policies have been verified. Clock staleness still starts
at the first observation of a started clock, with no grace constant.
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import suppress
from time import monotonic

from src.utils.logger import logger

#: Multiple of the clock interval after which a non-advancing clock is stale:
#: twice the expected interval (#1216).
STALE_INTERVAL_MULTIPLE = 2.0

HEALTH_READ_TIMEOUT_SECONDS = 3.0
MAX_HEALTH_CONNECTIONS = 32


class HealthState:
    """Tracks whether the clock is still advancing, sampled on each probe.

    Sampling on the probe rather than from a background task is deliberate: a
    supervised sampler would be one more task that can die, and its death would
    be reported by the very mechanism this endpoint exists to complement.
    """

    def __init__(self, app) -> None:
        self._app = app
        self._last_ticks: int | None = None
        self._last_change: float | None = None

    def _clock_stalled_for(self) -> float | None:
        """Seconds the clock has been stuck, or None if it is fine/unstarted."""
        clock = getattr(self._app, "clock", None)
        if clock is None:
            # Still booting — connections and the election have not happened.
            # Not stale; there is nothing yet that could be.
            return None
        now = monotonic()
        ticks = getattr(clock, "ticks", 0)
        if self._last_ticks is None or ticks != self._last_ticks:
            self._last_ticks = ticks
            self._last_change = now
            return None
        interval = getattr(self._app.config, "clock_interval_seconds", 60.0)
        stalled = now - (self._last_change or now)
        return stalled if stalled > interval * STALE_INTERVAL_MULTIPLE else None

    def observables(self) -> dict:
        """The counters, reported whatever the verdict — diagnosis, not a gate."""
        app = self._app
        clock = getattr(app, "clock", None)
        hb = getattr(app, "heartbeat", None)
        return {
            "source_mix": getattr(app, "source_mix_capability", None),
            "lanes": {
                wl.lane: {
                    "processed": wl.processed,
                    "parked": wl.parked,
                    "failures": wl.failures,
                    "fenced": wl.fenced,
                }
                for wl in getattr(app, "loops", []) or []
            },
            "clock": (
                {
                    "elected": clock.elected,
                    "ticks": clock.ticks,
                    "inserts": clock.inserts,
                    "consecutive_failures": clock.consecutive_failures,
                }
                if clock is not None
                else "unstarted"
            ),
            "heartbeat": (
                {
                    "beats": hb.beats,
                    "short_beats": hb.short_beats,
                    "consecutive_failures": hb.consecutive_failures,
                }
                if hb is not None
                else "unstarted"
            ),
        }

    def response(self) -> bytes:
        stalled = self._clock_stalled_for()
        payload: dict = {"observables": self.observables()}
        if self._app.is_production and not getattr(self._app, "role_ready", False):
            payload["status"] = "unhealthy"
            payload["reason"] = "database role not verified"
            status_line = "HTTP/1.1 503 Service Unavailable"
        elif stalled is None:
            payload["status"] = "healthy"
            status_line = "HTTP/1.1 200 OK"
        else:
            payload["status"] = "unhealthy"
            payload["stalled_seconds"] = round(stalled, 1)
            payload["reason"] = "clock has not advanced; the worker is alive but stuck"
            status_line = "HTTP/1.1 503 Service Unavailable"
        body = json.dumps(payload).encode()
        return (
            f"{status_line}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        ).encode() + body


async def serve_health(app) -> asyncio.AbstractServer:
    """Bind the health listener. Call BEFORE any slow startup step.

    Returns the server so the caller owns its lifetime; binding is awaited so a
    port conflict surfaces at boot rather than as a silent non-listener.
    """
    state = HealthState(app)
    port = int(os.environ.get("PORT", 8080))

    host = os.environ.get("WORKER_HEALTH_HOST") or "0.0.0.0"
    active = 0

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal active
        # Check and reserve without yielding. Excess probes never queue for a slot.
        admitted = active < MAX_HEALTH_CONNECTIONS
        if admitted:
            active += 1
        try:
            if not admitted:
                return
            async with asyncio.timeout(HEALTH_READ_TIMEOUT_SECONDS):
                if not await reader.readline():
                    return
                writer.write(state.response())
                await writer.drain()
        except TimeoutError:
            return
        except Exception as exc:  # noqa: BLE001 — a probe must never kill the worker
            logger.warning("health probe failed: %s", exc)
        finally:
            if admitted:
                active -= 1
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    server = await asyncio.start_server(handle, host, port)
    logger.info("health endpoint listening on :%s", port)
    return server

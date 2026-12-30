"""Controlled checkout and catalog sample for both production startup paths."""

import asyncio
from unittest.mock import AsyncMock, Mock


def restricted(role):
    return dict(
        user=role,
        login=role,
        bypassrls=False,
        rolsuper=False,
        rolbypassrls=False,
        enabled=True,
        owns_tables=False,
        privileged=False,
        protected=True,
    )


class Stage:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()
        self.release.set()

    async def wait(self):
        self.started.set()
        try:
            await self.release.wait()
        finally:
            self.finished.set()


class RoleProbe:
    def __init__(self, role):
        self.row = restricted(role)
        self.checkout = Stage()
        self.sample = Stage()
        self.close = AsyncMock()
        self.dispose = AsyncMock()
        self.driver_connection = self
        self.disconnected = asyncio.Event()
        self.terminate = Mock(side_effect=self.disconnected.set)

    async def get_raw_connection(self):
        return self

    async def stalled_driver(self):
        # Cancellation acknowledgment is waiting on an unresponsive peer.
        self.sample.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await self.disconnected.wait()
            raise

    async def connect(self):
        await self.checkout.wait()
        return self

    async def execute(self, statement):
        await self.sample.wait()
        if isinstance(self.row, Exception):
            raise self.row
        return self

    def mappings(self):
        return self

    def first(self):
        return self.row

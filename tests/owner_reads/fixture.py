"""A fake executor and volatile connection ledger, never installed in either app."""

from __future__ import annotations

import hashlib
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import count
from uuid import uuid4

from starlette.testclient import TestClient

from src.api.routes.owner_reads import VERSION, adapter
from src.config.release import COMMIT_VAR
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import owner_reads as reads

ORIGIN = "https://fixture.invalid"
PROFILES = {"studio": "ws_demo_a", "gallery": "ws_demo_b"}
PATHS = {"mcp": "/mcp", "cli": "/owner"}
NOW = datetime(2026, 12, 26, tzinfo=UTC)
PRIVATE = "fixture-private-field"


def enrollment_record(
    member, workspace, opens, *, environment=None, service=None, contract="sd2"
):
    revision = "a" * 40
    environment, service = environment or str(uuid4()), service or str(uuid4())
    context = f"{contract}:{environment}:{service}:{opens}"
    digest = hashlib.sha256(f"{context}:{member}:{workspace}".encode("ascii"))
    return {
        COMMIT_VAR: revision,
        "RAILWAY_ENVIRONMENT_ID": environment,
        "RAILWAY_SERVICE_ID": service,
    }, f"{context}:{digest.hexdigest()}"


class Rows(list):
    def first(self):
        return self[0] if self else None

    def mappings(self):
        return self


class Executor:
    """Only the three existing reader statements have fixtures. No SQL engine."""

    def __init__(self, store, grant):
        self.store = store
        self.grant = grant

    async def execute(self, statement, params):
        store = self.store
        ws = self.grant.workspace_id
        assert params["ws"] == ws
        sql = str(statement)
        if sql.startswith("SELECT role FROM workspace_members"):
            assert params["u"] == self.grant.user_id
            store.trace.append(("membership", ws))
            role = store.members.get((ws, params["u"]))
            return Rows([(role,)]) if role else Rows()
        if " FROM workspaces WHERE id = :ws" in sql and set(params) == {"ws"}:
            store.trace.append(("workspace", ws))
            return Rows([store.workspaces[ws]]) if ws in store.workspaces else Rows()
        if " FROM post_intents i" in sql:
            store.trace.append(("planned", ws))
            assert (
                sql.split(" FROM post_intents i")[0].strip()
                == "SELECT i.state, i.schedule_slot_at"
            )
            assert 1 <= params["lim"] <= reads.HORIZON + 1
            assert params["origin"] == "planned"
            assert params["states"] == ["scheduled", "awaiting_approval"]
            assert "ORDER BY i.schedule_slot_at ASC, i.id ASC LIMIT :lim" in sql
            return Rows(store.stories[ws][: params["lim"]])
        raise AssertionError("No other statement is part of this fixture")


@dataclass
class Connection:
    grant: reads.Grant
    audience: str
    resource: str
    expires: datetime
    epoch: int
    revoked: bool = False


class Fixture:
    def __init__(self):
        self.operations = reads.PLANNING_BY_NAME
        self.trace = []
        self.history = []
        self.verified = set()
        self.connections = {}
        self.credentials = {}
        self.client_profiles = {}
        self.pending = {}
        self.setup_ids = count()
        self.workspace_ids = {}
        self.workspaces = {}
        self.stories = {}
        self.members = {}
        self.now = NOW
        self.epochs = {"actor": 0, "peer": 0}
        self.disabled = set()
        for index, alias in enumerate(PROFILES):
            ws = f"tenant-{index}"
            self.workspace_ids[alias] = ws
            for member in self.epochs:
                self.members[ws, member] = "member"
            self.workspaces[ws] = dict(
                id=ws,
                state="active",
                is_paused=bool(index),
                dry_run_mode=True,
                name=PRIVATE,
            )
            self.stories[ws] = (
                []
                if index
                else [
                    dict(
                        schedule_slot_at=NOW + timedelta(days=1, hours=12 + i),
                        state=state,
                        caption=PRIVATE,
                        source_provider="gdrive",
                        origin_handle=None,
                        original_at=None,
                        slide_post_ref=None,
                        slide_position=None,
                        slide_count=None,
                        file_name=PRIVATE,
                        link_url=PRIVATE,
                    )
                    for i, state in enumerate(("scheduled", "awaiting_approval"))
                ]
            )
            for audience in PATHS:
                ref = f"{audience}-{index}"
                self.connections[ref] = self._connection("actor", alias, audience, ref)
                self.rotate(ref)
        self.client = TestClient(
            adapter(self, origin=ORIGIN), base_url=ORIGIN, follow_redirects=False
        )

    def _connection(self, member, alias, audience, ref):
        grant = reads.Grant(
            ref,
            1,
            member,
            self.workspace_ids[alias],
            PROFILES[alias],
            frozenset(op.scope for op in reads.CATALOG),
        )
        return Connection(
            grant,
            audience,
            ORIGIN + PATHS[audience],
            self.now + timedelta(minutes=15),
            self.epochs[member],
        )

    def begin_setup(self, member, alias, audience):
        """A one-use in-process selection. Nothing is registered on the HTTP router."""
        ticket = object()
        self.pending[ticket] = self._connection(
            member, alias, audience, f"setup-{next(self.setup_ids)}"
        )
        return ticket

    async def complete_setup(self, ticket):
        connection = self.pending.pop(ticket, None)
        if connection is None or not self._current(connection):
            return False
        grant = connection.grant
        try:
            async with self.tenant(grant) as session:
                await reads.active_workspace(session, grant, "member")
        except TenantResolutionError:
            return False
        # Stop may have occurred while the membership read was in progress.
        if not self._current(connection):
            return False
        self.connections[grant.ref] = connection
        return self.rotate(grant.ref)

    def rotate(self, ref):
        connection = self.connections[ref]
        if not self._current(connection):
            return False
        connection.grant = replace(
            connection.grant, generation=connection.grant.generation + 1
        )
        value = uuid4().hex
        self.credentials[value] = connection.grant
        # A client only knows the last issued snapshot, even after withdrawal.
        grant = connection.grant
        self.client_profiles[
            grant.user_id, connection.audience, grant.workspace_ref
        ] = value
        return True

    def headers(self, audience="mcp", alias="studio", *, member="actor"):
        value = self.client_profiles[member, audience, PROFILES[alias]]
        return {
            "Authorization": f"Bearer {value}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": VERSION,
        }

    def stop(self, member):
        # The same counter fences pending selections and in-flight reads.
        self.epochs[member] += 1

    def _current(self, c):
        member = c.grant.user_id
        return (
            c.epoch == self.epochs[member]
            and member not in self.disabled
            and not c.revoked
            and c.expires > self.now
            and bool(c.grant.scopes)
        )

    def live(self, grant):
        c = self.connections[grant.ref]
        return self._current(c) and c.grant == grant

    def operations_for(self, grant):
        return self.operations

    async def resolve(self, bearer, audience, resource):
        grant = self.credentials.get(bearer)
        if grant and self.live(grant):
            c = self.connections[grant.ref]
            if (c.audience, c.resource) == (audience, resource):
                return grant
        return None

    @asynccontextmanager
    async def tenant(self, grant):
        yield Executor(self, grant)

    async def finish(self, grant, operation, outcome):
        if outcome == "ok":
            async with self.tenant(grant) as session:
                op = self.operations.get(operation)
                await reads.active_workspace(
                    session, grant, op.floor if op else "member"
                )
        if not self.live(grant):
            return False
        self.history.append((grant.ref, grant.generation, operation, outcome))
        if outcome == "ok" and operation in self.operations:

            async def verified():
                self.verified.add((grant.ref, grant.generation))

            return reads.Handoff(None, verified)
        return True

    def post(self, ref, body, *, member="actor"):
        alias = next(name for name, selected in PROFILES.items() if ref == selected)
        return self.client.post(
            "/owner", json=body, headers=self.headers("cli", alias, member=member)
        )

    def rpc(self, method, params=None, alias="studio", *, member="actor", **kwargs):
        return self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers=kwargs.pop("headers", self.headers("mcp", alias, member=member)),
            **kwargs,
        )

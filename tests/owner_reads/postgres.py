"""Explicit PostgreSQL contract test. Uses only a new socket-only cluster.

Run this file directly with pytest --noconftest (no shared database setup).
No URLs, credentials, existing clusters or network listeners are accepted.
"""

import asyncio
import io
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import URL, create_engine, text

from src.models.target import ddl
from src.api.routes.owner_reads import VERSION, adapter
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import owner_connections as connections
from src.services.target.owner_connections import Client, PostgresAccess, handle_hash
from src.services.target import sessions, unit_of_work as uow
from tests.owner_reads import demo


def database(directory, user, driver="asyncpg"):
    return URL.create(
        "postgresql+" + driver,
        username=user,
        database="postgres",
        query={"host": str(directory), "port": "5432"},
    )


@pytest.fixture(scope="module")
def cluster():
    """Own the postmaster until exit. Never remove a cluster still in use."""
    initdb = shutil.which("initdb")
    assert initdb, "Install PostgreSQL server tools before running the local contract"
    assert not os.getenv("PGHOSTADDR") and not os.getenv("PGSERVICE"), (
        "Use the private socket only"
    )
    binary = Path(initdb).resolve().parent
    root = Path(tempfile.mkdtemp(prefix="owner-pg-", dir="/tmp"))
    env = {"PATH": os.defpath, "LC_ALL": "C", "HOME": str(root)}
    data = root / "data"
    process = None
    try:
        subprocess.run(
            [
                binary / "initdb",
                "-D",
                data,
                "-U",
                "setup",
                "--no-locale",
                "-E",
                "UTF8",
                "--auth-local=trust",
                "--auth-host=reject",
                "--no-sync",
            ],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        process = subprocess.Popen(
            [
                binary / "postgres",
                "-D",
                data,
                "-k",
                root,
                "-h",
                "",
                "-p",
                "5432",
                "-c",
                "log_min_error_statement=panic",
                "-c",
                "log_parameter_max_length_on_error=0",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(200):
            assert process.poll() is None, "private cluster exited during startup"
            if (root / ".s.PGSQL.5432").exists() and subprocess.run(
                [
                    binary / "pg_isready",
                    "-h",
                    root,
                    "-p",
                    "5432",
                    "-U",
                    "setup",
                    "-d",
                    "postgres",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
            ).returncode == 0:
                break
            time.sleep(0.05)
        else:
            pytest.fail("private cluster did not start")
        admin = create_engine(database(root, "setup", "psycopg2"), hide_parameters=True)
        try:
            with admin.connect() as conn:
                assert conn.scalar(text("SHOW listen_addresses")) == ""
                assert Path(conn.scalar(text("SHOW data_directory"))).samefile(data)
            with admin.connect() as conn:
                ddl.build(conn)
            people = seed(admin)
            seed_planned(admin, people.studio)
            with admin.connect() as conn:
                baseline = product_rows(conn)
                assert len(baseline["post_intents"]) == 2
            yield SimpleNamespace(root=root, admin=admin, people=people)
            with admin.connect() as conn:
                assert product_rows(conn) == baseline
                for table in (
                    "jobs",
                    "channel_outbox",
                    "command_dedup",
                    "service_tokens",
                ):
                    assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
                assert not conn.scalar(
                    text(
                        "SELECT count(*) FROM workspaces WHERE NOT dry_run_mode OR api_publishing_enabled"
                        " OR is_paused IS DISTINCT FROM (name='gallery')"
                    )
                )
        finally:
            admin.dispose()
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            process.wait(timeout=15)
        if (data / "postmaster.pid").exists():
            raise RuntimeError("private cluster shutdown unconfirmed")
        size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        shutil.rmtree(root)
        print(f"Private cluster removed after shutdown ({size} bytes)")


@dataclass
class People:
    actor: sessions.Session
    peer: sessions.Session
    studio: str
    gallery: str


def seed(admin):
    """The synthetic subjects are ordinary members. A third person owns both."""
    with admin.begin() as conn:
        conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        users = [
            str(conn.scalar(text("INSERT INTO users DEFAULT VALUES RETURNING id")))
            for _ in range(3)
        ]
        workspaces = []
        for alias in ("studio", "gallery"):
            ws = str(
                conn.scalar(
                    text(
                        "INSERT INTO workspaces(name,dry_run_mode,is_paused) VALUES (:alias,true,:paused) RETURNING id"
                    ),
                    {"alias": alias, "paused": alias == "gallery"},
                )
            )
            workspaces.append(ws)
            for user, role in zip(users, ("owner", "member", "member"), strict=True):
                conn.execute(
                    text(
                        "INSERT INTO workspace_members(workspace_id,user_id,role) VALUES (:ws,:u,:r)"
                    ),
                    {"ws": ws, "u": user, "r": role},
                )
        people = []
        for user in users[1:]:
            session_id = conn.scalar(
                text(
                    "INSERT INTO session_tokens(user_id,token_hash,expires_at)"
                    " VALUES (:u,:h,clock_timestamp()+interval '1 day') RETURNING id"
                ),
                {"u": user, "h": sessions.session_hash(uuid4().hex)},
            )
            people.append(sessions.Session(str(session_id), user))
        return People(*people, *workspaces)


def seed_planned(admin, workspace):
    """Only synthetic metadata. Insert later slot first to exercise reader order."""
    with admin.begin() as conn:
        conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        params = {"ws": workspace}
        params["source"] = conn.scalar(
            text(
                "INSERT INTO media_sources (workspace_id,provider,config)"
                """ VALUES (:ws,'gdrive','{"v": 1}') RETURNING id"""
            ),
            params,
        )
        params["account"] = conn.scalar(
            text(
                "INSERT INTO ig_accounts (workspace_id,provider_account_ref)"
                " VALUES (:ws,'fixture-account') RETURNING id"
            ),
            params,
        )
        for state, slot in (
            ("awaiting_approval", "2026-12-27T13:00:00Z"),
            ("scheduled", "2026-12-27T12:00:00Z"),
        ):
            item = conn.scalar(
                text(
                    "INSERT INTO media_items (workspace_id,source_id,content_hash,"
                    " file_name,media_kind,provider_file_ref)"
                    " VALUES (:ws,:source,:ref,'fixture.jpg','image',:ref) RETURNING id"
                ),
                {**params, "ref": "fixture-" + state},
            )
            conn.execute(
                text(
                    "INSERT INTO post_intents (workspace_id,ig_account_id,media_item_id,"
                    " provider_account_ref,approval_mode,origin,state,schedule_slot_at)"
                    " VALUES (:ws,:account,:item,'fixture-account','manual','planned',:state,:slot)"
                ),
                {**params, "item": item, "state": state, "slot": slot},
            )


def product_rows(conn):
    """Catch changes to the seeded rows as well as additional or missing rows."""
    return {
        table: conn.execute(text(f"SELECT * FROM {table} ORDER BY id")).all()
        for table in ("media_sources", "ig_accounts", "media_items", "post_intents")
    }


@pytest.mark.asyncio
async def test_existing_schema(cluster):
    people = cluster.people
    engine = uow.create_engine(database(cluster.root, "svc_ingress"))
    try:
        async with uow.unit_of_work(
            engine, people.studio, actor_user_id=people.actor.user_id
        ).begin() as tx:
            assert await uow.connection_role(tx) == {
                "user": "svc_ingress",
                "bypassrls": False,
            }
            assert (
                await tx.execute(text("SELECT count(*) FROM workspaces"))
            ).scalar_one() == 1
    finally:
        await engine.dispose()


MCP = Client("fixture-mcp", "mcp", "https://fixture.invalid/mcp")
CLI = Client("fixture-cli", "cli", "https://fixture.invalid/owner")
SCOPES = frozenset({"workspace:status", "stories:planned"})


@pytest.fixture
async def store(cluster):
    engine = uow.create_engine(database(cluster.root, "svc_ingress"))
    try:
        yield PostgresAccess(engine, clients=frozenset({MCP, CLI}))
    finally:
        await engine.dispose()


@pytest.fixture
def access(store, cluster):
    # Revocation and race tests own fresh subjects, apart from the known rows.
    return store, seed(cluster.admin)


async def connect(store, actor, ws, client=MCP):
    selected = await store.begin_setup(actor, ws, client, SCOPES)
    handle = uuid4().hex
    approved = await store.bind(actor, selected, digest=handle_hash(handle))
    assert approved and approved == await store.resolve(
        handle, client.audience, client.resource
    )
    return approved, handle


@pytest.mark.asyncio
async def test_durable_connection(access):
    store, people = access
    grant, handle = await connect(store, people.actor, people.studio)
    await store.engine.dispose()
    assert await store.resolve(handle, "mcp", MCP.resource) == grant
    assert await store.finish(grant, "workspace_status", "ok")
    await store.stop(people.actor)
    assert not await store.resolve(handle, "mcp", MCP.resource)


ORIGIN = "https://fixture.invalid"


async def request(
    store,
    grant,
    handle,
    operation="workspace_status",
    *,
    workspace=None,
    cli_body=None,
    **window,
):
    headers = {
        "Authorization": "Bearer " + handle,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": VERSION,
    }
    body = cli_body or {
        "name": operation,
        "arguments": {"workspace": workspace or grant.workspace_ref, **window},
    }
    if grant.client == MCP:
        listing = operation == "tools/list"
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list" if listing else "tools/call",
            "params": {} if listing else body,
        }
    transport = httpx.ASGITransport(app=adapter(store, origin=ORIGIN))
    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
        return await client.post(grant.client.resource, json=body, headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "alias,paused,stories",
    [
        (
            "studio",
            False,
            [
                {"state": "scheduled", "at": "2026-12-27T12:00:00Z"},
                {"state": "awaiting_approval", "at": "2026-12-27T13:00:00Z"},
            ],
        ),
        ("gallery", True, []),
    ],
)
async def test_clients_use_the_same_postgres_readers(
    store, cluster, monkeypatch, caplog, alias, paused, stories
):
    p = cluster.people
    ws = getattr(p, alias)
    cli, first = await connect(store, p.actor, ws, CLI)
    mcp, second = await connect(store, p.actor, ws)
    assert cli.ref != mcp.ref and cli.workspace_ref != mcp.workspace_ref
    status = await store.describe(p.actor, ws, mcp.ref)
    assert status["state"] == "unverified"
    listing = await request(store, mcp, second, "tools/list")
    assert listing.status_code == 200
    tools = listing.json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["workspace_status", "planned_stories"]
    for tool in tools:
        assert (
            tool["inputSchema"]["properties"]["workspace"]["const"] == mcp.workspace_ref
        )
    assert (await store.describe(p.actor, ws, mcp.ref))["first_read_at"] is None
    monkeypatch.setattr(demo, "PROFILES", {alias: cli.workspace_ref})
    loop = asyncio.get_running_loop()
    exposed = [listing.text]

    def post(ref, body):
        assert body["arguments"]["workspace"] == ref == cli.workspace_ref
        reply = asyncio.run_coroutine_threadsafe(
            request(store, cli, first, cli_body=body), loop
        ).result(timeout=5)
        assert reply.status_code == 200
        return reply

    async def verify(operation, data, **window):
        expected = {"v": 1, "kind": operation, "data": data, "error": None}
        argv = ["owner", operation, "--workspace", alias, "--json"]
        for key, value in window.items():
            argv.extend(["--" + key, str(value)])
        with redirect_stdout(io.StringIO()) as output:
            exit_code = await asyncio.to_thread(
                demo.cli, SimpleNamespace(post=post), argv
            )
        assert exit_code == 0
        printed = json.loads(output.getvalue())
        assert printed == expected
        response = await request(store, mcp, second, operation, **window)
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is False
        assert result["structuredContent"] == expected
        assert json.loads(result["content"][0]["text"]) == expected
        assert printed == result["structuredContent"]
        exposed.extend([output.getvalue(), response.text])

    await verify("workspace_status", {"paused": paused, "dry_run": True})
    await verify(
        "planned_stories", {"stories": stories, "next_offset": None, "truncated": False}
    )
    if alias == "studio":
        for offset, page, next_offset in (
            (0, [stories[0]], 1),
            (1, [stories[1]], None),
            (2, [], None),
        ):
            await verify(
                "planned_stories",
                {"stories": page, "next_offset": next_offset, "truncated": False},
                limit=1,
                offset=offset,
            )

    for grant in (cli, mcp):
        status = await store.describe(p.actor, ws, grant.ref)
        assert status["state"] == "verified"
        assert status["last_read_at"] >= status["first_read_at"]
        async with store.tenant(grant) as tx:
            assert await tx.scalar(text("SHOW transaction_read_only")) == "on"
            recorded = (
                await tx.execute(
                    text(
                        "SELECT operation,outcome FROM public.owner_read_calls"
                        " WHERE connection_id=:id ORDER BY occurred_at"
                    ),
                    {"id": grant.ref},
                )
            ).all()
        expected = [("tools/list", "ok")] if grant == mcp else []
        expected.append(("workspace_status", "ok"))
        expected.extend([("planned_stories", "ok")] * (4 if alias == "studio" else 1))
        assert recorded == expected
        exposed.extend([str(status), str(recorded)])
    exposed = "".join(exposed) + caplog.text
    assert all(
        item not in exposed
        for item in (
            first,
            second,
            handle_hash(first),
            handle_hash(second),
            p.actor.id,
            p.actor.user_id,
            p.studio,
            p.gallery,
            "fixture-account",
            "fixture.jpg",
        )
    )


@pytest.mark.asyncio
async def test_personal_stop_and_individual_revoke(access):
    store, p = access
    existing = []
    for member in (p.actor, p.peer):
        for ws in (p.studio, p.gallery):
            for client in (CLI, MCP):
                existing.append(await connect(store, member, ws, client))
    isolated, handle = existing[0]
    assert not await store.revoke(p.peer, p.studio, isolated.ref)
    assert not await store.revoke(p.actor, p.gallery, isolated.ref)
    assert await store.describe(p.peer, p.studio, isolated.ref) is None
    for _ in range(2):
        assert await store.revoke(p.actor, p.studio, isolated.ref)
    assert (await request(store, isolated, handle)).status_code == 401
    for grant, value in existing[1:]:
        assert (await request(store, grant, value)).status_code == 200
    pending = await store.begin_setup(p.actor, p.gallery, MCP, SCOPES)
    assert (await store.describe(p.actor, p.gallery, pending.ref))["state"] == "pending"
    await store.stop(p.actor)
    assert await store.bind(p.actor, pending, digest=handle_hash(uuid4().hex)) is None
    fresh, new = await connect(store, p.actor, p.studio, CLI)
    await store.engine.dispose()
    assert (await request(store, fresh, new)).status_code == 200
    for grant, value in existing:
        stopped = grant.user_id == p.actor.user_id
        member = p.actor if stopped else p.peer
        for method in ("tools/list", "workspace_status"):
            response = await request(store, grant, value, method)
            assert response.status_code == (401 if stopped else 200)
            if stopped:
                assert response.json()["data"] is None
        state = await store.describe(member, grant.workspace_id, grant.ref)
        assert state["state"] == ("revoked" if stopped else "verified")


@pytest.mark.asyncio
async def test_consent_rotation_and_scope(access):
    store, p = access
    with pytest.raises(ValueError):
        await store.begin_setup(p.actor, p.studio, MCP, SCOPES | {"write"})
    with pytest.raises(ValueError):
        await store.begin_setup(
            p.actor, p.studio, replace(MCP, resource=CLI.resource), SCOPES
        )
    selection = await store.begin_setup(p.actor, p.studio, MCP, SCOPES)
    handle = uuid4().hex
    for actor, selected in (
        (p.peer, selection),
        (p.actor, replace(selection, workspace_id=p.gallery)),
        (p.actor, replace(selection, client=CLI)),
        (p.actor, replace(selection, scopes=frozenset())),
    ):
        assert await store.bind(actor, selected, digest=handle_hash(handle)) is None
    grant = await store.bind(p.actor, selection, digest=handle_hash(handle))
    assert grant and not await store.bind(
        p.actor, selection, digest=handle_hash(uuid4().hex)
    )
    assert not await store.resolve(handle, CLI.audience, MCP.resource)
    assert not await store.resolve(handle, MCP.audience, CLI.resource)
    assert not await store.resolve(handle_hash(handle), MCP.audience, MCP.resource)
    wrong = await request(store, grant, handle, workspace="ws_unknown")
    assert wrong.json()["result"]["structuredContent"]["error"]["reason"] == "not_found"
    replacement = uuid4().hex
    narrowed = await store.bind(
        p.actor,
        grant,
        digest=handle_hash(replacement),
        scopes=frozenset({"workspace:status"}),
    )
    assert narrowed and not await store.finish(grant, "workspace_status", "ok")
    assert not await store.bind(p.actor, narrowed, digest=handle_hash(handle))
    assert not await store.resolve(handle, MCP.audience, MCP.resource)
    assert not await store.bind(
        p.actor, narrowed, digest=handle_hash(uuid4().hex), scopes=SCOPES
    )
    listed = (await request(store, narrowed, replacement, "tools/list")).json()[
        "result"
    ]["tools"]
    assert [t["name"] for t in listed] == ["workspace_status"]
    denied = await request(store, narrowed, replacement, "planned_stories")
    assert (
        denied.json()["result"]["structuredContent"]["error"]["reason"]
        == "not_authorized"
    )
    assert (await store.describe(p.actor, p.studio, narrowed.ref))[
        "state"
    ] == "unverified"


async def wait_for_blocked_ingress(admin):
    # An observed blocking edge proves the two transactions really overlapped.
    async with asyncio.timeout(1.5):
        while True:
            with admin.connect() as conn:
                if conn.scalar(
                    text(
                        "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE usename='svc_ingress'"
                        " AND cardinality(pg_blocking_pids(pid))>0)"
                    )
                ):
                    return
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("client", [MCP, CLI], ids=["mcp", "cli"])
@pytest.mark.parametrize("first", ["stop", "delivery"])
async def test_stop_serializes_with_delivery(
    access, cluster, monkeypatch, client, first
):
    store, p = access
    grant, handle = await connect(store, p.actor, p.studio, client)
    admin = cluster.admin
    prepared = asyncio.Event()
    allow_finish = asyncio.Event()
    locked = asyncio.Event()
    commit = asyncio.Event()
    finish = store.finish
    check = connections._check_time

    async def after_read(*args):
        prepared.set()
        await allow_finish.wait()
        return await finish(*args)

    async def hold_first(tx, actor):
        await check(tx, actor)
        if asyncio.current_task() is winner and not locked.is_set():
            locked.set()
            await commit.wait()

    monkeypatch.setattr(store, "finish", after_read)
    winner = None
    monkeypatch.setattr(connections, "_check_time", hold_first)
    async with asyncio.timeout(6):
        async with asyncio.TaskGroup() as group:
            read = group.create_task(request(store, grant, handle))
            await prepared.wait()
            if first == "stop":
                winner = group.create_task(store.stop(p.actor))
                await locked.wait()
                allow_finish.set()
            else:
                winner = read
                allow_finish.set()
                await locked.wait()
                group.create_task(store.stop(p.actor))
            await wait_for_blocked_ingress(admin)
            commit.set()
    response = read.result()
    if first == "stop":
        assert response.status_code == 401 and "paused" not in response.text
    else:
        assert response.status_code == 200 and "paused" in response.text
    status = await store.describe(p.actor, p.studio, grant.ref)
    assert status["state"] == "revoked"
    assert (status["last_read_at"] is not None) == (first == "delivery")
    async with store.tenant(grant) as tx:
        assert await tx.scalar(
            text("SELECT count(*) FROM public.owner_read_calls")
        ) == int(first == "delivery")
    assert (await request(store, grant, handle)).status_code == 401


async def assert_no_delivery(store, grant):
    async with store.tenant(grant) as tx:
        assert not await tx.scalar(text("SELECT count(*) FROM public.owner_read_calls"))
        assert not await tx.scalar(
            text(
                "SELECT count(*) FROM public.owner_read_connections"
                " WHERE first_read_at IS NOT NULL OR last_read_at IS NOT NULL"
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("client", [MCP, CLI], ids=["mcp", "cli"])
async def test_commit_failure_withholds_result_and_verification(
    access, cluster, client
):
    store, p = access
    admin = cluster.admin
    grant, handle = await connect(store, p.actor, p.studio, client)
    with admin.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.reject_owner_read_call() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'fixture audit unavailable'; END $$;
            CREATE CONSTRAINT TRIGGER reject_call AFTER INSERT ON public.owner_read_calls
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.reject_owner_read_call()
        """)
        )
    try:
        failed = await request(store, grant, handle, "planned_stories")
        assert failed.status_code == 503 and "stories" not in failed.text
        assert failed.json()["error"]["reason"] == "api_unreachable"
        assert "fixture audit" not in failed.text and failed.json()["data"] is None
        assert (await store.describe(p.actor, p.studio, grant.ref))[
            "state"
        ] == "unverified"
        await assert_no_delivery(store, grant)
    finally:
        with admin.begin() as conn:
            conn.execute(text("DROP TRIGGER reject_call ON public.owner_read_calls"))
            conn.execute(text("DROP FUNCTION public.reject_owner_read_call()"))


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disabled", "suspended", "offboarding", "rejoined"])
async def test_loss_of_authority_never_resurrects(access, cluster, change):
    store, p = access
    admin = cluster.admin
    grant, handle = await connect(store, p.actor, p.studio)
    pending = await store.begin_setup(p.actor, p.studio, CLI, SCOPES)
    peer, other = await connect(store, p.peer, p.gallery)
    args = {"u": p.actor.user_id, "ws": p.studio}
    with admin.begin() as conn:
        conn.execute(text("SET LOCAL app.actor_kind='migration'"))
        if change == "disabled":
            conn.execute(text("UPDATE users SET state='disabled' WHERE id=:u"), args)
            conn.execute(text("UPDATE users SET state='active' WHERE id=:u"), args)
        elif change in {"suspended", "offboarding"}:
            conn.execute(
                text("UPDATE workspaces SET state=:state WHERE id=:ws"),
                dict(args, state=change),
            )
            conn.execute(
                text("UPDATE workspaces SET state='active' WHERE id=:ws"), args
            )
        elif change == "rejoined":
            conn.execute(
                text(
                    "DELETE FROM workspace_members WHERE user_id=:u AND workspace_id=:ws"
                ),
                args,
            )
            conn.execute(
                text(
                    "INSERT INTO workspace_members(user_id,workspace_id,role) VALUES (:u,:ws,'member')"
                ),
                args,
            )
    assert (await request(store, grant, handle)).status_code == 401
    assert not await store.bind(p.actor, pending, digest=handle_hash(uuid4().hex))
    assert (await request(store, peer, other)).status_code == 200


@pytest.mark.asyncio
async def test_database_isolation_and_role_guard(access, cluster, monkeypatch):
    store, p = access
    root = cluster.root
    grant, handle = await connect(store, p.actor, p.studio)
    await request(store, grant, handle)
    for member, ws in ((p.actor, p.gallery), (p.peer, p.studio)):
        async with uow.unit_of_work(
            store.engine, ws, actor_user_id=member.user_id
        ).begin() as tx:
            assert (
                await tx.scalar(
                    text("SELECT count(*) FROM public.owner_read_connections")
                )
                == 0
            )
            assert (
                await tx.scalar(text("SELECT count(*) FROM public.owner_read_calls"))
                == 0
            )
    async with store.engine.begin() as tx:
        assert (
            await tx.scalar(text("SELECT count(*) FROM public.owner_read_people")) == 0
        )
        assert (
            await tx.scalar(text("SELECT count(*) FROM public.owner_read_connections"))
            == 0
        )
    privileged = uow.create_engine(database(root, "setup"))
    try:
        unsafe = PostgresAccess(privileged, clients=store.clients)
        with pytest.raises(PermissionError):
            await unsafe.resolve(handle, MCP.audience, MCP.resource)
    finally:
        await privileged.dispose()
    monkeypatch.setattr(uow, "CONNECTION_ROLE_SQL", "SELECT 1 WHERE false")
    assert (await request(store, grant, handle)).status_code == 503


@pytest.mark.asyncio
async def test_deadlines_and_membership_denial(access, cluster):
    store, p = access
    admin = cluster.admin
    grant, handle = await connect(store, p.actor, p.studio)
    pending = await store.begin_setup(p.actor, p.gallery, CLI, SCOPES)
    with admin.begin() as conn:
        conn.execute(
            text(
                "UPDATE public.owner_read_connections SET access_until=clock_timestamp() WHERE id=:id"
            ),
            {"id": grant.ref},
        )
        conn.execute(
            text(
                "UPDATE public.owner_read_connections SET pending_until=clock_timestamp() WHERE id=:id"
            ),
            {"id": pending.ref},
        )
    assert (await store.describe(p.actor, p.studio, grant.ref))["state"] == "expired"
    assert not await store.finish(grant, "workspace_status", "ok")
    assert (await request(store, grant, handle)).status_code == 401
    assert not await store.bind(p.actor, pending, digest=handle_hash(uuid4().hex))
    fresh, value = await connect(store, p.actor, p.gallery)
    with admin.begin() as conn:
        conn.execute(
            text(
                "UPDATE session_tokens SET expires_at=clock_timestamp() WHERE id=:sid"
            ),
            {"sid": p.actor.id},
        )
    assert (await request(store, fresh, value)).status_code == 401
    with pytest.raises(TenantResolutionError, match="expired_session"):
        await store.stop(p.actor)
    another = seed(admin)
    with pytest.raises(TenantResolutionError):
        await store.begin_setup(p.peer, another.studio, MCP, SCOPES)
    with pytest.raises(TenantResolutionError):
        await store.stop(sessions.Session(p.peer.id, p.actor.user_id))


async def fresh_session(store, actor):
    digest = sessions.session_hash(uuid4().hex)
    async with store.engine.begin() as tx:
        await tx.execute(
            text(
                "INSERT INTO session_tokens(user_id,token_hash,expires_at)"
                " VALUES (:u,:h,clock_timestamp()+interval '1 day')"
            ),
            {"u": actor.user_id, "h": digest},
        )
        return await sessions.resolve(tx, token_hash=digest), digest


@pytest.mark.asyncio
async def test_one_signout_keeps_other_sessions(access):
    store, p = access
    other, digest = await fresh_session(store, p.actor)
    signed_out, value = await connect(store, other, p.studio)
    kept, sibling = await connect(store, p.actor, p.gallery)
    async with store.engine.begin() as tx:
        assert await sessions.revoke(tx, token_hash=digest)
    assert (await request(store, signed_out, value)).status_code == 401
    assert (await request(store, kept, sibling)).status_code == 200


@pytest.mark.asyncio
async def test_existing_signout_retires_all_sessions_atomically(access):
    store, p = access
    other, digest = await fresh_session(store, p.actor)
    assert other.id != p.actor.id and other.user_id == p.actor.user_id
    clients = [
        await connect(store, p.actor, p.studio, MCP),
        await connect(store, other, p.gallery, CLI),
    ]
    pending = await store.begin_setup(other, p.studio, CLI, SCOPES)
    peer, value = await connect(store, p.peer, p.gallery)
    async with store.engine.connect() as tx:
        assert await connections.sign_out_everywhere(tx, token_hash=digest) == 2
        await tx.rollback()
    after_rollback = await store.begin_setup(other, p.studio, CLI, SCOPES)
    assert after_rollback.epoch == pending.epoch
    for grant, handle in clients:
        assert (await request(store, grant, handle)).status_code == 200
    async with store.engine.begin() as tx:
        assert await connections.sign_out_everywhere(tx, token_hash=digest) == 2
    for grant, handle in clients:
        assert (await request(store, grant, handle)).status_code == 401
    with pytest.raises(TenantResolutionError):
        await store.bind(other, pending, digest=handle_hash(uuid4().hex))
    assert (await request(store, peer, value)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraw", ["revoke", "rotate", "membership", "expiry"])
@pytest.mark.parametrize("client", [MCP, CLI], ids=["mcp", "cli"])
async def test_changed_while_reading(access, cluster, monkeypatch, withdraw, client):
    store, p = access
    admin = cluster.admin
    grant, handle = await connect(store, p.actor, p.studio, client)
    finish = store.finish

    async def fence(*args):
        assert args == (grant, "workspace_status", "ok")
        # The workspace row was already read. Use a separate transaction.
        if withdraw == "revoke":
            assert await store.revoke(p.actor, p.studio, grant.ref)
        elif withdraw == "rotate":
            assert await store.bind(p.actor, grant, digest=handle_hash(uuid4().hex))
        elif withdraw == "membership":
            with admin.begin() as conn:
                conn.execute(text("SET LOCAL app.actor_kind='migration'"))
                conn.execute(
                    text(
                        "DELETE FROM workspace_members WHERE workspace_id=:ws AND user_id=:u"
                    ),
                    {"u": p.actor.user_id, "ws": p.studio},
                )
        else:
            with admin.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE public.owner_read_connections SET access_until=clock_timestamp() WHERE id=:id"
                    ),
                    {"id": grant.ref},
                )
                async with asyncio.TaskGroup() as group:
                    handoff = group.create_task(finish(*args))
                    await wait_for_blocked_ingress(admin)
                    conn.commit()
                return handoff.result()
        return await finish(*args)

    monkeypatch.setattr(store, "finish", fence)
    denied = await request(store, grant, handle)
    assert denied.status_code == (404 if withdraw == "membership" else 401)
    assert denied.json()["data"] is None and "paused" not in denied.text
    assert denied.json()["error"]["reason"] == (
        "not_found" if withdraw == "membership" else "not_authorized"
    )
    await assert_no_delivery(store, grant)


@pytest.mark.asyncio
async def test_signout_fences_setup_from_a_session_outside_its_snapshot(
    access, monkeypatch
):
    store, p = access

    before, digest = await fresh_session(store, p.actor)
    initial = await store.begin_setup(before, p.studio, MCP, SCOPES)
    peer = await store.begin_setup(p.peer, p.studio, MCP, SCOPES)
    original = sessions.revoke_all_for_user
    started = []

    async def signout_then_select(tx, *, token_hash):
        count = await original(tx, token_hash=token_hash)
        # A separate connection signs in after the UPDATE selected its rows.
        if count:
            fresh, _ = await fresh_session(store, p.actor)
            pending = await store.begin_setup(fresh, p.gallery, CLI, SCOPES)
            started.append((fresh, pending))
        return count

    monkeypatch.setattr(sessions, "revoke_all_for_user", signout_then_select)
    async with store.engine.begin() as tx:
        assert await connections.sign_out_everywhere(tx, token_hash=digest) == 2
    fresh, pending = started.pop()
    assert pending.epoch == initial.epoch
    stale = await store.bind(fresh, pending, digest=handle_hash(uuid4().hex))
    if stale is not None:
        pytest.fail("Pre-commit selection survived sign-out everywhere")
    async with store.engine.begin() as tx:
        assert await connections.sign_out_everywhere(tx, token_hash=digest) == 0
    renewed = await store.begin_setup(fresh, p.gallery, CLI, SCOPES)
    assert renewed.epoch == initial.epoch + 1
    assert await store.bind(p.peer, peer, digest=handle_hash(uuid4().hex))

"""Explicit PostgreSQL contract test. Uses only a new socket-only cluster.

Run this file directly with pytest --noconftest (no shared database setup).
No URLs, credentials, existing clusters or network listeners are accepted.
"""

import asyncio
import base64
import hashlib
from urllib.parse import parse_qsl, urlsplit
import io
import itertools
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import AsyncExitStack, asynccontextmanager, redirect_stdout
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import URL, create_engine, text

from src.models.target import ddl
from src.api import owner_release
from src.api.app import create_app
from src.services.target.owner_oauth import (
    Issuer,
    IssuerProfile,
    Registration,
    OAuthError,
)
from src.api.routes.owner_reads import VERSION, adapter
from src.exceptions.tenancy import RecentSigninRequired, TenantResolutionError
from src.services.target import owner_connections as connections
from src.services.target.owner_connections import Client, PostgresAccess, handle_hash
from src.services.target import (
    owner_access,
    service_tokens,
    sessions,
    unit_of_work as uow,
    vocabulary,
)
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
            ready = seed_readiness(admin)
            busy = seed(admin)
            seed_planned(admin, busy.studio, scheduled=199)
            outcomes = seed(admin, owner=True)
            seed_planned(admin, outcomes.studio)
            seed_history(admin, outcomes.studio)
            with admin.connect() as conn:
                baseline = product_rows(conn)
                assert len(baseline["post_intents"]) == 2 + 200 + 2 + 4
            yield SimpleNamespace(
                root=root,
                admin=admin,
                people=people,
                busy=busy,
                ready=ready,
                outcomes=outcomes,
            )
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


def seed(admin, *, owner=False):
    """By default a third person owns both workspaces."""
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
            roles = (
                ("member", "owner", "member")
                if owner
                else ("owner", "member", "member")
            )
            for user, role in zip(users, roles, strict=True):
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


def seed_planned(admin, workspace, *, scheduled=1):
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
        noon = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
        for index in range(scheduled + 1):
            state = "scheduled" if index else "awaiting_approval"
            slot = (
                noon - timedelta(minutes=index - 1)
                if index
                else noon + timedelta(hours=1)
            )
            item = conn.scalar(
                text(
                    "INSERT INTO media_items (workspace_id,source_id,content_hash,"
                    " file_name,media_kind,provider_file_ref)"
                    " VALUES (:ws,:source,:ref,'fixture.jpg','image',:ref) RETURNING id"
                ),
                {**params, "ref": f"fixture-{index}"},
            )
            conn.execute(
                text(
                    "INSERT INTO post_intents (workspace_id,ig_account_id,media_item_id,"
                    " provider_account_ref,approval_mode,origin,state,schedule_slot_at)"
                    " VALUES (:ws,:account,:item,'fixture-account','manual','planned',:state,:slot)"
                ),
                {**params, "item": item, "state": state, "slot": slot},
            )


def seed_history(admin, workspace):
    """Historical rows and audit movements only. Never run a command or worker."""
    with admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        for index, (via, actor, previous) in enumerate(
            [
                ("api", "system", "publishing_ambiguous"),
                ("api", "user", "review_required"),
                ("api", None, None),
                ("dry_run", None, None),
            ]
        ):
            intent = db.scalar(
                text(
                    "INSERT INTO post_intents (workspace_id,ig_account_id,media_item_id,"
                    "provider_account_ref,approval_mode,origin,state,schedule_slot_at,"
                    "entered_state_at,cap_consumed_on,published_via,publish_step,ig_container_id) "
                    "SELECT workspace_id,ig_account_id,media_item_id,provider_account_ref,"
                    "'manual','cadence','posted',:at,:at,current_date,:via,'effect_confirmed',"
                    "'erased' FROM post_intents WHERE workspace_id=:ws AND origin='planned' LIMIT 1 RETURNING id"
                ),
                dict(
                    ws=workspace,
                    via=via,
                    at=datetime(2026, 1, 1, index, tzinfo=timezone.utc),
                ),
            )
            if actor:
                # A prior unsuccessful attempt and a later note must be ignored.
                for kind, source, target in [
                    ("system", "publishing", "publishing_ambiguous"),
                    (actor, previous, "posted"),
                    ("system", "posted", "posted"),
                ]:
                    db.execute(
                        text(
                            "INSERT INTO audit_events (workspace_id,entity_kind,entity_id,actor_kind,from_state,to_state)"
                            " VALUES (:ws,'post_intent',:id,:kind,:source,:target)"
                        ),
                        dict(
                            ws=workspace,
                            id=intent,
                            kind=kind,
                            source=source,
                            target=target,
                        ),
                    )


def seed_readiness(admin):
    """One converted mix and one empty workspace. Only fictional metadata."""
    person = seed(admin, owner=True)
    with admin.begin() as conn:
        conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        params = {"ws": person.studio}
        params["source"] = conn.scalar(
            text(
                "INSERT INTO media_sources(workspace_id,provider,config,last_sync_success_at,sync_checkpoint)"
                """ VALUES (:ws,'gdrive','{"v": 1}',now(),'{"whole": true}') RETURNING id"""
            ),
            params,
        )
        conn.execute(
            text(
                "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
                " VALUES (:ws,:source,'fixture-folder',1)"
            ),
            params,
        )
        conn.execute(
            text(
                "UPDATE workspaces SET source_mix_revision=1,source_mix_mode='equal',"
                " source_mix_policy_version=1,source_mix_conversion_version=1,"
                " source_mix_converted_at=now(),source_membership_policy='reset_equal' WHERE id=:ws"
            ),
            params,
        )
        params["account"] = conn.scalar(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref) VALUES (:ws,'fixture-first') RETURNING id"
            ),
            params,
        )
        conn.execute(
            text(
                "INSERT INTO oauth_credentials(workspace_id,ig_account_id,provider,encrypted_payload)"
                " VALUES (:ws,:account,'ig_login','fictional-unusable')"
            ),
            params,
        )
        # The hourly access clock is independent of the Drive grant's state.
        conn.execute(
            text(
                "INSERT INTO oauth_credentials(workspace_id,provider,encrypted_payload,expires_at)"
                " VALUES (:ws,'gdrive','fictional-unusable',now()-interval '1 hour')"
            ),
            params,
        )
        params["history"] = conn.scalar(
            text(
                "INSERT INTO media_sources(workspace_id,provider,config,origin_ig_account_id)"
                """ VALUES (:ws,'instagram_past_posts','{"v": 1}',:account) RETURNING id"""
            ),
            params,
        )
        conn.execute(
            text(
                "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
                " VALUES (:ws,:history,'fixture-history',0)"
            ),
            params,
        )
        conn.execute(
            text(
                "INSERT INTO ig_accounts(workspace_id,provider_account_ref) VALUES (:ws,'fixture-second')"
            ),
            params,
        )
        conn.execute(
            text(
                "INSERT INTO media_items(workspace_id,source_id,content_hash,file_name,media_kind,provider_file_ref)"
                " VALUES (:ws,:source,'fixture-hash','fixture.jpg','image','fixture-ref')"
            ),
            params,
        )
    return person


def product_rows(conn):
    """Catch changes to the seeded rows as well as additional or missing rows."""
    return {
        table: conn.execute(text(f"SELECT * FROM {table} ORDER BY id")).all()
        for table in ("media_sources", "ig_accounts", "media_items", "post_intents")
    }


@pytest.mark.asyncio
async def test_retirement_tolerates_only_a_deliberately_absent_table(
    cluster, monkeypatch
):
    engine = uow.create_engine(database(cluster.root, "svc_ingress"))
    name = "fixture_retiring_role_check"
    monkeypatch.setattr(uow, "_RLS_RELATIONS", [*uow._RLS_RELATIONS, name])
    try:
        async with engine.begin() as tx:
            monkeypatch.setattr(uow, "_ROLE_EVIDENCE_SQL", uow._role_evidence_sql())
            with pytest.raises(uow.RuntimeRoleRefused, match=name):
                await uow.require_runtime_role(tx, expected="svc_ingress")
            monkeypatch.setattr(uow, "_RETIRING_RLS_RELATIONS", (name,))
            monkeypatch.setattr(uow, "_ROLE_EVIDENCE_SQL", uow._role_evidence_sql())
            await uow.require_runtime_role(tx, expected="svc_ingress")
        with cluster.admin.begin() as db:
            db.execute(text("CREATE TABLE fixture_retiring_role_check (id integer)"))
        async with engine.begin() as tx:
            with pytest.raises(uow.RuntimeRoleRefused, match=name):
                await uow.require_runtime_role(tx, expected="svc_ingress")
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("DROP TABLE IF EXISTS fixture_retiring_role_check"))
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("login", ["svc_ingress", "svc_worker"])
async def test_startup_requires_a_policy_for_each_granted_command(cluster, login):
    # The INSERT policy still exists. It cannot authorize SELECT. Run the
    # change inside the private fixture only and always restore the schema.
    engine = uow.create_engine(database(cluster.root, login))
    try:
        with cluster.admin.begin() as db:
            db.execute(
                text("ALTER POLICY p_audit_sel ON audit_events TO svc_maintenance")
            )
        async with engine.begin() as tx:
            with pytest.raises(uow.RuntimeRoleRefused, match="audit_events"):
                await uow.require_runtime_role(tx, expected=login)
    finally:
        with cluster.admin.begin() as db:
            db.execute(
                text(
                    "ALTER POLICY p_audit_sel ON audit_events TO svc_ingress, svc_worker"
                )
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_startup_checks_column_only_update_policy(cluster):
    # Keep SELECT and INSERT on the private epoch table, but no UPDATE policy.
    # The runtime has UPDATE(epoch), not a table-wide UPDATE grant.
    engine = uow.create_engine(database(cluster.root, "svc_ingress"))
    with cluster.admin.begin() as tx:
        tx.execute(
            text(
                "ALTER POLICY p_owner_read_self ON owner_read_people TO svc_maintenance"
            )
        )
        condition = (
            "user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid"
        )
        tx.execute(
            text(
                "CREATE POLICY fixture_select ON owner_read_people FOR SELECT TO svc_ingress USING ("
                + condition
                + ")"
            )
        )
        tx.execute(
            text(
                "CREATE POLICY fixture_insert ON owner_read_people FOR INSERT TO svc_ingress WITH CHECK ("
                + condition
                + ")"
            )
        )
    try:
        async with engine.begin() as tx:
            assert await tx.scalar(
                text(
                    "SELECT has_column_privilege('owner_read_people','epoch','UPDATE') "
                    "AND NOT has_table_privilege('owner_read_people','UPDATE')"
                )
            )
            with pytest.raises(uow.RuntimeRoleRefused):
                await uow.require_runtime_role(tx, expected="svc_ingress")
    finally:
        with cluster.admin.begin() as tx:
            tx.execute(text("DROP POLICY fixture_select ON owner_read_people"))
            tx.execute(text("DROP POLICY fixture_insert ON owner_read_people"))
            tx.execute(
                text(
                    "ALTER POLICY p_owner_read_self ON owner_read_people TO svc_ingress"
                )
            )
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("login", ["svc_ingress", "svc_worker", "setup"])
async def test_production_role_qualification(cluster, login):
    engine = uow.create_engine(database(cluster.root, login))
    try:
        if login == "setup":
            with pytest.raises(uow.RuntimeRoleRefused):
                await uow.qualify_runtime(engine, expected="svc_ingress")
        else:
            async with AsyncExitStack() as resources:
                conn, role = await uow.qualify_runtime(
                    engine,
                    expected=login,
                    retain=resources if login == "svc_worker" else None,
                )
                assert conn.closed == (login == "svc_ingress")
                assert role == {"user": login, "bypassrls": False}
            assert conn.closed
        async with engine.begin() as tx:
            diagnostic = await uow.connection_role(tx)
            assert diagnostic == {"user": login, "bypassrls": login == "setup"}
            if login == "setup":
                with pytest.raises(uow.RuntimeRoleRefused):
                    await uow.require_runtime_role(tx, expected="svc_ingress")
                await tx.execute(text("SET LOCAL ROLE svc_ingress"))
                # The effective role looks safe but the original login isn't.
                assert await uow.connection_role(tx) == {
                    "user": "svc_ingress",
                    "bypassrls": False,
                }
                with pytest.raises(uow.RuntimeRoleRefused):
                    await uow.require_runtime_role(tx, expected="svc_ingress")
                return
            assert await uow.require_runtime_role(tx, expected=login) == diagnostic
            with pytest.raises(uow.RuntimeRoleRefused):
                await uow.require_runtime_role(
                    tx,
                    expected="svc_worker" if login == "svc_ingress" else "svc_ingress",
                )
            await tx.execute(text("SET LOCAL row_security = off"))
            with pytest.raises(uow.RuntimeRoleRefused):
                await uow.require_runtime_role(tx, expected=login)
    finally:
        await engine.dispose()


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
def access(store, cluster, request):
    if getattr(request, "param", None) == "owner":
        return store, seed(cluster.admin, owner=True)
    if getattr(request, "param", None) == "outcomes":
        return store, cluster.outcomes
    if getattr(request, "param", None) == "ready":
        return store, cluster.ready
    if getattr(request, "param", None) == "busy":
        return store, cluster.busy
    if getattr(request, "param", None) == "known_rows":
        # The other member can see the same plans without sharing the adapter
        # test's prior connections or retiring those grants during stop.
        people = cluster.people
        return store, replace(people, actor=people.peer, peer=people.actor)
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


_workspace_examples = pytest.mark.parametrize(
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


def planning_examples(alias):
    populated = alias == "studio"
    return (
        (
            "planning_calendar",
            {
                "days": [
                    {
                        "date": "2026-12-27",
                        "scheduled": 1,
                        "awaiting_approval": 1,
                        "complete": True,
                    }
                ]
                if populated
                else [],
                "next_offset": None,
                "truncated": False,
            },
            {},
        ),
        (
            "planned_reviews",
            {
                "slots": ["2026-12-27T13:00:00Z"] if populated else [],
                "total": 1 if populated else 0,
                "next_offset": None,
                "truncated": False,
                "explanation": "Check the Queue for planned Stories awaiting approval."
                if populated
                else "No planned Stories are awaiting approval.",
            },
            {},
        ),
    )


@pytest.mark.asyncio
@_workspace_examples
async def test_clients_use_the_same_postgres_readers(
    store, cluster, monkeypatch, caplog, alias, paused, stories
):
    p = cluster.people
    ws = getattr(p, alias)
    cli, first = await authorized_read(store, p.actor, ws, CLI)
    mcp, second = await authorized_read(store, p.actor, ws, MCP)
    assert cli.ref != mcp.ref and cli.workspace_ref != mcp.workspace_ref
    status = await store.describe(p.actor, ws, mcp.ref)
    assert status["state"] == "unverified"
    listing = await request(store, mcp, second, "tools/list")
    assert listing.status_code == 200
    tools = listing.json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == [
        "workspace_status",
        "planned_stories",
        "planning_calendar",
        "planned_reviews",
    ]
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
        exposed.extend([output.getvalue(), response.text])

    await verify("workspace_status", {"paused": paused, "dry_run": True})
    await verify(
        "planned_stories", {"stories": stories, "next_offset": None, "truncated": False}
    )
    for name, expected_page, _ in planning_examples(alias):
        await verify(name, expected_page)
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
                        "SELECT operation,outcome,version FROM public.owner_read_calls"
                        " WHERE connection_id=:id ORDER BY occurred_at"
                    ),
                    {"id": grant.ref},
                )
            ).all()
        expected = [("tools/list", "ok", 1)] if grant == mcp else []
        expected.extend(
            [
                ("workspace_status", "ok", 1),
                ("planned_stories", "ok", 1),
                ("planning_calendar", "ok", 2),
                ("planned_reviews", "ok", 2),
            ]
        )
        if alias == "studio":
            expected.extend([("planned_stories", "ok", 1)] * 3)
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
    for name in ("planned_stories", "planning_calendar", "planned_reviews"):
        denied = await request(store, narrowed, replacement, name)
        assert denied.status_code == 403
        assert (
            denied.json()["result"]["structuredContent"]["error"]["reason"]
            == "not_authorized"
        )
        assert not await store.finish(narrowed, name, "ok")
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
        session_end = await check(tx, actor)
        if asyncio.current_task() is winner and not locked.is_set():
            locked.set()
            await commit.wait()
        return session_end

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


@pytest.mark.asyncio
@pytest.mark.parametrize("client", [MCP, CLI], ids=["mcp", "cli"])
async def test_lost_body_does_not_verify_read(access, monkeypatch, client):
    store, p = access
    grant, handle = await connect(store, p.actor, p.studio, client)
    from starlette.responses import JSONResponse

    async def interrupted(self, scope, receive, send):
        assert self.status_code == 200
        raise ConnectionError("Response not handed off")

    with monkeypatch.context() as m:
        m.setattr(JSONResponse, "__call__", interrupted)
        with pytest.raises(ConnectionError, match="not handed off"):
            await request(store, grant, handle)
    async with store.tenant(grant) as tx:
        assert (
            await tx.scalar(text("SELECT count(*) FROM public.owner_read_calls")) == 1
        )
    status = await store.describe(p.actor, p.studio, grant.ref)
    assert status["first_read_at"] is None and status["last_read_at"] is None
    assert status["state"] == "unverified"
    assert (await request(store, grant, handle)).status_code == 200
    assert (await store.describe(p.actor, p.studio, grant.ref))["state"] == "verified"


@pytest.mark.asyncio
async def test_handoff_receipts_do_not_reorder_or_replay(access, monkeypatch, caplog):
    store, p = access
    grant, handle = await connect(store, p.actor, p.studio)
    first = await store.finish(grant, "workspace_status", "ok")
    second = await store.finish(grant, "workspace_status", "ok")
    assert first.verify and second.verify
    assert (await store.describe(p.actor, p.studio, grant.ref))["state"] == "unverified"
    await second.verify()
    await first.verify()
    status = await store.describe(p.actor, p.studio, grant.ref)
    assert status["first_read_at"] < status["last_read_at"]
    finish = store.finish

    async def unavailable():
        raise RuntimeError("private verification detail")

    async def missing_receipt(*args):
        receipt = await finish(*args)
        assert receipt.verify
        return replace(receipt, verify=unavailable)

    monkeypatch.setattr(store, "finish", missing_receipt)
    response = await request(store, grant, handle)
    assert response.status_code == 200
    assert "private verification detail" not in response.text + caplog.text
    assert (await store.describe(p.actor, p.studio, grant.ref))[
        "last_read_at"
    ] == status["last_read_at"]
    async with store.tenant(grant) as tx:
        assert (
            await tx.scalar(text("SELECT count(*) FROM public.owner_read_calls")) == 3
        )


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
    assert (await store.describe(p.actor, p.studio, grant.ref))["state"] == "unverified"
    assert (await store.describe(p.actor, p.gallery, pending.ref))["state"] == "expired"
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
        assert (await connections.sign_out_counts(tx, token_hash=digest)).revoked == 2
        await tx.rollback()
    after_rollback = await store.begin_setup(other, p.studio, CLI, SCOPES)
    assert after_rollback.epoch == pending.epoch
    for grant, handle in clients:
        assert (await request(store, grant, handle)).status_code == 200
    async with store.engine.begin() as tx:
        assert (await connections.sign_out_counts(tx, token_hash=digest)).revoked == 2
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
    original = sessions.retire_sessions
    started = []

    async def signout_then_select(tx, *, token_hash):
        count, user = await original(tx, token_hash=token_hash)
        # A separate connection signs in after the UPDATE selected its rows.
        if count:
            fresh, _ = await fresh_session(store, p.actor)
            pending = await store.begin_setup(fresh, p.gallery, CLI, SCOPES)
            started.append((fresh, pending))
        return count, user

    monkeypatch.setattr(sessions, "retire_sessions", signout_then_select)
    async with store.engine.begin() as tx:
        assert (await connections.sign_out_counts(tx, token_hash=digest)).revoked == 2
    fresh, pending = started.pop()
    assert pending.epoch == initial.epoch
    stale = await store.bind(fresh, pending, digest=handle_hash(uuid4().hex))
    if stale is not None:
        pytest.fail("Pre-commit selection survived sign-out everywhere")
    async with store.engine.begin() as tx:
        assert (await connections.sign_out_counts(tx, token_hash=digest)).revoked == 0
    renewed = await store.begin_setup(fresh, p.gallery, CLI, SCOPES)
    assert renewed.epoch == initial.epoch + 1
    assert await store.bind(p.peer, peer, digest=handle_hash(uuid4().hex))


MANAGE = "/api/v1/me/owner-connections"
CALLBACK = "https://client.invalid/complete"
PROFILE = IssuerProfile(
    ORIGIN,
    "https://settings.invalid",
    (
        Registration(CLI.client_id, "cli", "http://127.0.0.1/callback", SCOPES),
        Registration(MCP.client_id, "mcp", CALLBACK, SCOPES),
    ),
)


def authorization(client):
    verifier = sessions.new_token()
    proof = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    return {
        "response_type": "code",
        "resource": client.resource,
        "client_id": client.client_id,
        "scope": " ".join(sorted(SCOPES)),
        "code_challenge_method": "S256",
        "code_challenge": proof,
        "redirect_uri": owner_access.CLAUDE_CALLBACK
        if client.client_id == "storydump-claude"
        else CALLBACK
        if client == MCP
        else "http://127.0.0.1:53214/callback",
        "state": sessions.new_token(),
    }, verifier


def exchange_form(params, verifier, decision):
    redirect = decision["redirect_uri"]
    callback, query = redirect.split("?")
    assert callback == params["redirect_uri"]
    reply = dict(parse_qsl(query, strict_parsing=True))
    assert reply["iss"] == params["resource"].rsplit("/", 1)[0]
    assert reply["state"] == params["state"]
    return {
        "grant_type": "authorization_code",
        "code": reply["code"],
        "code_verifier": verifier,
        **{k: params[k] for k in ("redirect_uri", "client_id", "resource")},
    }


def refresh_form(client, pair):
    return {
        "grant_type": "refresh_token",
        "client_id": client.client_id,
        "resource": client.resource,
        "refresh_token": pair["refresh_token"],
    }


async def approved_code(issuer, actor, ws, client=MCP):
    params, verifier = authorization(client)
    selection = await issuer.review(actor, ws, params)
    ref = selection["connection_ref"]
    result = await issuer.decide(actor, ws, ref, "allow", params["state"])
    return ref, exchange_form(params, verifier, result)


async def authorized_read(store, actor, ws, client):
    issuer = Issuer(store, PROFILE)
    ref, form = await approved_code(issuer, actor, ws, client)
    pair = await issuer.exchange(form)
    value = pair["access_token"]
    grant = await store.resolve(value, client.audience, client.resource)
    assert grant.ref == ref and grant.workspace_ref == pair["workspace_ref"]
    return grant, value


PRODUCTION = {"RAILWAY_ENVIRONMENT_NAME": "production"}


def release(p, client_id):
    now = datetime.now(timezone.utc)
    return owner_access.Enrollment(
        frozenset(
            (p.actor.user_id, ws, client)
            for ws in (p.studio, p.gallery)
            for client in (vocabulary.OWNER_CLI_CLIENT_ID, client_id)
        ),
        now - timedelta(minutes=1),
        now + timedelta(hours=1),
        now + timedelta(hours=2),
    )


def private_enrollment(person, workspace, contract="sd2"):
    from tests.owner_reads.fixture import enrollment_record

    opens = int(datetime.now(timezone.utc).timestamp()) - 86400
    env, record = enrollment_record(person, workspace, opens, contract=contract)
    env["OWNER_READ_SELECTION"] = record
    return PRODUCTION | env


async def member_session_headers(engine, people):
    async with engine.begin() as tx:
        actor = await sessions.issue(tx, user_id=people.actor.user_id)
        peer = await sessions.issue(tx, user_id=people.peer.user_id)
    return {"Authorization": "Bearer " + actor}, {"Authorization": "Bearer " + peer}


# One socket-only database, but independent callers. Sharing one peer across
# tests spends the real pre-auth budget before the last exchange.
_web_peers = itertools.count(1)


@pytest.fixture
async def web(access, request, monkeypatch):
    store, p = access
    client_id = getattr(request, "param", None)
    if client_id:
        if client_id in ("sd2", "sd3"):
            ws = getattr(p, request.getfixturevalue("alias"))
            env = private_enrollment(p.actor.user_id, ws, client_id)
            enrollment = owner_release.selection(env)
            client_id = "storydump-codex"
        else:
            enrollment = release(p, client_id)
            monkeypatch.setattr(owner_release, "selection", lambda _: enrollment)
            env = PRODUCTION
        profile = IssuerProfile.hosted(enrollment)
        app = create_app(engine=store.engine, env=env)
        cli, mcp = (
            next(c for c in profile.read_clients if c.client_id == name)
            for name in (vocabulary.OWNER_CLI_CLIENT_ID, client_id)
        )
    else:
        profile, cli, mcp = PROFILE, CLI, MCP
        app = create_app(engine=store.engine, env={}, owner_profile=PROFILE)
    peer_ip = f"2001:db8:{next(_web_peers):x}::1"
    transport = httpx.ASGITransport(app=app, client=(peer_ip, 32100))
    async with httpx.AsyncClient(transport=transport, base_url=profile.origin) as http:
        actor, peer = await member_session_headers(store.engine, p)
        yield SimpleNamespace(
            http=http,
            profile=profile,
            env=env if profile.enrollment else {},
            cli=cli,
            mcp=mcp,
            actor=actor,
            peer=peer,
            p=p,
            store=store,
        )


async def api_read(web, client, pair, op="workspace_status", **window):
    headers = {
        "Authorization": "Bearer " + pair["access_token"],
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": VERSION,
    }
    data = {"name": op, "arguments": {"workspace": pair["workspace_ref"], **window}}
    if client.audience == "mcp":
        listing = op == "tools/list"
        data = {
            "jsonrpc": "2.0",
            "method": "tools/list" if listing else "tools/call",
            "params": {} if listing else data,
            "id": 1,
        }
    return await web.http.post(client.resource, headers=headers, json=data)


@pytest.mark.asyncio
@pytest.mark.parametrize("client", [MCP, CLI], ids=["mcp", "cli"])
async def test_injected_consent_and_rotation(web, client, caplog):
    http, ws = web.http, web.p.gallery
    params, verifier = authorization(client)
    nav = await http.get("/oauth/authorize", params=params)
    assert nav.status_code == 302
    review_request = dict(parse_qsl(urlsplit(nav.headers["location"]).fragment))
    assert review_request == params
    setup = {"workspace_id": ws, "request": review_request}
    review = await http.post(MANAGE + "/review", json=setup, headers=web.actor)
    assert review.status_code == 200
    selection = review.json()
    assert set(selection) == {
        "connection_ref",
        "client_id",
        "audience",
        "resource",
        "workspace_ref",
        "scopes",
        "redirect_uri",
        "pending_until",
    }
    ref = selection["connection_ref"]
    choice = {
        "workspace_id": ws,
        "connection_ref": ref,
        "decision": "allow",
        "state": params["state"],
    }
    for headers, edit, status in (
        (web.peer, {}, 404),
        (web.actor, {"workspace_id": web.p.studio}, 404),
        (web.actor, {"state": sessions.new_token()}, 400),
    ):
        rejected = await http.post(
            MANAGE + "/decision", headers=headers, json=choice | edit
        )
        assert rejected.status_code == status
    decision = await http.post(MANAGE + "/decision", json=choice, headers=web.actor)
    assert decision.status_code == 200
    assert (
        await http.post(MANAGE + "/decision", json=choice, headers=web.actor)
    ).status_code == 400
    form = exchange_form(params, verifier, decision.json())
    for change in (
        {"resource": (CLI if client == MCP else MCP).resource},
        {
            "redirect_uri": params["redirect_uri"].replace("53214", "53215")
            if client == CLI
            else CALLBACK + "/"
        },
        {"code_verifier": sessions.new_token()},
    ):
        refused = await http.post("/oauth/token", data=form | change)
        assert refused.status_code == 400
        assert set(refused.json()) == {"error"}
    result = await http.post("/oauth/token", data=form)
    assert result.status_code == 200
    pair = result.json()
    assert set(pair) == {
        "access_token",
        "refresh_token",
        "expires_in",
        "scope",
        "workspace_ref",
        "token_type",
    }
    assert pair["token_type"] == "Bearer" and 0 < pair["expires_in"] <= 900
    assert pair["workspace_ref"] == selection["workspace_ref"]

    async def status():
        reply = await http.get(MANAGE, params={"workspace_id": ws}, headers=web.actor)
        assert reply.status_code == 200
        [item] = reply.json()["connections"]
        assert item["connection_ref"] == ref
        assert set(item) == (set(selection) - {"redirect_uri", "pending_until"}) | {
            "first_read_at",
            "last_read_at",
            "expires_at",
            "access_until",
            "state",
        }
        return item

    before = await status()
    assert before["state"] == "unverified"
    refresh = await http.post(
        "/oauth/token", data=refresh_form(client, pair) | {"scope": "workspace:status"}
    )
    assert refresh.status_code == 200
    current = refresh.json()
    assert (await api_read(web, client, pair)).status_code == 401
    denied = await api_read(web, client, current, "planned_stories")
    assert (
        denied.status_code == 403
        and "insufficient_scope" in denied.headers["www-authenticate"]
    )
    assert (await status())["state"] == "unverified"
    assert (
        await http.post(
            "/oauth/token",
            data=refresh_form(client, current) | {"scope": params["scope"]},
        )
    ).status_code == 400
    response = await api_read(web, client, current)
    assert response.status_code == 200
    payload = response.json()
    if client == MCP:
        payload = payload["result"]["structuredContent"]
    assert payload == {
        "v": 1,
        "kind": "workspace_status",
        "data": {"paused": True, "dry_run": True},
        "error": None,
    }
    verified = await status()
    assert (
        verified["state"] == "verified"
        and verified["expires_at"] == before["expires_at"]
    )
    assert verified["scopes"] == ["workspace:status"]
    target = {"workspace_id": ws, "connection_ref": ref}
    assert (
        await http.post(MANAGE + "/revoke", headers=web.peer, json=target)
    ).status_code == 404
    assert (
        await http.post(MANAGE + "/revoke", headers=web.actor, json=target)
    ).json() == {"revoked": True}
    assert (await status())["state"] == "revoked"
    assert (await api_read(web, client, current)).status_code == 401
    exposed = caplog.text + str(verified) + response.text + str(response.headers)
    assert all(
        v not in exposed
        for v in (
            verifier,
            params["state"],
            form["code"],
            web.actor["Authorization"],
            pair["access_token"],
            pair["refresh_token"],
            current["access_token"],
            current["refresh_token"],
        )
    )


@pytest.mark.asyncio
async def test_one_decision_per_review_and_session(access):
    store, p = access
    issuer = Issuer(store, PROFILE)
    other, _ = await fresh_session(store, p.actor)
    params, _ = authorization(CLI)
    ref = (await issuer.review(p.actor, p.studio, params))["connection_ref"]
    with pytest.raises(TenantResolutionError):
        await issuer.decide(other, p.studio, ref, "allow", params["state"])
    denied = await issuer.decide(p.actor, p.studio, ref, "deny", params["state"])
    reply = dict(parse_qsl(urlsplit(denied["redirect_uri"]).query))
    assert reply == {"iss": ORIGIN, "state": params["state"], "error": "access_denied"}
    assert (await store.describe(other, p.studio, ref))["state"] == "revoked"
    with pytest.raises(TenantResolutionError):
        await issuer.decide(p.actor, p.studio, ref, "allow", params["state"])


@pytest.mark.asyncio
async def test_exchange_rollback_and_confirmed_replay(access, cluster, monkeypatch):
    store, p = access
    issuer = Issuer(store, PROFILE)
    ref, form = await approved_code(issuer, p.actor, p.studio)
    # Lose the transaction after code consumption and access reservation.
    original = store.bind_in

    async def interrupt(*args, **kwargs):
        assert await original(*args, **kwargs)
        raise RuntimeError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(store, "bind_in", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            await issuer.exchange(form)
    assert (await store.describe(p.actor, p.studio, ref))["state"] == "pending"
    pair = await issuer.exchange(form)

    async def resolve():
        return await store.resolve(pair["access_token"], "mcp", MCP.resource)

    with pytest.raises(OAuthError, match="invalid_grant"):
        await issuer.exchange(form | {"code_verifier": sessions.new_token()})
    assert await resolve()
    with cluster.admin.connect() as db:
        stored = db.scalar(
            text(
                "SELECT row_to_json(c)::text||row_to_json(x)::text||row_to_json(r)::text"
                " FROM owner_read_connections c JOIN owner_read_exchanges x ON x.connection_id=c.id"
                " JOIN owner_read_refreshes r ON r.connection_id=c.id WHERE c.id=:id"
            ),
            {"id": ref},
        )
        assert all(
            value not in stored
            for value in (
                form["code"],
                form["code_verifier"],
                pair["access_token"],
                pair["refresh_token"],
            )
        )
    with pytest.raises(OAuthError, match="invalid_grant"):
        await issuer.exchange(form)
    assert not await resolve()
    with pytest.raises(OAuthError, match="invalid_grant"):
        await issuer.refresh(refresh_form(MCP, pair))


@pytest.mark.asyncio
async def test_refresh_race_with_expired_access_and_original_session_cap(
    access, cluster
):
    store, p = access
    issuer = Issuer(store, PROFILE)
    with cluster.admin.begin() as conn:
        end = conn.scalar(
            text(
                "UPDATE session_tokens SET created_at=clock_timestamp()-make_interval(secs=>:age)+interval '3 minutes',"
                " last_seen_at=NULL WHERE id=:id RETURNING created_at+make_interval(secs=>:age)"
            ),
            {"id": p.actor.id, "age": connections.settings.SESSION_MAX_AGE_SECONDS},
        )
    ref, form = await approved_code(issuer, p.actor, p.studio)
    old = await issuer.exchange(form)
    with cluster.admin.begin() as conn:
        assert conn.execute(
            text(
                "UPDATE owner_read_connections SET access_until=clock_timestamp() WHERE id=:id"
                " RETURNING pending_until,expires_at"
            ),
            {"id": ref},
        ).one() == (end, end)
    assert not await store.resolve(old["access_token"], "mcp", MCP.resource)
    results = await asyncio.gather(
        *(issuer.refresh(refresh_form(MCP, old)) for _ in range(2)),
        return_exceptions=True,
    )
    [issued] = [r for r in results if isinstance(r, dict)]
    [error] = [r for r in results if isinstance(r, OAuthError)]
    assert error.code == "invalid_grant" and issued["expires_in"] <= 180
    assert (await store.describe(p.actor, p.studio, ref))["state"] == "revoked"
    assert not await store.resolve(issued["access_token"], "mcp", MCP.resource)
    with cluster.admin.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT last_seen_at FROM session_tokens WHERE id=:id"),
                {"id": p.actor.id},
            )
            is None
        )
        assert conn.execute(
            text(
                "SELECT count(*),min(expires_at),max(expires_at) FROM owner_read_refreshes WHERE connection_id=:id"
            ),
            {"id": ref},
        ).one() == (2, end, end)


@pytest.mark.asyncio
async def test_code_deadline_during_exchange_wait(access, cluster):
    store, p = access
    issuer = Issuer(store, PROFILE)
    ref, form = await approved_code(issuer, p.actor, p.gallery)
    with cluster.admin.begin() as blocker:
        blocker.execute(
            text(
                "UPDATE owner_read_exchanges SET code_until=clock_timestamp()+interval '250 milliseconds'"
                " WHERE connection_id=:id"
            ),
            {"id": ref},
        )
        job = asyncio.create_task(issuer.exchange(form))
        await wait_for_blocked_ingress(cluster.admin)
        await asyncio.sleep(0.26)
    with pytest.raises(OAuthError, match="invalid_grant"):
        await job
    assert (await store.describe(p.actor, p.gallery, ref))["state"] == "expired"
    with cluster.admin.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT consumed_at FROM owner_read_exchanges WHERE connection_id=:id"
                ),
                {"id": ref},
            )
            is None
        )


def stop_id(offset=0):
    return f"{int(time.time() * 1000) + offset}.{uuid4()}"


@pytest.mark.asyncio
async def test_personal_stop_receipt_and_later_consent(web, cluster):
    http, store, p = web.http, web.store, web.p
    issuer = Issuer(store, PROFILE)
    reads = [
        await authorized_read(store, p.actor, p.studio, MCP),
        await authorized_read(store, p.actor, p.gallery, CLI),
    ]
    peer = await authorized_read(store, p.peer, p.gallery, CLI)
    _, form = await approved_code(issuer, p.actor, p.gallery)
    setup, _ = authorization(CLI)
    pending = await issuer.review(p.actor, p.studio, setup)
    expired = await store.begin_setup(p.actor, p.gallery, CLI, SCOPES)
    with cluster.admin.begin() as db:
        expired_at = db.scalar(
            text(
                "UPDATE owner_read_connections SET pending_until=clock_timestamp() WHERE id=:id RETURNING pending_until"
            ),
            {"id": expired.ref},
        )
    operation = {"operation_id": stop_id()}

    async def post(path="stop", headers=web.actor, body=operation):
        return await http.post(MANAGE + "/" + path, headers=headers, json=body)

    assert (await post("stop-status")).status_code == 404
    for offset in (-360_000, 360_000):
        assert (await post(body={"operation_id": stop_id(offset)})).status_code == 400
    for grant, handle in reads:
        assert (await request(store, grant, handle)).status_code == 200
    # Recover a lost response using only the operation ID. Compare the two
    # server replies afterwards to prove both requests acknowledged the same stop.
    replies = await asyncio.gather(post(), post())
    recovered = await post("stop-status")
    assert recovered.status_code == 200
    receipt = recovered.json()
    assert all(r.status_code == 200 and r.json() == receipt for r in replies)
    assert receipt == operation | {"stopped": True, "retired_at": receipt["retired_at"]}
    assert (await post("stop-status", headers=web.peer)).status_code == 404
    for grant, _ in reads:
        state = await store.describe(p.actor, grant.workspace_id, grant.ref)
        assert state["state"] == "revoked"
        assert state["expires_at"] == datetime.fromisoformat(receipt["retired_at"])
    state = await store.describe(p.actor, p.gallery, expired.ref)
    assert state["state"] == "expired" and state["expires_at"] == expired_at
    for grant, handle in reads:
        assert (await request(store, grant, handle)).status_code == 401
    with pytest.raises(OAuthError):
        await issuer.exchange(form)
    with pytest.raises(TenantResolutionError):
        await issuer.decide(
            p.actor, p.studio, pending["connection_ref"], "allow", setup["state"]
        )
    later = await authorized_read(store, p.actor, p.gallery, MCP)
    assert (await post()).json() == receipt
    assert (await request(store, *later)).status_code == 200
    assert (await request(store, *peer)).status_code == 200
    with cluster.admin.begin() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM owner_read_retirements WHERE user_id=:u"),
                {"u": p.actor.user_id},
            )
            == 1
        )
        db.execute(
            text(
                "UPDATE owner_read_retirements SET retired_at=now()-interval '31 days' WHERE user_id=:u"
            ),
            {"u": p.actor.user_id},
        )
    assert (await post("stop-status")).status_code == 404


@pytest.mark.asyncio
async def test_signout_route_on_restricted_ingress(web):
    store, p = web.store, web.p
    grant = await authorized_read(store, p.actor, p.gallery, MCP)
    peer = await authorized_read(store, p.peer, p.gallery, CLI)
    url = "/auth/signout?everywhere=true"
    for expected in (2, 0):
        reply = await web.http.post(url, headers=web.actor)
        assert reply.status_code == 200
        assert reply.json() == {
            "signed_out": True,
            "revoked": expected,
            "revoked_tokens": 0,
        }
        assert "set-cookie" in reply.headers
    assert (await request(store, *grant)).status_code == 401
    assert (await request(store, *peer)).status_code == 200


@pytest.mark.asyncio
async def test_actor_and_workspace_scoped_pages(access):
    store, p = access
    assert await store.list_connections(p.actor, p.studio) == {
        "connections": [],
        "next_cursor": None,
    }
    refs = [
        (await store.begin_setup(p.actor, p.studio, CLI, SCOPES)).ref for _ in range(21)
    ]
    other = await store.begin_setup(p.peer, p.studio, MCP, SCOPES)
    await store.begin_setup(p.actor, p.gallery, MCP, SCOPES)
    page = await store.list_connections(p.actor, p.studio)
    assert [r["connection_ref"] for r in page["connections"]] == refs[:0:-1]
    tail = await store.list_connections(p.actor, p.studio, page["next_cursor"])
    assert (
        tail["next_cursor"] is None
        and [r["connection_ref"] for r in tail["connections"]] == refs[:1]
    )
    assert (await store.list_connections(p.actor, p.studio, other.ref))[
        "connections"
    ] == []


@pytest.mark.asyncio
async def test_withdrawn_client_scope_blocks_existing_handles_and_delivery(access):
    store, p = access
    grant, handle = await authorized_read(store, p.actor, p.gallery, MCP)
    restricted = replace(
        PROFILE,
        clients=(
            Registration(
                MCP.client_id, "mcp", CALLBACK, frozenset({"workspace:status"})
            ),
        ),
    )
    limited = PostgresAccess(store.engine, clients=restricted.read_clients)
    assert not await limited.resolve(handle, "mcp", MCP.resource)
    assert not await limited.finish(grant, "planned_stories", "ok")
    assert (await store.describe(p.actor, p.gallery, grant.ref))[
        "state"
    ] == "unverified"


@pytest.mark.asyncio
async def test_stop_fences_inflight_review_and_failed_stop_rolls_back(
    access, cluster, monkeypatch
):
    store, p = access
    issuer = Issuer(store, PROFILE)
    params, _ = authorization(CLI)
    operation = stop_id()
    with cluster.admin.begin() as blocker:
        blocker.execute(
            text("SELECT id FROM workspaces WHERE id=:id FOR UPDATE"), {"id": p.studio}
        )
        pending = asyncio.create_task(issuer.review(p.actor, p.studio, params))
        await wait_for_blocked_ingress(cluster.admin)
        stop = asyncio.create_task(store.stop(p.actor, operation))
        async with asyncio.timeout(1.5):
            while True:
                with cluster.admin.connect() as db:
                    blocked = db.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity WHERE usename='svc_ingress'"
                            " AND cardinality(pg_blocking_pids(pid))>0"
                        )
                    )
                if blocked >= 2:
                    break
                await asyncio.sleep(0.01)
    review, receipt = await asyncio.gather(pending, stop)
    assert receipt == await store.stop_status(p.actor, operation)
    with pytest.raises(TenantResolutionError):
        await issuer.decide(
            p.actor, p.studio, review["connection_ref"], "allow", params["state"]
        )
    live = await authorized_read(store, p.actor, p.gallery, MCP)
    original = connections._advance_epoch

    async def fail_after_advance(*args):
        await original(*args)
        raise RuntimeError("interrupted")

    attempt = stop_id()
    with monkeypatch.context() as patch:
        patch.setattr(connections, "_advance_epoch", fail_after_advance)
        with pytest.raises(RuntimeError, match="interrupted"):
            await store.stop(p.actor, attempt)
    assert await store.stop_status(p.actor, attempt) is None
    assert (await request(store, *live)).status_code == 200


def installed_clients(web, tmp_path, monkeypatch, alias):
    """Cross both client boundaries. Only the browser, keychain and wire are local doubles."""
    from storydump_cli.main import DEFAULT_API_URL, Runtime, cli
    from storydump_cli.owner_client import OwnerProfile

    ws = getattr(web.p, alias)
    loop = asyncio.get_running_loop()
    receipts = {}

    async def consent(url):
        nav = await web.http.get(url)
        assert nav.status_code == 302
        params = dict(parse_qsl(urlsplit(nav.headers["location"]).fragment))
        review = await web.http.post(
            MANAGE + "/review",
            headers=web.actor,
            json={"workspace_id": ws, "request": params},
        )
        assert review.status_code == 200
        selected = review.json()
        receipts[selected["audience"]] = selected
        answer = await web.http.post(
            MANAGE + "/decision",
            headers=web.actor,
            json={
                "workspace_id": ws,
                "connection_ref": selected["connection_ref"],
                "decision": "allow",
                "state": params["state"],
            },
        )
        assert answer.status_code == 200
        return answer.json()["redirect_uri"]

    def sync(call):
        return asyncio.run_coroutine_threadsafe(call, loop).result(timeout=5)

    def exchange(request):
        assert str(request.url) in {
            web.profile.origin + "/oauth/token",
            web.cli.resource,
        }
        reply = sync(
            web.http.request(
                request.method,
                request.url,
                headers=request.headers,
                content=request.content,
            )
        )
        return httpx.Response(
            reply.status_code, headers=reply.headers, content=reply.content
        )

    class MemoryStore:
        __module__ = "keyring.backends.macOS"

        def __init__(self):
            self.entries = {}

        def get_password(self, service, username):
            return self.entries.get((service, username))

        def set_password(self, service, username, value):
            self.entries[service, username] = value

    store = MemoryStore()
    keyring = SimpleNamespace(get_keyring=lambda: store)
    if web.profile.enrollment:
        import sys
        from storydump_cli import owner_client

        redirects = []

        def browser(url):
            redirects.append(sync(consent(url)))
            return True

        monkeypatch.setattr(owner_client, "_open_browser", browser)
        monkeypatch.setattr(owner_client, "_receive", lambda *_: redirects.pop())
        monkeypatch.setattr(
            httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(exchange)
        )
        monkeypatch.setitem(sys.modules, "keyring", keyring)
        profile = owner_client.HostedOwnerProfile()
    else:
        profile = OwnerProfile(
            ORIGIN,
            CLI.client_id,
            SCOPES,
            transport=httpx.MockTransport(exchange),
            keyring=keyring,
            authorize=lambda url: sync(consent(url)),
        )

    async def invoke(verb, *args, expected=0):
        runtime = Runtime(tmp_path, DEFAULT_API_URL, owner_profile=profile)
        argv = ["owner", verb, *args, "--json"]
        with redirect_stdout(io.StringIO()) as output:
            code = await asyncio.to_thread(
                cli.main, args=argv, standalone_mode=False, obj=runtime
            )
        assert code == expected
        envelope = json.loads(output.getvalue())
        assert bool(envelope["error"]) == bool(expected)
        return envelope

    return invoke, consent, receipts


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["storydump-codex"], indirect=True)
@pytest.mark.parametrize("failure", ["late", "lost_commit_ack"])
async def test_cli_withholds_late_exchange_without_retry(
    web, tmp_path, monkeypatch, failure
):
    invoke, _, _ = installed_clients(web, tmp_path, monkeypatch, "studio")
    rotate = Issuer._rotate
    replies = []

    tenant = PostgresAccess._tenant
    rotated = committed = False

    async def rotate_once(*args, **kwargs):
        nonlocal rotated
        pair, deadline = await rotate(*args, **kwargs)
        assert not rotated
        rotated = True
        return pair, time.monotonic() - 1 if failure == "late" else deadline

    @asynccontextmanager
    async def after_commit(*args, **kwargs):
        nonlocal committed
        async with tenant(*args, **kwargs) as tx:
            yield tx
        if rotated and not committed:
            committed = True
            if failure == "lost_commit_ack":
                raise ConnectionError("commit acknowledgment lost")

    async def observe(response):
        if response.request.url.path == "/oauth/token":
            await response.aread()
            replies.append((response.status_code, response.json()))

    monkeypatch.setattr(Issuer, "_rotate", rotate_once)
    monkeypatch.setattr(PostgresAccess, "_tenant", after_commit)
    web.http.event_hooks["response"].append(observe)
    result = await invoke("connect", "--alias", "studio", expected=4)
    assert committed
    assert replies == [(500, {"error": "server_error"})]
    assert result["error"]["reason"] == "api_unreachable"
    assert "unconfirmed" in result["error"]["detail"]


async def approved_clients(web, tmp_path, monkeypatch, alias):
    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    cli_pair = await invoke("connect", "--alias", alias)
    pair = await approve_mcp(web, consent, SCOPES)
    assert cli_pair["data"]["workspace_ref"] != pair["workspace_ref"]
    return invoke, receipts, cli_pair["data"]["workspace_ref"], pair


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["busy"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_sd3_truncated_plans_are_incomplete_on_both_clients(
    web, tmp_path, monkeypatch, alias
):
    # The only pending review is slot 200. Neither client may claim zero.
    invoke, _, _, pair = await approved_clients(web, tmp_path, monkeypatch, alias)
    for name in ("planned_reviews", "planning_calendar"):
        printed = await invoke(name, "--workspace", alias)
        result = (await api_read(web, web.mcp, pair, name)).json()["result"]
        assert (
            printed
            == result["structuredContent"]
            == json.loads(result["content"][0]["text"])
        )
        data = printed["data"]
        assert data["truncated"] and data["next_offset"] is None
        if name == "planned_reviews":
            assert data["slots"] == [] and data["total"] is None
        else:
            assert data["days"] == [
                {
                    "date": "2026-12-27",
                    "scheduled": 199,
                    "awaiting_approval": 0,
                    "complete": False,
                }
            ]


@pytest.mark.asyncio
@_workspace_examples
@pytest.mark.parametrize("access", ["known_rows"], indirect=True)
@pytest.mark.parametrize(
    "web", [None, "storydump-codex", "storydump-claude", "sd2", "sd3"], indirect=True
)
async def test_installed_cli_and_mcp_through_composed_app(
    web, tmp_path, monkeypatch, alias, paused, stories
):
    ws = getattr(web.p, alias)
    invoke, receipts, cli_ref, pair = await approved_clients(
        web, tmp_path, monkeypatch, alias
    )
    selected = ("--workspace", alias)
    listing = await invoke("list", *selected)
    tools = (await api_read(web, web.mcp, pair, "tools/list")).json()["result"]["tools"]
    enrollment = web.profile.enrollment
    planning = (
        planning_examples(alias)
        if enrollment is None or enrollment.contract == "sd3"
        else ()
    )
    if enrollment is not None:
        profile = await web.http.get(
            MANAGE + "/profile", params={"workspace_id": ws}, headers=web.actor
        )
        assert profile.status_code == 200
        assert profile.json().get("contract", "sd2") == enrollment.contract
        assert {r.get("contract", "sd2") for r in receipts.values()} == {
            enrollment.contract
        }
        assert len({r["connection_ref"] for r in receipts.values()}) == 2
    for catalog, ref in (
        (tools, pair["workspace_ref"]),
        (listing["data"]["tools"], cli_ref),
    ):
        for tool in catalog:
            assert tool["inputSchema"]["properties"]["workspace"].pop("const") == ref
        assert [op["name"] for op in catalog] == [
            "workspace_status",
            "planned_stories",
            *(name for name, _, _ in planning),
        ]
    assert listing["data"]["tools"] == tools
    if not planning:
        # An existing hosted grant cannot call a newer tool by guessing its name.
        for name in ("planning_calendar", "planned_reviews"):
            refused = await invoke(name, *selected, expected=64)
            assert refused["error"]["reason"] == "unknown_command"
            assert (await api_read(web, web.mcp, pair, name)).json()["error"][
                "data"
            ] == refused

    async def statuses():
        reply = await web.http.get(
            MANAGE, params={"workspace_id": ws}, headers=web.actor
        )
        assert reply.status_code == 200
        refs = {selection["connection_ref"] for selection in receipts.values()}
        rows = [r for r in reply.json()["connections"] if r["connection_ref"] in refs]
        assert len(rows) == 2
        if enrollment is not None:
            assert {r.get("contract", "sd2") for r in rows} == {enrollment.contract}
        return rows

    assert all(
        r["state"] == "unverified" and r["last_read_at"] is None
        for r in await statuses()
    )
    for operation, expected_data, window in (
        *planning,
        ("workspace_status", {"paused": paused, "dry_run": True}, {}),
        (
            "planned_stories",
            {
                "stories": stories[:1],
                "next_offset": 1 if stories else None,
                "truncated": False,
            },
            {"limit": 1, "offset": 0},
        ),
        (
            "planned_stories",
            {"stories": stories[1:], "next_offset": None, "truncated": False},
            {"limit": 1, "offset": 1},
        ),
    ):
        expected = {"v": 1, "kind": operation, "data": expected_data, "error": None}
        args = [
            part for key, value in window.items() for part in ("--" + key, str(value))
        ]
        printed = await invoke(operation, *selected, *args)
        assert printed == expected
        result = (await api_read(web, web.mcp, pair, operation, **window)).json()[
            "result"
        ]
        assert result["structuredContent"] == expected
        assert json.loads(result["content"][0]["text"]) == printed
    assert all(r["state"] == "verified" and r["last_read_at"] for r in await statuses())

    revoke = {"workspace_id": ws, "connection_ref": receipts["cli"]["connection_ref"]}
    assert (
        await web.http.post(MANAGE + "/revoke", headers=web.actor, json=revoke)
    ).status_code == 200
    await invoke("workspace_status", *selected, expected=3)
    for name, _, _ in planning:
        await invoke(name, *selected, expected=3)
        assert (await api_read(web, web.mcp, pair, name)).status_code == 200
    assert (await api_read(web, web.mcp, pair)).status_code == 200
    operation = {"operation_id": stop_id()}
    await web.http.post(MANAGE + "/stop", headers=web.actor, json=operation)
    recovered = await web.http.post(
        MANAGE + "/stop-status", headers=web.actor, json=operation
    )
    assert (
        recovered.status_code == 200
        and recovered.json()["operation_id"] == operation["operation_id"]
    )
    assert (await api_read(web, web.mcp, pair)).status_code == 401
    for name, _, _ in planning:
        assert (await api_read(web, web.mcp, pair, name)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["cli", "mcp"])
@pytest.mark.parametrize("replacement", ["new_generation", "sd3"])
async def test_persistent_clients_across_redeploy_and_new_generation(
    access, cluster, first, replacement
):
    """Age synthetic consents, expire bearers and boot the ordinary API again."""
    from src.config.release import COMMIT_VAR
    from tests.owner_reads.fixture import enrollment_record

    store, p = access
    actor, ws = p.actor, p.studio
    env = private_enrollment(actor.user_id, ws)

    def boot():
        profile = IssuerProfile.hosted(owner_release.selection(env))
        transport = httpx.ASGITransport(app=create_app(engine=store.engine, env=env))
        return Issuer(
            PostgresAccess(
                store.engine,
                clients=profile.read_clients,
                enrollment=profile.enrollment,
            ),
            profile,
        ), httpx.AsyncClient(transport=transport, base_url=profile.origin)

    issuer, http = boot()
    clients = sorted(issuer.profile.read_clients, key=lambda c: c.audience != first)
    pairs = {}
    async with http:
        for client in clients:
            _, form = await approved_code(issuer, actor, ws, client)
            pair = await issuer.exchange(form)
            pairs[client] = pair
            # The first connection is usable before the other even exists.
            assert (
                await api_read(SimpleNamespace(http=http), client, pair)
            ).status_code == 200

    with cluster.admin.begin() as db:
        db.execute(
            text(
                "UPDATE owner_read_connections SET created_at=clock_timestamp()-interval '1 hour',"
                " access_until=clock_timestamp() WHERE user_id=:user"
            ),
            {"user": actor.user_id},
        )
    env[COMMIT_VAR] = "b" * 40
    issuer, http = boot()
    async with http:
        for client, old in pairs.items():
            assert (
                await api_read(SimpleNamespace(http=http), client, old)
            ).status_code == 401
            renewed = await http.post("/oauth/token", data=refresh_form(client, old))
            assert renewed.status_code == 200
            pairs[client] = renewed.json()
            assert (
                await api_read(SimpleNamespace(http=http), client, pairs[client])
            ).status_code == 200

    client = clients[0]
    _, code = await approved_code(issuer, actor, ws, client)
    request, _ = authorization(client)
    pending = await issuer.review(actor, ws, request)
    with cluster.admin.begin() as db:
        db.execute(
            text(
                "UPDATE owner_read_connections SET created_at=clock_timestamp()-interval '1 hour'"
                " WHERE user_id=:user"
            ),
            {"user": actor.user_id},
        )
    # A different contract must reject old grants even if an operator
    # accidentally supplies the same generation instead of a later cutoff.
    upgrade = replacement == "sd3"
    _, env["OWNER_READ_SELECTION"] = enrollment_record(
        actor.user_id,
        ws,
        int(env["OWNER_READ_SELECTION"].split(":")[3])
        if upgrade
        else int(datetime.now(timezone.utc).timestamp()) - 60,
        contract="sd3" if upgrade else "sd2",
        environment=env["RAILWAY_ENVIRONMENT_ID"],
        service=env["RAILWAY_SERVICE_ID"],
    )
    issuer, http = boot()
    async with http:
        old_rows = await issuer.access.list_connections(actor, ws)
        assert {r["state"] for r in old_rows["connections"]} == {"blocked"}
        with pytest.raises(TenantResolutionError):
            await issuer.decide(
                actor, ws, pending["connection_ref"], "allow", request["state"]
            )
        assert (await http.post("/oauth/token", data=code)).status_code == 400
        assert await issuer.access.revoke(actor, ws, pending["connection_ref"])
        assert (await issuer.access.describe(actor, ws, pending["connection_ref"]))[
            "state"
        ] == "revoked"
        for client, pair in pairs.items():
            assert (
                await api_read(SimpleNamespace(http=http), client, pair)
            ).status_code == 401
            assert (
                await http.post("/oauth/token", data=refresh_form(client, pair))
            ).status_code == 400
        for client in clients:
            _, form = await approved_code(issuer, actor, ws, client)
            fresh = await issuer.exchange(form)
            renewed = await issuer.refresh(refresh_form(client, fresh))
            name = "planned_reviews" if upgrade else "workspace_status"
            web = SimpleNamespace(http=http)
            assert (await api_read(web, client, renewed, name)).status_code == 200
            if upgrade:
                narrowed = await issuer.refresh(
                    refresh_form(client, renewed) | {"scope": "workspace:status"}
                )
                listing = (await api_read(web, client, narrowed, "tools/list")).json()
                tools = listing["result" if client.audience == "mcp" else "data"][
                    "tools"
                ]
                assert [tool["name"] for tool in tools] == ["workspace_status"]
                for operation in ("planning_calendar", "planned_reviews"):
                    assert (
                        await api_read(web, client, narrowed, operation)
                    ).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("retirement", ["management", "removed_scopes"])
async def test_enrollment_retirement_preserves_withdrawal(
    access, monkeypatch, retirement
):
    store, p = access
    env = private_enrollment(p.actor.user_id, p.studio)
    query = {"workspace_id": p.studio}
    actor, peer = await member_session_headers(store.engine, p)

    def boot():
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(engine=store.engine, env=env)),
            base_url=vocabulary.API_URL,
        )

    profile = IssuerProfile.hosted(owner_release.selection(env))
    clients = {c.client_id: c for c in profile.read_clients}
    assert set(clients) == {"storydump-workspace-cli", "storydump-codex"}
    codex = clients["storydump-codex"]
    async with boot() as http:
        unregistered, _ = authorization(replace(codex, client_id="storydump-claude"))
        assert (
            await http.get("/oauth/authorize", params=unregistered)
        ).status_code == 400
        selected = await http.get(MANAGE + "/profile", headers=actor, params=query)
        choices = selected.json()["clients"]
        assert [c["client_id"] for c in choices] == [
            "storydump-workspace-cli",
            "storydump-codex",
        ]
        for session, ws, client_id in (
            (actor, p.gallery, "storydump-codex"),
            (peer, p.studio, "storydump-codex"),
        ):
            params, _ = authorization(clients[client_id])
            denied = await http.post(
                MANAGE + "/review",
                headers=session,
                json={"workspace_id": ws, "request": params},
            )
            assert denied.status_code == 404
        params, verifier = authorization(codex)
        review = await http.post(
            MANAGE + "/review", headers=actor, json=query | {"request": params}
        )
        ref = review.json()["connection_ref"]
        decision = await http.post(
            MANAGE + "/decision",
            headers=actor,
            json=query
            | {"decision": "allow", "state": params["state"], "connection_ref": ref},
        )
        form = exchange_form(params, verifier, decision.json())
        pair = (await http.post("/oauth/token", data=form)).json()
        if retirement == "management":
            del env["OWNER_READ_SELECTION"]
        else:
            catalog = connections.catalog_scopes
            monkeypatch.setattr(
                connections,
                "catalog_scopes",
                lambda audience: (
                    frozenset() if audience == "mcp" else catalog(audience)
                ),
            )
        # This process still has its immutable selection until drained.
        assert (
            await api_read(SimpleNamespace(http=http), codex, pair)
        ).status_code == 200

    async with boot() as closed:
        profile_response = await closed.get(
            MANAGE + "/profile", params=query, headers=actor
        )
        assert profile_response.json()["clients"] == []
        assert (
            await api_read(SimpleNamespace(http=closed), codex, pair)
        ).status_code == 404
        assert (
            await closed.post("/oauth/token", data=refresh_form(codex, pair))
        ).status_code == 404
        history = await closed.get(MANAGE, params=query, headers=actor)
        assert (
            next(
                c for c in history.json()["connections"] if c["connection_ref"] == ref
            )["state"]
            == "blocked"
        )
        revoked = await closed.post(
            MANAGE + "/revoke", headers=actor, json=query | {"connection_ref": ref}
        )
        assert revoked.status_code == 200
        operation = {"operation_id": stop_id()}
        assert (
            await closed.post(MANAGE + "/stop", headers=actor, json=operation)
        ).status_code == 200
    async with boot() as recovery:
        receipt = await recovery.post(
            MANAGE + "/stop-status", headers=actor, json=operation
        )
        assert receipt.json()["operation_id"] == operation["operation_id"]
    assert (
        await store.resolve(pair["access_token"], codex.audience, codex.resource)
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["storydump-codex"], indirect=True)
async def test_enrollment_eligibility_and_withdrawal(web, monkeypatch):
    """Same origin and resource across releases, with synthetic enrollment inputs only."""
    profile, p, http = web.profile, web.p, web.http
    enrollment, engine = profile.enrollment, web.store.engine
    endpoint = MANAGE + "/profile"
    query = {"workspace_id": p.studio}
    response = await http.get(endpoint, params=query, headers=web.actor)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"issuer", "clients"}
    assert response.json()["issuer"] == vocabulary.API_URL
    assert [c["client_id"] for c in response.json()["clients"]] == [
        web.cli.client_id,
        web.mcp.client_id,
    ]
    assert p.actor.user_id not in response.text and p.studio not in response.text
    assert (await http.get(endpoint, headers=web.actor)).json()["clients"] == []
    assert (await http.get(endpoint, params=query, headers=web.peer)).json()[
        "clients"
    ] == []
    assert (await http.get(endpoint)).status_code == 401
    assert (
        await http.get(
            endpoint, params={"workspace_id": str(uuid4())}, headers=web.actor
        )
    ).status_code == 404
    for client in profile.read_clients:
        if client != web.cli:
            params, _ = authorization(client)
            headers = web.actor if client != web.mcp else web.peer
            denied = await http.post(
                MANAGE + "/review", headers=headers, json={**query, "request": params}
            )
            assert denied.status_code == 404

    def access_for(selection):
        return PostgresAccess(
            engine, clients=profile.read_clients, enrollment=selection
        )

    def deploy(selection):
        monkeypatch.setattr(owner_release, "selection", lambda _: selection)
        app = create_app(engine=engine, env=PRODUCTION)
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=profile.origin
        )

    access = access_for(enrollment)
    issuer = Issuer(access, profile)
    ref, code = await approved_code(issuer, p.actor, p.studio, web.mcp)
    pair = await issuer.exchange(code)
    assert (await api_read(web, web.mcp, pair)).status_code == 200
    grant = await access.resolve(pair["access_token"], "mcp", web.mcp.resource)
    assert grant and grant.ref == ref

    async def current(client):
        page = await client.get(MANAGE, params=query, headers=web.actor)
        (row,) = page.json()["connections"]
        assert row["connection_ref"] == ref and row["last_read_at"]
        assert "created_at" not in row
        return row

    paused = replace(enrollment, issue_until=enrollment.opens)
    async with deploy(paused) as client:
        active = await current(client)
        assert (
            active["state"] == "verified"
            and active["expires_at"] == active["access_until"]
        )
        assert (await client.get(endpoint, params=query, headers=web.actor)).json()[
            "clients"
        ] == []
        params, _ = authorization(web.mcp)
        assert (await client.get("/oauth/authorize", params=params)).status_code == 503
        refresh = await client.post("/oauth/token", data=refresh_form(web.mcp, pair))
        assert refresh.status_code == 503
        assert (
            await api_read(SimpleNamespace(http=client), web.mcp, pair)
        ).status_code == 200
    for closed in (
        replace(paused, read_until=enrollment.opens),
        replace(
            enrollment, seats=frozenset(s for s in enrollment.seats if s[1] != p.studio)
        ),
        replace(
            enrollment,
            seats=frozenset(s for s in enrollment.seats if s[2] != web.mcp.client_id),
        ),
        replace(enrollment, opens=datetime.now(timezone.utc)),
    ):
        assert not await access_for(closed).finish(grant, "workspace_status", "ok")
        async with deploy(closed) as client:
            assert (await current(client))["state"] == "blocked"
            assert (
                await api_read(SimpleNamespace(http=client), web.mcp, pair)
            ).status_code == 401
    async with deploy(replace(enrollment, seats=frozenset())) as client:
        assert (await current(client))["state"] == "blocked"
        assert (
            await client.get("/.well-known/oauth-authorization-server")
        ).status_code == 404
        assert (
            await api_read(SimpleNamespace(http=client), web.mcp, pair)
        ).status_code == 404
        assert (await client.get(endpoint, headers=web.actor)).json()["clients"] == []
        stop = {"operation_id": stop_id()}
        for path in ("/stop", "/stop-status"):
            reply = await client.post(MANAGE + path, headers=web.actor, json=stop)
            assert reply.status_code == 200
            assert reply.json()["operation_id"] == stop["operation_id"]
    assert (await api_read(web, web.mcp, pair)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("retire", ["storydump-claude", "storydump-codex"])
async def test_hosted_discovery_and_independent_connections(
    access, cluster, monkeypatch, retire
):
    store, p = access
    seed_enrollment = release(p, retire)
    enrollment = replace(
        seed_enrollment,
        seats=frozenset(
            (user, ws, c.client_id)
            for user in (p.actor.user_id, p.peer.user_id)
            for ws in (p.studio, p.gallery)
            for c in owner_access.CLIENTS
        ),
    )
    profile = IssuerProfile.hosted(enrollment)
    monkeypatch.setattr(owner_release, "selection", lambda _: enrollment)
    app = create_app(engine=store.engine, env=PRODUCTION)
    async with store.engine.begin() as tx:
        session = await sessions.issue(tx, user_id=p.actor.user_id)
    actor = {"Authorization": "Bearer " + session}
    transport = httpx.ASGITransport(app=app, client=("192.0.2.23", 39700))
    async with httpx.AsyncClient(transport=transport, base_url=profile.origin) as http:
        web = SimpleNamespace(http=http)
        receipts = {}
        clients = {c.client_id: c for c in profile.read_clients}
        for name, client in clients.items():
            if client.audience != "mcp":
                continue
            initialize = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "capabilities": {},
                    "protocolVersion": VERSION,
                    "clientInfo": {"name": name, "version": "fixture"},
                },
            }
            challenge = await http.post("/mcp", json=initialize)
            assert challenge.status_code == 401 and "result" not in challenge.json()
            url = (
                challenge.headers["www-authenticate"]
                .split('resource_metadata="')[1]
                .split('"')[0]
            )
            metadata = (await http.get(url)).json()
            assert metadata["resource"] == client.resource
            assert metadata["authorization_servers"] == [profile.origin]
            assert set(metadata["scopes_supported"]) == SCOPES
            issuer_url = metadata["authorization_servers"][0]
            discovery = (
                await http.get(issuer_url + "/.well-known/oauth-authorization-server")
            ).json()
            assert discovery["issuer"] == issuer_url
            params, verifier = authorization(client)
            params["resource"] = metadata["resource"]
            params["scope"] = (
                challenge.headers["www-authenticate"].split('scope="')[1].split('"')[0]
            )
            assert set(params["scope"].split()) == set(metadata["scopes_supported"])
            nav = await http.get(discovery["authorization_endpoint"], params=params)
            assert nav.status_code == 302
            assert nav.headers["location"].startswith(
                owner_access.WEB_ORIGIN + "/dashboard/settings?tab=connections#"
            )
            review = await http.post(
                MANAGE + "/review",
                headers=actor,
                json={
                    "workspace_id": p.studio,
                    "request": dict(
                        parse_qsl(urlsplit(nav.headers["location"]).fragment)
                    ),
                },
            )
            assert review.status_code == 200
            selected = review.json()
            assert (
                selected["client_id"] == name
                and selected["redirect_uri"] == params["redirect_uri"]
            )
            decision = await http.post(
                MANAGE + "/decision",
                headers=actor,
                json={
                    "workspace_id": p.studio,
                    "connection_ref": selected["connection_ref"],
                    "state": params["state"],
                    "decision": "allow",
                },
            )
            form = exchange_form(params, verifier, decision.json())
            other = next(
                c for c in clients.values() if c.audience == "mcp" and c != client
            )
            for wrong in (
                {"client_id": other.client_id},
                {"redirect_uri": authorization(other)[0]["redirect_uri"]},
                {"resource": profile.origin + "/owner"},
            ):
                assert (
                    await http.post(discovery["token_endpoint"], data=form | wrong)
                ).status_code == 400
            response = await http.post(discovery["token_endpoint"], data=form)
            assert response.status_code == 200
            old = response.json()
            result = await http.post(
                client.resource,
                headers={"Authorization": "Bearer " + old["access_token"]},
                json=initialize,
            )
            assert result.json()["result"]["protocolVersion"] == VERSION
            tools = (await api_read(web, client, old, "tools/list")).json()["result"][
                "tools"
            ]
            assert [t["name"] for t in tools] == ["workspace_status", "planned_stories"]
            assert all(
                t["inputSchema"]["properties"]["workspace"]["const"]
                == old["workspace_ref"]
                for t in tools
            )
            refreshed = await http.post(
                discovery["token_endpoint"], data=refresh_form(client, old)
            )
            assert refreshed.status_code == 200
            assert (await api_read(web, client, old)).status_code == 401
            receipts[name] = (selected["connection_ref"], refreshed.json())
        api = PostgresAccess(
            store.engine, clients=profile.read_clients, enrollment=enrollment
        )
        issuer = Issuer(api, profile)
        cli = clients[vocabulary.OWNER_CLI_CLIENT_ID]
        for who in (p.actor, p.peer):
            ref, form = await approved_code(issuer, who, p.gallery, cli)
            pair = await issuer.exchange(form)
            if who == p.actor:
                receipts[cli.client_id] = (ref, pair)
            else:
                peer = pair
        assert len({pair["workspace_ref"] for _, pair in receipts.values()}) == 3
        assert (await api_read(web, cli, receipts[retire][1])).status_code == 401
        for name, (_, pair) in receipts.items():
            assert (await api_read(web, clients[name], pair)).status_code == 200
        response = await http.post(
            MANAGE + "/revoke",
            headers=actor,
            json={"workspace_id": p.studio, "connection_ref": receipts[retire][0]},
        )
        assert response.status_code == 200
        for name, (_, pair) in receipts.items():
            assert (await api_read(web, clients[name], pair)).status_code == (
                401 if name == retire else 200
            )
        stop = {"operation_id": stop_id()}
        await http.post(MANAGE + "/stop", headers=actor, json=stop)
        for name, (_, pair) in receipts.items():
            assert (await api_read(web, clients[name], pair)).status_code == 401
        with cluster.admin.begin() as conn:
            conn.execute(text("SET LOCAL app.actor_kind='migration'"))
            conn.execute(
                text("DELETE FROM workspace_members WHERE user_id=:u"),
                {"u": p.actor.user_id},
            )
        assert (await http.get(MANAGE + "/profile", headers=actor)).json()[
            "clients"
        ] == []
        receipt = await http.post(MANAGE + "/stop-status", headers=actor, json=stop)
        assert receipt.json()["operation_id"] == stop["operation_id"]
        assert (await api_read(web, cli, peer)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("web", ["storydump-codex"], indirect=True)
@pytest.mark.parametrize("channel", ["mcp", "cli", "token"])
@pytest.mark.parametrize("late", [False, True], ids=["in-time", "late"])
async def test_stalled_server_send_crosses_cutoff(web, monkeypatch, channel, late):
    profile, p = web.profile, web.p
    store = PostgresAccess(
        web.store.engine, clients=profile.read_clients, enrollment=profile.enrollment
    )
    issuer = Issuer(store, profile)
    client = web.mcp if channel == "mcp" else web.cli
    ref, form = await approved_code(issuer, p.actor, p.studio, client)
    if channel != "token":
        pair = await issuer.exchange(form)
    monkeypatch.setattr(owner_release, "selection", lambda _: profile.enrollment)
    app = create_app(engine=store.engine, env=PRODUCTION)
    check = PostgresAccess.check_window

    async def check_with_cutoff(access, *args, **kwargs):
        """The cutoff counts from the check itself. The reply carries the
        deadline of the last one, so only its own send can cross it."""
        cutoff = datetime.now(timezone.utc) + timedelta(milliseconds=400)
        access.enrollment = replace(
            profile.enrollment,
            issue_until=cutoff,
            read_until=profile.enrollment.read_until if channel == "token" else cutoff,
        )
        return await check(access, *args, **kwargs)

    monkeypatch.setattr(PostgresAccess, "check_window", check_with_cutoff)
    stalled = released = False

    # Exercise the actual outermost server send, past every response middleware.
    async def transport(scope, receive, send):
        async def blocked(message):
            nonlocal stalled, released
            if message["type"] == "http.response.start":
                assert message["status"] == 200
            if message["type"] == "http.response.body" and message.get("body"):
                stalled = True
                await asyncio.sleep(0.45 if late else 0)
                released = True
            await send(message)

        await app(scope, receive, blocked)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=transport, client=("192.0.2.55", 32100)),
        base_url=profile.origin,
    ) as http:
        try:
            if channel == "token":
                reply = await http.post("/oauth/token", data=form)
            else:
                reply = await api_read(SimpleNamespace(http=http), client, pair)
        except TimeoutError:
            reply = None
    status = await store.describe(p.actor, p.studio, ref)
    assert stalled and released is not late
    if not late:
        assert reply.status_code == 200
    # Only a read that left in time marks the connection as read.
    assert (status["last_read_at"] is None) is (late or channel == "token")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["issuance", "delivery"])
async def test_enrollment_closes_during_lock_wait(access, cluster, mode):
    store, p = access
    enrollment = release(p, "storydump-codex")
    profile = IssuerProfile.hosted(enrollment)
    configured = PostgresAccess(
        store.engine, clients=profile.read_clients, enrollment=enrollment
    )
    issuer = Issuer(configured, profile)
    client = next(c for c in profile.read_clients if c.client_id == "storydump-codex")
    ref, form = await approved_code(issuer, p.actor, p.gallery, client)
    if mode == "delivery":
        pair = await issuer.exchange(form)
        grant = await configured.resolve(pair["access_token"], "mcp", client.resource)
        assert grant
    with cluster.admin.begin() as blocker:
        deadline = blocker.scalar(
            text(
                "SELECT clock_timestamp()+interval '350 milliseconds' FROM owner_read_connections WHERE id=:id FOR UPDATE"
            ),
            {"id": ref},
        )
        cut = replace(
            enrollment,
            issue_until=deadline,
            read_until=deadline if mode == "delivery" else enrollment.read_until,
        )
        limited = PostgresAccess(
            store.engine, clients=profile.read_clients, enrollment=cut
        )
        if mode == "issuance":
            task = asyncio.create_task(
                Issuer(limited, replace(profile, enrollment=cut)).exchange(form)
            )
        else:
            task = asyncio.create_task(limited.finish(grant, "workspace_status", "ok"))
        await wait_for_blocked_ingress(cluster.admin)
        while blocker.scalar(text("SELECT clock_timestamp()")) < deadline:
            await asyncio.sleep(0.02)
    if mode == "issuance":
        with pytest.raises(OAuthError, match="invalid_grant"):
            await task
    else:
        assert not await task
    with cluster.admin.connect() as db:
        assert db.scalar(
            text("SELECT generation FROM owner_read_connections WHERE id=:id"),
            {"id": ref},
        ) == int(mode == "delivery")
        assert not db.scalar(
            text("SELECT count(*) FROM owner_read_calls WHERE connection_id=:id"),
            {"id": ref},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("issuance", [True, False])
async def test_enrollment_withholds_after_slow_commit(access, monkeypatch, issuance):
    store, p = access
    enrollment = release(p, "storydump-codex")
    profile = IssuerProfile.hosted(enrollment)
    prepared = PostgresAccess(
        store.engine, clients=profile.read_clients, enrollment=enrollment
    )
    client = next(c for c in profile.read_clients if c.client_id == "storydump-codex")
    _, form = await approved_code(Issuer(prepared, profile), p.actor, p.gallery, client)
    if not issuance:
        pair = await Issuer(prepared, profile).exchange(form)
        grant = await prepared.resolve(pair["access_token"], "mcp", client.resource)
        assert grant
    # The transaction succeeded, but proof of commit reached the process late.
    cutoff = datetime.now(timezone.utc) + timedelta(milliseconds=350)
    selected = replace(
        enrollment,
        issue_until=cutoff,
        read_until=enrollment.read_until if issuance else cutoff,
    )
    access = PostgresAccess(
        store.engine, clients=profile.read_clients, enrollment=selected
    )
    original = access._tenant
    committed = False

    @asynccontextmanager
    async def delayed(*args, **kwargs):
        nonlocal committed
        async with original(*args, **kwargs) as tx:
            yield tx
        committed = True
        await asyncio.sleep(0.37)

    monkeypatch.setattr(access, "_tenant", delayed)
    if issuance:
        with pytest.raises(OAuthError, match="server_error") as late:
            await Issuer(access, replace(profile, enrollment=selected)).exchange(form)
        assert late.value.status == 500
    else:
        assert not await access.finish(grant, "workspace_status", "ok")
        status = await prepared.describe(p.actor, p.gallery, grant.ref)
        assert status["first_read_at"] is None and status["last_read_at"] is None
        assert status["state"] == "unverified"
        async with prepared.tenant(grant) as tx:
            assert (
                await tx.scalar(text("SELECT count(*) FROM public.owner_read_calls"))
                == 1
            )
    assert committed


# Personal token withdrawal uses the same isolated login and ASGI composition.
PERSONAL_TOKENS = "/api/v1/me/tokens"
EVERYWHERE = "/auth/signout?everywhere=true"


@pytest.fixture
def token_web(web, cluster):
    # Each access fixture owns fresh users and workspaces. Restore the module's
    # no-service-tokens invariant without touching any other test's subjects.
    try:
        yield web
    finally:
        with cluster.admin.begin() as db:
            db.execute(
                text(
                    "DELETE FROM service_tokens WHERE user_id IN (:actor,:peer)"
                    " OR workspace_id=:ws"
                ),
                {
                    "actor": web.p.actor.user_id,
                    "peer": web.p.peer.user_id,
                    "ws": web.p.studio,
                },
            )


async def personal_token(web, role="readonly", *, peer=False):
    response = await web.http.post(
        PERSONAL_TOKENS,
        headers=web.peer if peer else web.actor,
        json={"name": "fixture", "role": role},
    )
    assert response.status_code == 201
    return response.json()


async def token_status(web, token):
    reply = await web.http.get(
        "/api/v1/me/principal", headers={"Authorization": "Bearer " + token["secret"]}
    )
    return reply.status_code


@pytest.mark.asyncio
async def test_personal_signout_subjects_and_counts(token_web, cluster):
    web = token_web
    p = web.p
    owner_token = await personal_token(web, "operator")
    read_token = await personal_token(web)
    live = (owner_token, read_token, await personal_token(web))
    peer_token = await personal_token(web, peer=True)
    expired = await personal_token(web)
    revoked = await personal_token(web)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "UPDATE workspace_members SET role='admin' WHERE workspace_id=:ws AND user_id=:u"
            ),
            {"ws": p.studio, "u": p.actor.user_id},
        )
        db.execute(
            text("UPDATE service_tokens SET expires_at=NULL WHERE id=:id"),
            {"id": read_token["id"]},
        )
        db.execute(
            text("UPDATE service_tokens SET expires_at=clock_timestamp() WHERE id=:id"),
            {"id": expired["id"]},
        )
        first = db.scalar(
            text(
                "UPDATE service_tokens SET revoked_at=clock_timestamp() WHERE id=:id RETURNING revoked_at"
            ),
            {"id": revoked["id"]},
        )
    workspace = await web.http.post(
        f"/api/v1/workspaces/{p.studio}/tokens",
        headers=web.actor,
        json={"name": "fixture", "role": "operator"},
    )
    assert workspace.status_code == 201 and workspace.json()["role"] == "readonly"
    await web.store.stop(p.actor)
    # Signing out just one browser preserves personal tokens as well.
    async with web.store.engine.begin() as tx:
        other = await sessions.issue(tx, user_id=p.actor.user_id)
    single = await web.http.post(
        "/auth/signout", headers={"Authorization": "Bearer " + other}
    )
    assert single.json() == {"signed_out": True}
    for token in live:
        assert await token_status(web, token) == 200
    # Both sliding and absolute expiry end a session before the receipt.
    with cluster.admin.begin() as db:
        for created, ends in (("1 hour", "-1 second"), ("366 days", "1 day")):
            db.execute(
                text(
                    "INSERT INTO session_tokens(user_id,token_hash,created_at,expires_at) "
                    "VALUES (:u,:h,clock_timestamp()-CAST(CAST(:age AS text) AS interval),clock_timestamp()+CAST(CAST(:life AS text) AS interval))"
                ),
                {
                    "u": p.actor.user_id,
                    "h": sessions.session_hash(uuid4().hex),
                    "age": created,
                    "life": ends,
                },
            )
    for count, removed in ((2, 3), (0, 0)):
        answer = await web.http.post(EVERYWHERE, headers=web.actor)
        assert answer.status_code == 200
        assert answer.json() == {
            "signed_out": True,
            "revoked": count,
            "revoked_tokens": removed,
        }
    for token in live:
        assert await token_status(web, token) == 401
        with pytest.raises(TenantResolutionError) as failure:
            async with web.store.engine.begin() as tx:
                await service_tokens.resolve(
                    tx, token_hash=service_tokens.token_hash(token["secret"])
                )
        assert failure.value.reason == "revoked_token"
    for token in (peer_token, workspace.json()):
        assert await token_status(web, token) == 200
    with cluster.admin.connect() as db:
        when = text("SELECT revoked_at FROM service_tokens WHERE id=:id")
        assert db.scalar(when, {"id": expired["id"]}) is None
        assert db.scalar(when, {"id": revoked["id"]}) == first


@pytest.mark.asyncio
async def test_personal_operator_age_is_since_signin(token_web, cluster):
    web = token_web
    assert vocabulary.RECENT_SIGNIN_MINUTES == 10
    for age in (590, 600):
        with cluster.admin.begin() as db:
            db.execute(
                text(
                    "UPDATE session_tokens SET created_at=clock_timestamp()-make_interval(secs=>:age),"
                    " last_seen_at=NULL WHERE user_id=:u"
                ),
                {"age": age, "u": web.p.actor.user_id},
            )
        # The resolver refreshes last_seen_at. Neither that nor a claimed
        # subject/session/timestamp changes the operator recency check.
        reply = await web.http.post(
            PERSONAL_TOKENS,
            headers=web.actor,
            json={
                "name": "fixture",
                "role": "operator",
                "user_id": web.p.peer.user_id,
                "session_id": web.p.peer.id,
                "created_at": "2099-01-01T00:00:00Z",
            },
        )
        if age < 600:
            assert reply.status_code == 201
        else:
            assert reply.status_code == 403
            assert reply.json()["reason"] == "recent_signin_required"
    await personal_token(web)
    answer = await web.http.post(EVERYWHERE, headers=web.actor)
    assert answer.json() == {"signed_out": True, "revoked": 2, "revoked_tokens": 2}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disabled", "revoked", "sliding", "absolute"])
async def test_personal_mint_rechecks_after_resolution(
    token_web, cluster, monkeypatch, change
):
    web = token_web
    existing = await personal_token(web)
    actor = web.p.actor
    original = connections.lock_personal_mint

    async def after_resolution(tx, resolved, *, role):
        assert resolved.user_id == actor.user_id
        statement = {
            "disabled": "UPDATE users SET state='disabled' WHERE id=:id",
            "revoked": "UPDATE session_tokens SET revoked_at=clock_timestamp() WHERE id=:id",
            "sliding": "UPDATE session_tokens SET expires_at=clock_timestamp() WHERE id=:id",
            "absolute": "UPDATE session_tokens SET created_at=clock_timestamp()-interval '1 year' WHERE id=:id",
        }[change]
        with cluster.admin.begin() as db:
            db.execute(
                text(statement),
                {"id": actor.user_id if change == "disabled" else resolved.id},
            )
        await original(tx, resolved, role=role)

    monkeypatch.setattr(connections, "lock_personal_mint", after_resolution)
    reply = await web.http.post(
        PERSONAL_TOKENS, headers=web.actor, json={"name": "fixture", "role": "readonly"}
    )
    assert reply.status_code == 401
    stale = await web.http.post(EVERYWHERE, headers=web.actor)
    assert stale.json() == {"signed_out": True, "revoked": 0, "revoked_tokens": 0}
    with cluster.admin.connect() as db:
        assert db.scalar(
            text("SELECT revoked_at IS NULL FROM session_tokens WHERE id=:id"),
            {"id": actor.id},
        )
        assert db.execute(
            text("SELECT id::text,revoked_at FROM service_tokens WHERE user_id=:u"),
            {"u": actor.user_id},
        ).all() == [(existing["id"], None)]


async def mint_in(tx, actor):
    await connections.lock_personal_mint(tx, actor, role="readonly")
    value, _ = await service_tokens.mint(
        tx, user_id=actor.user_id, role="readonly", name="fixture"
    )
    return {"secret": value}


async def withdraw(store, digest):
    async with store.engine.begin() as tx:
        return await connections.sign_out_counts(tx, token_hash=digest)


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["mint", "signout"])
async def test_personal_mint_on_old_session_serializes(token_web, cluster, first):
    web = token_web
    store = web.store
    actor, digest = await fresh_session(store, web.p.actor)

    async def late_mint():
        with pytest.raises(TenantResolutionError):
            async with store.engine.begin() as tx:
                await mint_in(tx, actor)

    async with asyncio.TaskGroup() as tasks:
        async with store.engine.begin() as tx:
            if first == "mint":
                token = await mint_in(tx, actor)
                signout = tasks.create_task(withdraw(store, digest))
            else:
                counts = await connections.sign_out_counts(tx, token_hash=digest)
                tasks.create_task(late_mint())
            await wait_for_blocked_ingress(cluster.admin)
    if first == "mint":
        assert signout.result() == connections.SignOutCounts(3, 1)
        assert await token_status(web, token) == 401
    else:
        assert counts == connections.SignOutCounts(3, 0)


@pytest.mark.asyncio
async def test_personal_mint_on_fresh_session_orders_at_epoch(
    token_web, cluster, monkeypatch
):
    web = token_web
    store = web.store
    _, digest = await fresh_session(store, web.p.actor)
    # Give the actor an existing epoch. The first mint will hold a shared
    # lock, not an uncommitted INSERT that conflicts with ensure_person.
    await store.begin_setup(web.p.actor, web.p.studio, CLI, SCOPES)
    sessions_done, may_advance = asyncio.Event(), asyncio.Event()
    tokens_done, may_commit = asyncio.Event(), asyncio.Event()
    advance = connections._advance_epoch
    sweep = service_tokens.revoke_all_for_user

    async def before_epoch(tx, user_id):
        sessions_done.set()
        await may_advance.wait()
        await advance(tx, user_id)

    async def after_sweep(tx, *, user_id):
        removed = await sweep(tx, user_id=user_id)
        tokens_done.set()
        await may_commit.wait()
        return removed

    async def later(actor):
        async with store.engine.begin() as tx:
            return await mint_in(tx, actor)

    monkeypatch.setattr(connections, "_advance_epoch", before_epoch)
    monkeypatch.setattr(service_tokens, "revoke_all_for_user", after_sweep)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        signout = tasks.create_task(withdraw(store, digest))
        await sessions_done.wait()
        fresh, _ = await fresh_session(store, web.p.actor)
        async with store.engine.begin() as tx:
            before = await mint_in(tx, fresh)
            may_advance.set()
            await wait_for_blocked_ingress(cluster.admin)
        await tokens_done.wait()
        after = tasks.create_task(later(fresh))
        await wait_for_blocked_ingress(cluster.admin)
        may_commit.set()
    assert signout.result() == connections.SignOutCounts(3, 1)
    assert await token_status(web, before) == 401
    assert await token_status(web, after.result()) == 200
    assert await withdraw(store, digest) == connections.SignOutCounts()
    assert await token_status(web, after.result()) == 200


@pytest.mark.asyncio
async def test_personal_signout_rolls_back_all_withdrawals(
    token_web, cluster, monkeypatch
):
    web = token_web
    store, p = web.store, web.p
    actor, digest = await fresh_session(store, p.actor)
    grant, value = await connect(store, actor, p.studio)
    token = await personal_token(web)
    link = uuid4().hex
    with cluster.admin.begin() as db:
        db.execute(
            text(
                "INSERT INTO oauth_states(state,user_id,provider,purpose,expires_at)"
                " VALUES (:state,:u,'telegram','link',clock_timestamp()+interval '10 minutes')"
            ),
            {"state": link, "u": actor.user_id},
        )
    sweep = service_tokens.revoke_all_for_user

    async def fail_after_sweep(tx, *, user_id):
        assert await sweep(tx, user_id=user_id) == 1
        raise RuntimeError("fixture rollback")

    monkeypatch.setattr(service_tokens, "revoke_all_for_user", fail_after_sweep)
    with pytest.raises(RuntimeError, match="fixture rollback"):
        await withdraw(store, digest)
    assert await token_status(web, token) == 200
    assert (await request(store, grant, value)).status_code == 200
    with cluster.admin.connect() as db:
        assert db.scalar(
            text("SELECT consumed_at IS NULL FROM oauth_states WHERE state=:s"),
            {"s": link},
        )
        assert (
            db.scalar(
                text("SELECT epoch FROM owner_read_people WHERE user_id=:u"),
                {"u": actor.user_id},
            )
            == grant.epoch
        )
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM session_tokens WHERE user_id=:u AND revoked_at IS NULL"
                ),
                {"u": actor.user_id},
            )
            == 3
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["operator", "readonly"])
async def test_personal_mint_rechecks_wall_time_after_epoch_wait(
    token_web, cluster, role
):
    web, store = token_web, token_web.store
    actor = web.p.actor
    await store.begin_setup(actor, web.p.studio, CLI, SCOPES)
    expected = RecentSigninRequired if role == "operator" else TenantResolutionError

    async def attempt(tx):
        with pytest.raises(expected):
            await connections.lock_personal_mint(tx, actor, role=role)

    async with store.engine.begin() as tx:
        # Anchor transaction time before both deadlines. Wall time must be
        # sampled after the blocked epoch lock, even for an otherwise live session.
        await tx.scalar(text("SELECT now()"))
        with cluster.admin.begin() as db:
            deadline = db.scalar(
                text(
                    "UPDATE session_tokens SET"
                    " expires_at=clock_timestamp()+interval '150 milliseconds'"
                    " WHERE id=:id RETURNING expires_at"
                )
                if role == "readonly"
                else text(
                    "UPDATE session_tokens SET"
                    " created_at=clock_timestamp()-interval '10 minutes'+interval '150 milliseconds'"
                    " WHERE id=:id RETURNING created_at+interval '10 minutes'"
                ),
                {"id": actor.id},
            )
        async with asyncio.TaskGroup() as tasks:
            with cluster.admin.begin() as db:
                db.execute(
                    text(
                        "SELECT epoch FROM owner_read_people WHERE user_id=:u FOR UPDATE"
                    ),
                    {"u": actor.user_id},
                )
                tasks.create_task(attempt(tx))
                await wait_for_blocked_ingress(cluster.admin)
                db.execute(
                    text("SELECT pg_sleep_until(:deadline)"), {"deadline": deadline}
                )


async def approve_mcp(web, consent, scopes):
    params, verifier = authorization(web.mcp)
    params["scope"] = " ".join(sorted(scopes))
    nav = web.http.build_request("GET", "/oauth/authorize", params=params)
    redirect = await consent(nav.url)
    form = exchange_form(params, verifier, {"redirect_uri": redirect})
    response = await web.http.post("/oauth/token", data=form)
    assert response.status_code == 200
    pair = response.json()
    assert pair["scope"] == params["scope"]
    return pair


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["ready"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio", "gallery"])
@pytest.mark.parametrize(
    "access_level,contract,count",
    [("planning-and-readiness", "sd4", 7), ("all-reads", "sd5", 9)],
)
async def test_independent_owner_approvals_and_read_parity(
    web, tmp_path, monkeypatch, alias, access_level, contract, count
):
    from storydump_cli.owner_catalog import INSPECTION_SCOPES, READINESS_SCOPES, TOOLS

    scopes = INSPECTION_SCOPES if contract == "sd5" else READINESS_SCOPES
    specs = [tool for tool in TOOLS if tool["scope"] in scopes]

    ws = getattr(web.p, alias)
    query = {"workspace_id": ws}
    profile = await web.http.get(MANAGE + "/profile", headers=web.actor, params=query)
    assert profile.json()["contract"] == "sd6"
    assert profile.json()["contracts"] == ["sd3", "sd4", "sd5", "sd6"]
    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    old = ("--workspace", alias)
    await invoke("connect", "--alias", alias)
    previous = await approve_mcp(web, consent, SCOPES)
    assert {r["contract"] for r in receipts.values()} == {"sd3"}
    old_refs = {r["connection_ref"] for r in receipts.values()}

    new_alias = alias + "-ready"
    current = ("--workspace", new_alias)
    linked = await invoke("connect", "--alias", new_alias, "--access", access_level)
    assert receipts["cli"]["contract"] == contract
    assert len((await invoke("list", *old))["data"]["tools"]) == 4
    denied = await invoke("source_summary", *old, expected=64)
    assert denied["error"]["reason"] == "unknown_command"
    assert (await api_read(web, web.mcp, previous, "source_summary")).json()["error"][
        "data"
    ] == denied
    renewed = await web.http.post("/oauth/token", data=refresh_form(web.mcp, previous))
    assert renewed.status_code == 200
    previous = renewed.json()
    assert set(previous["scope"].split()) == SCOPES

    pair = await approve_mcp(web, consent, scopes)
    assert {r["contract"] for r in receipts.values()} == {contract}
    assert len(old_refs | {r["connection_ref"] for r in receipts.values()}) == 4
    listing = (await invoke("list", *current))["data"]["tools"]
    response = await api_read(web, web.mcp, pair, "tools/list")
    assert 16384 < len(response.content) <= 32768
    discovered = response.json()["result"]["tools"]
    assert linked["data"]["workspace_ref"] != pair["workspace_ref"]
    for catalog, ref in (
        (listing, linked["data"]["workspace_ref"]),
        (discovered, pair["workspace_ref"]),
    ):
        for tool in catalog:
            assert tool["inputSchema"]["properties"]["workspace"].pop("const") == ref
    assert listing == discovered
    assert len(discovered) == len(specs) == count
    results = {}
    for spec, tool in zip(specs, discovered, strict=True):
        name = spec["name"]
        meta = tool["_meta"]["storydump.app/contract"]
        assert spec == {
            key: tool[key] for key in ("name", "inputSchema", "description")
        } | {"scope": meta["scope"]}
        if spec["scope"] not in SCOPES:
            assert meta["minimumRole"] == "owner"
        printed = await invoke(name, *current)
        assert len(json.dumps(printed).encode()) <= 4096
        assert "fixture" not in json.dumps(printed) and ws not in json.dumps(printed)
        result = (await api_read(web, web.mcp, pair, name)).json()["result"]
        assert not result["isError"]
        assert (
            printed
            == result["structuredContent"]
            == json.loads(result["content"][0]["text"])
        )
        results[name] = printed["data"]

    if contract == "sd5":
        settings = results["workspace_settings"]
        assert settings["paused"] == (alias == "gallery")
        assert settings["approval_ttl_minutes"]["inherited"] is True
        assert results["story_history"] == {
            "stories": [],
            "next_offset": None,
            "truncated": False,
        }
    else:
        for name in ("workspace_settings", "story_history"):
            denied = await invoke(name, *current, expected=64)
            assert (await api_read(web, web.mcp, pair, name)).json()["error"][
                "data"
            ] == denied

    setup = results["workspace_readiness"]
    accounts, sources = results["account_summary"], results["source_summary"]
    assert sources["observed_posts"] is None
    assert accounts["unknown"] == setup["unknown"] == 0
    if alias == "studio":
        assert (
            accounts["total"] == 2
            and accounts["connected"] == accounts["needs_connection"] == 1
        )
        assert sources["total"] == 2 and sources["enabled"] == sources["off"] == 1
        assert sources["unobserved"] == sources["unavailable"] == 1
        assert (
            setup["state"] == "partial" and setup["ready"] == setup["incomplete"] == 1
        )
        assert setup["remedies"] == ["Connect an Instagram account."]
    else:
        assert accounts["total"] == sources["total"] == 0
        assert setup["state"] == "empty" and setup["active"] == 0
    assert results["workspace_status"] == {
        "dry_run": True,
        "paused": alias == "gallery",
    }
    assert "dry_run" not in setup and "paused" not in setup

    revoke = {**query, "connection_ref": receipts["cli"]["connection_ref"]}
    assert (
        await web.http.post(MANAGE + "/revoke", headers=web.actor, json=revoke)
    ).status_code == 200
    await invoke("account_summary", *current, expected=3)
    assert (await api_read(web, web.mcp, pair, "account_summary")).status_code == 200
    assert (
        await api_read(web, web.mcp, previous, "planned_reviews")
    ).status_code == 200
    await invoke("planning_calendar", *old)


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
@pytest.mark.parametrize(
    "contract,scope,tool",
    [
        ("sd4", "workspace:readiness", "workspace_readiness"),
        ("sd5", "stories:history", "story_history"),
    ],
)
async def test_owner_review_narrowing_and_handoff(
    web, tmp_path, monkeypatch, alias, cluster, contract, scope, tool
):
    from storydump_cli.owner_catalog import READINESS_SCOPES, INSPECTION_SCOPES

    scopes = INSPECTION_SCOPES if contract == "sd5" else READINESS_SCOPES

    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    await invoke("connect", "--alias", alias)
    old = await approve_mcp(web, consent, SCOPES)
    query = {"workspace_id": web.p.studio}

    async def review(*, workspace=web.p.studio):
        params, _ = authorization(web.mcp)
        params["scope"] = scope
        reply = await web.http.post(
            MANAGE + "/review",
            headers=web.actor,
            json={"workspace_id": workspace, "request": params},
        )
        return reply, params["state"]

    async def decide(response, state, decision):
        return await web.http.post(
            MANAGE + "/decision",
            headers=web.actor,
            json={
                **query,
                "connection_ref": response.json()["connection_ref"],
                "state": state,
                "decision": decision,
            },
        )

    # Same actor owns a second workspace outside the selected pair.
    assert (await review(workspace=web.p.gallery))[0].status_code == 404
    pending, state = await review()
    assert pending.json()["contract"] == contract
    denied = await decide(pending, state, "deny")
    assert "error=access_denied" in denied.json()["redirect_uri"]
    abandoned, pending_state = await review()
    assert (await api_read(web, web.mcp, old, "planning_calendar")).status_code == 200
    await invoke("workspace_status", "--workspace", alias)
    only = await approve_mcp(web, consent, {scope})
    listing = (await api_read(web, web.mcp, only, "tools/list")).json()["result"][
        "tools"
    ]
    assert [t["name"] for t in listing] == (
        ["account_summary", "source_summary", "workspace_readiness"]
        if contract == "sd4"
        else [tool]
    )
    for op in ("workspace_status", "planning_calendar"):
        assert (await api_read(web, web.mcp, only, op)).status_code == 403

    full = await approve_mcp(web, consent, scopes)
    narrowed_ref = receipts["mcp"]["connection_ref"]

    async def refresh(pair, **extra):
        return await web.http.post(
            "/oauth/token", data=refresh_form(web.mcp, pair) | extra
        )

    narrow = (await refresh(full, scope="stories:planned")).json()
    assert narrow["scope"] == "stories:planned"
    assert (await refresh(narrow, scope=scope)).json() == {"error": "invalid_scope"}
    assert (await refresh(old, scope=scope)).json() == {"error": "invalid_scope"}
    narrow = (await refresh(narrow)).json()
    assert narrow["scope"] == "stories:planned"
    narrowed_tools = (await api_read(web, web.mcp, narrow, "tools/list")).json()[
        "result"
    ]["tools"]
    assert [t["name"] for t in narrowed_tools] == [
        "planned_stories",
        "planning_calendar",
        "planned_reviews",
    ]
    if contract == "sd5":
        for operation in ("workspace_settings", "story_history"):
            assert (await api_read(web, web.mcp, narrow, operation)).status_code == 403
    assert (await api_read(web, web.mcp, narrow, "account_summary")).status_code == 403
    assert (await api_read(web, web.mcp, narrow, "planned_reviews")).status_code == 200
    current = await approve_mcp(web, consent, scopes)
    current_ref = receipts["mcp"]["connection_ref"]
    current = (await refresh(current)).json()
    assert set(current["scope"].split()) == scopes
    params, verifier = authorization(web.mcp)
    params["scope"] = scope
    url = web.http.build_request("GET", "/oauth/authorize", params=params).url
    code = exchange_form(params, verifier, {"redirect_uri": await consent(url)})

    # Change the fictional seat after the read, before the adapter can release it.
    original = PostgresAccess.finish

    async def demote(self, grant, operation, outcome):
        assert operation == tool and outcome == "ok"
        with cluster.admin.begin() as conn:
            conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
            for user, role in (
                (web.p.actor.user_id, "member"),
                (web.p.peer.user_id, "owner"),
            ):
                conn.execute(
                    text(
                        "UPDATE workspace_members SET role=:role WHERE workspace_id=:ws AND user_id=:user"
                    ),
                    {"role": role, "ws": web.p.studio, "user": user},
                )
        return await original(self, grant, operation, outcome)

    with monkeypatch.context() as patch:
        patch.setattr(PostgresAccess, "finish", demote)
        lost = await api_read(web, web.mcp, current, tool)
        assert (
            lost.status_code in (401, 404)
            and "remedies" not in lost.text
            and "stories" not in lost.text
        )
    assert (await api_read(web, web.mcp, current, "tools/list")).status_code == 401
    assert (
        await api_read(web, web.mcp, current, "workspace_status")
    ).status_code == 401
    assert (await refresh(current)).json() == {"error": "invalid_grant"}
    assert (await web.http.post("/oauth/token", data=code)).json() == {
        "error": "invalid_grant"
    }
    assert (await decide(abandoned, pending_state, "allow")).status_code == 403
    assert (await review())[0].status_code == 403
    assert (
        await web.http.get(MANAGE + "/profile", headers=web.actor, params=query)
    ).json()["contract"] == "sd3"
    assert (await api_read(web, web.mcp, old, "planned_reviews")).status_code == 200
    assert (await api_read(web, web.mcp, narrow, "planned_reviews")).status_code == (
        200 if contract == "sd4" else 401
    )
    await invoke("workspace_status", "--workspace", alias)
    history = (await web.http.get(MANAGE, headers=web.actor, params=query)).json()[
        "connections"
    ]
    indexed = {row["connection_ref"]: row for row in history}
    assert indexed[current_ref]["state"] == "blocked"
    assert indexed[narrowed_ref]["contract"] == contract and indexed[narrowed_ref][
        "scopes"
    ] == ["stories:planned"]
    revoke = await web.http.post(
        MANAGE + "/revoke",
        headers=web.actor,
        json={**query, "connection_ref": current_ref},
    )
    assert revoke.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
@pytest.mark.parametrize(
    "level,contract,name",
    [
        ("planning-and-readiness", "sd4", "source_summary"),
        ("history", "sd5", "story_history"),
    ],
)
async def test_slow_snapshot_is_released_without_verification(
    web, tmp_path, monkeypatch, alias, level, contract, name
):
    from src.api.routes import owner_reads as adapter_reads
    from src.services.target import owner_reads as reads

    invoke, consent, _ = installed_clients(web, tmp_path, monkeypatch, alias)
    _, operations = reads.catalog_for_contract(contract)
    op = operations[name]
    await invoke("connect", "--alias", alias, "--access", level)
    pair = await approve_mcp(web, consent, {op.scope})
    cancelled = []

    async def delayed(tx, workspace, args):
        assert await tx.scalar(text("SHOW transaction_read_only")) == "on"
        assert await tx.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        try:
            await tx.execute(text("SELECT pg_sleep(5)"))
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    monkeypatch.setitem(operations, op.name, replace(op, read=delayed))
    monkeypatch.setattr(adapter_reads, "READINESS_SECONDS", 0.25)
    printed = await invoke(op.name, "--workspace", alias, expected=4)
    failed = (await api_read(web, web.mcp, pair, op.name)).json()["result"]
    assert printed == reads.failure("api_unreachable", op.name)
    assert failed["isError"] and failed["structuredContent"] == printed
    assert cancelled == [True, True]
    assert web.store.engine.pool.checkedout() == 0
    history = await web.http.get(
        MANAGE, headers=web.actor, params={"workspace_id": web.p.studio}
    )
    assert [row["state"] for row in history.json()["connections"]] == [
        "unverified",
        "unverified",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
@pytest.mark.parametrize(
    "version,scope", [("sd4", "workspace:readiness"), ("sd5", "stories:history")]
)
async def test_pin_failure_keeps_planning_and_mixed_history_withdrawal(
    web, tmp_path, monkeypatch, alias, version, scope
):
    _, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    plan = await approve_mcp(web, consent, SCOPES)
    other = await approve_mcp(
        web,
        consent,
        {"workspace:readiness" if version == "sd5" else "workspace:settings"},
    )
    upgrade = await approve_mcp(web, consent, {scope})
    ref = receipts["mcp"]["connection_ref"]
    query = {"workspace_id": web.p.studio}
    monkeypatch.setitem(owner_release._CONTRACTS, version, "0" * 64)
    app = create_app(engine=web.store.engine, env=web.env)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=web.profile.origin
    ) as http:
        restarted = SimpleNamespace(http=http)
        assert (
            await api_read(restarted, web.mcp, upgrade, "tools/list")
        ).status_code == 401
        assert (
            await api_read(restarted, web.mcp, plan, "planning_calendar")
        ).status_code == 200
        assert (
            await http.post("/oauth/token", data=refresh_form(web.mcp, upgrade))
        ).json() == {"error": "invalid_grant"}
        operation = "workspace_readiness" if version == "sd5" else "workspace_settings"
        assert (await api_read(restarted, web.mcp, other, operation)).status_code == 200
        history = (await http.get(MANAGE, params=query, headers=web.actor)).json()[
            "connections"
        ]
        assert {r["contract"]: r["state"] for r in history} == {
            "sd3": "verified",
            version: "blocked",
            ("sd4" if version == "sd5" else "sd5"): "verified",
        }
        revoke = await http.post(
            MANAGE + "/revoke", json={**query, "connection_ref": ref}, headers=web.actor
        )
        assert revoke.status_code == 200
    assert (await api_read(web, web.mcp, upgrade, "tools/list")).status_code == 401
    assert (await api_read(web, web.mcp, plan, "planning_calendar")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["outcomes"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio", "gallery"])
async def test_individual_inspection_permissions_and_history_evidence(
    web, tmp_path, monkeypatch, alias
):
    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    for task, scope, op, refused in [
        ("settings", "workspace:settings", "workspace_settings", "story_history"),
        ("history", "stories:history", "story_history", "workspace_settings"),
    ]:
        name = alias + "-" + task
        await invoke("connect", "--alias", name, "--access", task)
        pair = await approve_mcp(web, consent, {scope})
        assert all(
            r["contract"] == "sd5" and r["scopes"] == [scope] for r in receipts.values()
        )
        options = ("--workspace", name)
        assert [
            t["name"] for t in (await invoke("list", *options))["data"]["tools"]
        ] == [op]
        assert [
            t["name"]
            for t in (await api_read(web, web.mcp, pair, "tools/list")).json()[
                "result"
            ]["tools"]
        ] == [op]
        denial = await api_read(web, web.mcp, pair, refused)
        assert denial.status_code == 403
        error = denial.json()["result"]
        printed = await invoke(refused, *options, expected=3)
        assert error["isError"] and printed["error"]["reason"] == "not_authorized"
        assert (
            printed
            == error["structuredContent"]
            == json.loads(error["content"][0]["text"])
        )
        assert (await api_read(web, web.cli, pair, op)).status_code == 401
        wrong = (
            await api_read(web, web.mcp, pair, op, workspace="ws_unrelated")
        ).json()["result"]
        assert (
            wrong["isError"]
            and wrong["structuredContent"]["error"]["reason"] == "not_found"
        )

        async def matching_page(offset):
            reply = await invoke(
                op, *options, *(("--offset", str(offset)) if offset else ())
            )
            args = {"offset": offset} if offset else {}
            other = (await api_read(web, web.mcp, pair, op, **args)).json()["result"][
                "structuredContent"
            ]
            links = []
            if task == "history":
                for cli_row, mcp_row in zip(
                    reply["data"]["stories"], other["data"]["stories"], strict=True
                ):
                    left, right = cli_row.pop("review_url"), mcp_row.pop("review_url")
                    assert left != right
                    links.append((left, right))
            assert reply == other
            return reply, links

        reply, links = await matching_page(0)
        if task == "history":
            rows = reply["data"]["stories"]
            if alias == "gallery":
                assert rows == []
                continue
            assert reply["data"]["next_offset"] == 5
            last, final_links = await matching_page(5)
            rows += last["data"]["stories"]
            links += final_links
            assert len(set(itertools.chain.from_iterable(links))) == 2 * len(rows)

            async def inspect(url, actor=web.actor, workspace=web.p.studio):
                base, ref = url.split("#")
                assert (
                    base == "https://storydump.app/dashboard/story-review"
                    and len(ref) == 64
                )
                return await web.http.post(
                    MANAGE + "/story-review",
                    headers=actor,
                    json={"workspace_id": workspace, "review_ref": ref},
                )

            cli_link, mcp_link = links[-1]
            for link in (cli_link, mcp_link):
                assert (await inspect(link)).json() == rows[-1] | {"review_url": link}
            assert (await inspect(cli_link, actor=web.peer)).status_code == 404
            assert (await inspect(cli_link, workspace=web.p.gallery)).status_code == 404
            assert (await inspect(cli_link[:-32] + mcp_link[-32:])).status_code == 404
            revoke = await web.http.post(
                MANAGE + "/revoke",
                headers=web.actor,
                json={
                    "workspace_id": web.p.studio,
                    "connection_ref": receipts["cli"]["connection_ref"],
                },
            )
            assert revoke.status_code == 200
            assert (await inspect(cli_link)).status_code == 404
            assert (await inspect(mcp_link)).status_code == 200
            assert [r["evidence"] for r in rows] == [
                "Pending",
                "Pending",
                "Dry run only",
                "No confirmed outcome",
                "API post reported by a member",
                "Instagram confirmation recorded",
            ]
            assert "fixture" not in json.dumps(rows) and "erased" not in json.dumps(
                rows
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
async def test_setup_omits_registration_missing_an_offered_scope(access):
    store, people = access
    selection = owner_release.selection(
        private_enrollment(people.actor.user_id, people.studio, "sd3")
    )
    clients = IssuerProfile.hosted(selection).read_clients
    cli = next(c for c in clients if c.audience == "cli")
    mcp = next(c for c in clients if c.audience == "mcp")
    clients[cli] = SCOPES
    restricted = PostgresAccess(store.engine, clients=clients, enrollment=selection)
    assert await restricted.eligible_clients(people.actor, people.studio) == (
        {mcp.client_id},
        ("sd3", "sd4", "sd5", "sd6"),
    )
    assert restricted.review_contract(cli, SCOPES) == "sd3"
    assert restricted.review_contract(cli, {"stories:history"}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias,chat", [("studio", True), ("gallery", False)])
async def test_reviewed_changes_across_both_installed_clients(
    web, tmp_path, monkeypatch, alias, chat
):
    from storydump_cli.owner_catalog import INSPECTION_SCOPES

    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    previous = await approve_mcp(web, consent, INSPECTION_SCOPES)
    scopes = INSPECTION_SCOPES | {
        "changes:review",
        "settings:change",
        "stories:reschedule",
    }
    config = ["--access", "manage", "--allow", "settings", "--allow", "reschedule"]
    if chat:
        config.extend(("--confirm-in", "chat"))
        scopes |= {"changes:confirm"}
    linked = await invoke("connect", "--alias", alias, *config)
    pair = await approve_mcp(web, consent, scopes)
    assert {r["contract"] for r in receipts.values()} == {"sd6"}
    assert linked["data"]["workspace_ref"] != pair["workspace_ref"]
    current = ("--workspace", alias)
    listed = (await invoke("list", *current))["data"]["tools"]
    response = await api_read(web, web.mcp, pair, "tools/list")
    assert 32768 < len(response.content) <= 65536
    advertised = response.json()["result"]["tools"]
    for catalog, ref in (
        (listed, linked["data"]["workspace_ref"]),
        (advertised, pair["workspace_ref"]),
    ):
        for tool in catalog:
            assert tool["inputSchema"]["properties"]["workspace"].pop("const") == ref
    assert listed == advertised and len(listed) == 14 + int(chat)
    writes = {t["name"] for t in listed if not t["annotations"]["readOnlyHint"]}
    assert writes == {"preview_settings", "preview_reschedule", "decline_change"} | (
        {"apply_change"} if chat else set()
    )

    async def mcp(name, **params):
        result = (await api_read(web, web.mcp, pair, name, **params)).json()["result"]
        assert result["structuredContent"] == json.loads(result["content"][0]["text"])
        return result["structuredContent"]

    assert await invoke("change_targets", *current, "--kind", "stories") == await mcp(
        "change_targets", kind="stories"
    )
    params = {"setting": "approval_ttl_minutes", "value": "1500"}
    left = (
        await invoke(
            "preview_settings",
            *current,
            "--setting",
            params["setting"],
            "--value",
            params["value"],
        )
    )["data"]
    right = (await mcp("preview_settings", **params))["data"]
    assert left["change_ref"] != right["change_ref"]
    for preview in (left, right):
        assert preview["state"] == "pending"
        assert preview["confirmation"] == ("chat" if chat else "browser")
        assert (
            preview["after"] == "approval_ttl_minutes = 1500"
            and not preview["publishing"]
        )
    assert (await mcp("change_status", change_ref=left["change_ref"]))["error"][
        "reason"
    ] == "not_found"
    decision = {"change_ref": right["change_ref"]}
    assert (await api_read(web, web.mcp, previous, "apply_change", **decision)).json()[
        "error"
    ]["data"]["error"]["reason"] == "unknown_command"
    invalid = await api_read(
        web, web.mcp, pair, "preview_settings", target=None, **params
    )
    assert invalid.json()["error"]["data"]["error"]["reason"] == "invalid_args"
    if chat:
        forged = await api_read(
            web, web.mcp, pair, "apply_change", confirm=True, **decision
        )
        assert forged.json()["error"]["data"]["error"]["reason"] == "invalid_args"
    else:
        assert (await mcp("apply_change", **decision))["error"][
            "reason"
        ] == "not_authorized"
    query = {
        "workspace_id": getattr(web.p, alias),
        "connection_ref": receipts["mcp"]["connection_ref"],
    }
    path = MANAGE + "/changes"
    assert (await web.http.get(path, params=query, headers=web.actor)).json()[
        "changes"
    ] == [right]
    assert (await web.http.get(path, params=query, headers=web.peer)).status_code == 404
    result = await web.http.post(
        path + "/decision",
        headers=web.actor,
        json=query | decision | {"decision": "decline"},
    )
    assert result.json() == right | {"state": "declined"}
    assert (await mcp("change_status", **decision))["data"] == result.json()
    if chat:
        assert (await mcp("apply_change", **decision))["data"] == result.json()
    args = (*current, "--change-ref", left["change_ref"])
    assert (await invoke("decline_change", *args))["data"] == left | {
        "state": "declined"
    }
    assert (await invoke("change_status", *args))["data"]["state"] == "declined"
    denied = await mcp("preview_settings", setting="dry_run_mode", value="false")
    assert denied["error"]["reason"] == "not_authorized"
    refresh = refresh_form(web.mcp, pair) | {
        "scope": " ".join(sorted(INSPECTION_SCOPES))
    }
    narrowed = (await web.http.post("/oauth/token", data=refresh)).json()
    assert (
        len(
            (await api_read(web, web.mcp, narrowed, "tools/list")).json()["result"][
                "tools"
            ]
        )
        == 9
    )
    assert (
        await api_read(web, web.mcp, narrowed, "preview_settings", **params)
    ).status_code == 403
    assert len((await invoke("list", *current))["data"]["tools"]) == len(listed)


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["owner"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias,chat", [("studio", True), ("gallery", False)])
async def test_exact_owner_decision_and_verified_readback_both_clients(
    cluster, web, tmp_path, monkeypatch, alias, chat
):
    """One isolated fixture. Browser and chat follow identical command admission."""
    from storydump_cli.owner_catalog import INSPECTION_SCOPES

    ws = getattr(web.p, alias)
    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    scope = INSPECTION_SCOPES | {"changes:review", "settings:change"}
    flags = []
    if chat:
        scope |= {"changes:confirm"}
        flags = ["--confirm-in", "chat"]
    await invoke(
        "connect", "--alias", alias, "--access", "manage", "--allow", "settings", *flags
    )
    pair = await approve_mcp(web, consent, scope)

    async def call(audience, name, **options):
        if audience == "cli":
            args = [
                part
                for key, value in options.items()
                for part in ("--" + key.replace("_", "-"), value)
            ]
            answer = await invoke(name, "--workspace", alias, *args)
        else:
            wire = (await api_read(web, web.mcp, pair, name, **options)).json()[
                "result"
            ]
            answer = wire["structuredContent"]
            assert not wire["isError"] and answer == json.loads(
                wire["content"][0]["text"]
            )
        return answer["data"]

    try:
        for audience, minutes in [("cli", 6000), ("mcp", 6100)]:
            pending = await call(
                audience,
                "preview_settings",
                setting="approval_ttl_minutes",
                value=str(minutes),
            )
            assert pending["state"] == "pending" and not pending["publishing"]
            ref = {"change_ref": pending["change_ref"]}
            assert await call(audience, "change_status", **ref) == pending
            assert (await call(audience, "workspace_settings"))["approval_ttl_minutes"][
                "value"
            ] != minutes
            receipt = pending | {"state": "verified"}
            for _ in range(2):
                if chat:
                    answer = await call(audience, "apply_change", **ref)
                else:
                    payload = dict(
                        workspace_id=ws,
                        connection_ref=receipts[audience]["connection_ref"],
                        decision="apply",
                        **ref,
                    )
                    answer = (
                        await web.http.post(
                            MANAGE + "/changes/decision",
                            json=payload,
                            headers=web.actor,
                        )
                    ).json()
                assert answer == receipt
            assert await call(audience, "change_status", **ref) == receipt
            for client in ("cli", "mcp"):
                settings = await call(client, "workspace_settings")
                assert settings["approval_ttl_minutes"] == {
                    "value": minutes,
                    "inherited": False,
                }
            with cluster.admin.connect() as db:
                assert (
                    db.scalar(
                        text(
                            "SELECT count(*) FROM command_dedup WHERE principal=:p AND external_ref=:ref"
                        ),
                        {
                            "p": f"owner:{audience}:{receipts[audience]['connection_ref']}",
                            "ref": ref["change_ref"],
                        },
                    )
                    == 1
                )
    finally:
        with cluster.admin.begin() as db:
            db.execute(
                text(
                    "DELETE FROM command_dedup d USING owner_read_connections c WHERE c.workspace_id=:ws AND d.principal='owner:'||c.audience||':'||c.id::text"
                ),
                {"ws": ws},
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["outcomes"], indirect=True)
@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_preview_opt_in_link_scope_and_delivery(
    web, tmp_path, monkeypatch, alias
):
    from PIL import Image
    from src.api.routes import owner_reads as route

    invoke, consent, receipts = installed_clients(web, tmp_path, monkeypatch, alias)
    await invoke("connect", "--alias", alias, "--access", "history", "--allow", "media")
    pair = await approve_mcp(web, consent, {"stories:history", "stories:media"})
    assert web.store.review_contract(web.cli, {"stories:media"}) is None
    assert all(row["contract"] == "sd5" for row in receipts.values())

    async def mcp(name, **kwargs):
        return (await api_read(web, web.mcp, pair, name, **kwargs)).json()["result"]

    options = ("--workspace", alias)
    tools = ["story_history", "story_preview"]
    assert [
        t["name"] for t in (await invoke("list", *options))["data"]["tools"]
    ] == tools
    assert [t["name"] for t in (await mcp("tools/list"))["tools"]] == tools
    cli_url = (await invoke("story_history", *options, "--offset", "5"))["data"][
        "stories"
    ][0]["review_url"]
    mcp_url = (await mcp("story_history", offset=5))["structuredContent"]["data"][
        "stories"
    ][0]["review_url"]
    assert cli_url != mcp_url
    assert (await mcp("story_preview", review_url=cli_url))["structuredContent"][
        "error"
    ]["reason"] == "not_found"
    out = tmp_path / "result.jpg"
    args = ("story_preview", *options, "--review-url", cli_url, "--output", str(out))
    first = await invoke(*args)
    other = await mcp("story_preview", review_url=mcp_url)
    assert first["data"] == {
        "status": "unavailable",
        "review_url": cli_url,
        "caption": "not_sent",
    }
    assert other["structuredContent"]["data"] == first["data"] | {"review_url": mcp_url}
    assert len(other["content"]) == 1 and not out.exists()

    # Substitute the content service only after exercising link resolution and
    # the missing-source path. Both transports still use their real grants.
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="JPEG")
    data = buf.getvalue()

    async def synthetic(access, grant, url):
        assert access.engine is web.store.engine
        assert grant.workspace_id == web.p.studio
        assert url == {"mcp": mcp_url, "cli": cli_url}[grant.client.audience]
        return route.owner_media.PostedPreview(data, url, (None, "123"))

    async def current(self, tx, grant, service):
        return (
            self.review_url == {"mcp": mcp_url, "cli": cli_url}[grant.client.audience]
        )

    monkeypatch.setattr(route.owner_media.PostedPreview, "current", current)
    monkeypatch.setattr(route.owner_media, "preview", synthetic)
    printed = await invoke(*args)
    attached = await mcp("story_preview", review_url=mcp_url)
    assert json.loads(attached["content"][0]["text"]) == attached["structuredContent"]
    assert printed["data"] == first["data"] | {"status": "attached"}
    assert attached["structuredContent"]["data"] == printed["data"] | {
        "review_url": mcp_url
    }
    assert attached["content"][1] == {
        "type": "image",
        "mimeType": "image/jpeg",
        "data": base64.b64encode(data).decode(),
    }
    assert out.read_bytes() == data and out.stat().st_mode & 0o777 == 0o600
    narrowed = (
        await web.http.post(
            "/oauth/token",
            data=refresh_form(web.mcp, pair) | {"scope": "stories:history"},
        )
    ).json()
    assert [
        t["name"]
        for t in (await api_read(web, web.mcp, narrowed, "tools/list")).json()[
            "result"
        ]["tools"]
    ] == ["story_history"]
    denied = await api_read(web, web.mcp, narrowed, "story_preview", review_url=mcp_url)
    assert denied.status_code == 403 and b"image/jpeg" not in denied.content
    assert 'scope="stories:history stories:media"' in denied.headers["www-authenticate"]
    media_only = await approve_mcp(web, consent, {"stories:history", "stories:media"})
    media_only = (
        await web.http.post(
            "/oauth/token",
            data=refresh_form(web.mcp, media_only) | {"scope": "stories:media"},
        )
    ).json()
    denied = await api_read(
        web, web.mcp, media_only, "story_preview", review_url=mcp_url
    )
    assert denied.status_code == 403 and b"image/jpeg" not in denied.content
    assert 'scope="stories:history stories:media"' in denied.headers["www-authenticate"]

    pair = await approve_mcp(web, consent, {"stories:history", "stories:media"})
    mcp_url = (await mcp("story_history", offset=5))["structuredContent"]["data"][
        "stories"
    ][0]["review_url"]

    async def withdrawn(access, grant, url):
        image = await synthetic(access, grant, url)
        revoke = await web.http.post(
            MANAGE + "/revoke",
            headers=web.actor,
            json={
                "workspace_id": web.p.studio,
                "connection_ref": receipts["mcp"]["connection_ref"],
            },
        )
        assert revoke.status_code == 200
        return image

    monkeypatch.setattr(route.owner_media, "preview", withdrawn)
    stopped = await api_read(web, web.mcp, pair, "story_preview", review_url=mcp_url)
    assert stopped.status_code == 401 and b"image/jpeg" not in stopped.content

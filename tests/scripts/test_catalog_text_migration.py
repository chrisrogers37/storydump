"""Catalog refresh guards, adoption, and schema-code replay equivalence."""

import io
import os
import re
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import psycopg2
import pytest

from scripts import migration_runner
from scripts.migration_runner import (
    MIGRATIONS_DIR,
    MigrationRunnerError,
    adopt,
    apply_manual,
    apply_pending,
    discover_migrations,
    split_statements,
)
from tests.scripts.conftest import (
    REPO_ROOT,
    _scratch,
    as_user,
    build_world,
    fetch_all,
    fetch_one,
    seed_workspace_chain,
    set_test_passwords,
    txn,
)


_REVIEW_VERSION = 15
_ERASURE_VERSION = 16
_OWNER_READ_VERSION = 17
_OWNER_OAUTH_VERSION = 18
_INVITATION_LINK_VERSION = 19
_OWNER_CHANGE_VERSION = 20
_OWNER_PUBLICATION_VERSION = 21


def _definitions(sql):
    result = []
    for statement in split_statements(sql):
        match = re.search(
            r"(?m)^CREATE (?:OR REPLACE )?FUNCTION (?:public\.)?([a-z_]+)\(", statement
        )
        if match:
            result.append(
                (
                    match[1],
                    statement[match.start() :].replace(
                        "CREATE OR REPLACE FUNCTION", "CREATE FUNCTION", 1
                    ),
                )
            )
    return result


def test_catalog_refresh_is_wrapped_with_three_structural_postconditions():
    migration = next(m for m in discover_migrations(MIGRATIONS_DIR) if m.version == 1)
    assert migration.execution_mode == "wrapped"
    assert len(migration.postconditions) == 3
    assert all("md5" not in probe.lower() for probe in migration.postconditions)


def test_replaced_functions_are_exact_schema_definitions():
    """Every function a migration defines is the schema's text, unless a later
    one redefined what that text names: 003 renamed the archive's to past
    posts', 009 rewrote the reaper and the preparation door and added the
    reaper's late door and the rule it shares with the cadence leg, 010 added
    the matrix version to both suitability overloads, and 014 made the core read
    its locks and unfinished stories once a call. Every one 009 defines is the
    schema's text."""
    schema = _definitions(
        (REPO_ROOT / "src/models/target/ddl/04_functions.sql").read_text()
    )
    migration = _definitions((MIGRATIONS_DIR / "001_catalog_text.sql").read_text())
    rename = _definitions((MIGRATIONS_DIR / "003_instagram_past_posts.sql").read_text())
    lane = _definitions((MIGRATIONS_DIR / "009_prepare_past_post_lane.sql").read_text())
    relaned = {name for name, _ in lane}
    assert len(migration) >= 16
    assert len([name for name, _ in migration if name == "fn_clock_tick"]) == 2
    replaced = {
        name.replace("archive", "past_posts")
        for name, text in migration
        if (name, text) not in schema
    }
    migrations = [m for m in discover_migrations(MIGRATIONS_DIR) if m.version >= 3]
    # Reviewed erasure replaces the terminal intent guard. Verify that the
    # replacement actually ships and is identical to the current schema.
    erasure = next(m for m in migrations if m.version == _ERASURE_VERSION)
    guards = [d for d in _definitions(erasure.sql) if d[0] == "trg_intent_guard"]
    assert len(guards) == 1 and guards[0] in schema
    assert replaced <= {name for name, _ in rename} | relaned | {"trg_intent_guard"}
    for index, current in enumerate(migrations):
        superseded = {
            name
            for later in migrations[index + 1 :]
            for name, _ in _definitions(later.sql)
        }
        assert all(
            definition in schema or definition[0] in superseded
            for definition in _definitions(current.sql)
        ), current.version
    assert relaned == {
        "fn_reaper_sweep",
        "fn_reaper_late_past_posts",
        "fn_reaper_parks_late",
        "fn_selected_preparation_due",
    }
    assert all(definition in schema for definition in lane)


@pytest.fixture(scope="module")
def schema_base_source(tmp_path_factory):
    """Export the pinned schema-code base without touching a checkout."""
    base = (REPO_ROOT / "scripts/schema_consistency_base.txt").read_text().strip()
    exported = subprocess.run(
        ["git", "archive", base], cwd=REPO_ROOT, capture_output=True
    )
    assert exported.returncode == 0, exported.stderr.decode()
    archive = exported.stdout
    source = tmp_path_factory.mktemp("schema_base")
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(source, filter="data")
    return source


@pytest.fixture
def base_world(admin_conn, owner_actor, schema_base_source):
    lifecycle = _scratch(admin_conn, owner=owner_actor, roles=[])
    database = next(lifecycle)
    owner = as_user(database, owner_actor)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "src.models.target.ddl", "build"],
            cwd=schema_base_source,
            env={**os.environ, "DATABASE_URL": owner},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        adopt(
            owner,
            MIGRATIONS_DIR,
            MIGRATIONS_DIR / "adoption_manifest.json",
            max_version=0,
        )
        set_test_passwords(admin_conn)
        yield owner
    finally:
        lifecycle.close()


def test_new_build_adopts_catalog_refresh_and_apply_is_empty(world_db):
    rows = fetch_all(
        world_db,
        "SELECT version, status FROM runner.schema_migrations WHERE version <= 1 ORDER BY version",
    )
    assert rows == [
        {"version": 0, "status": "adopted"},
        {"version": 1, "status": "adopted"},
    ]
    assert apply_pending(world_db, MIGRATIONS_DIR).applied == []
    assert apply_pending(world_db, MIGRATIONS_DIR).applied == []


def test_predeploy_leaves_both_cutover_migrations_owed(base_world, capsys):
    """A deploy never runs 001 or 002, and the rename after them refuses to
    run until both are applied: the predeploy fails and changes nothing."""
    from scripts.migration_runner import main
    from tests.scripts.test_archive_snapshot_migration import snapshot_names

    with psycopg2.connect(base_world) as conn, conn.cursor() as cur:
        for name in snapshot_names():
            cur.execute(f'CREATE TABLE archive."{name}" (sentinel integer)')
        cur.execute("COMMENT ON FUNCTION public.fn_safe_tz(text) IS 'cutover sentinel'")

    report = apply_pending(base_world, MIGRATIONS_DIR, max_version=2)

    assert report.applied == []
    assert [migration.version for migration in report.owed] == [1, 2]
    assert fetch_one(
        base_world,
        "SELECT count(*) FROM runner.schema_migrations WHERE version IN (1, 2)",
    ) == (0,)
    assert fetch_one(
        base_world,
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'archive' AND c.relname LIKE '%pre_cutover%'",
    ) == (16,)
    assert fetch_one(
        base_world,
        "SELECT obj_description('public.fn_safe_tz(text)'::regprocedure, 'pg_proc')",
    ) == ("cutover sentinel",)
    assert main(["--database-url", base_world, "apply"]) == 1
    assert "003 runs after 001 and 002" in capsys.readouterr().err
    assert fetch_one(
        base_world, "SELECT count(*) FROM runner.schema_migrations WHERE version > 0"
    ) == (0,)
    assert fetch_one(
        base_world, "SELECT to_regclass('public.instagram_archive_generations')"
    ) == ("instagram_archive_generations",)


def test_fresh_schema_adopts_two_versions_before_the_archive_drop(
    owner_world_db, owner_actor
):
    from sqlalchemy import create_engine

    from src.models.target.ddl import build

    owner = as_user(owner_world_db, owner_actor)
    engine = create_engine(owner)
    try:
        with engine.connect() as conn:
            build(conn)
        report = adopt(
            owner,
            MIGRATIONS_DIR,
            MIGRATIONS_DIR / "adoption_manifest.json",
            max_version=1,
        )
        assert [migration.version for migration in report.adopted] == [0, 1]
        assert apply_pending(owner, MIGRATIONS_DIR, max_version=1).applied == []
        assert apply_pending(owner, MIGRATIONS_DIR, max_version=1).applied == []
    finally:
        engine.dispose()


@pytest.mark.parametrize("guard", ["legacy_queue_item_id", "legacy_backfill"])
def test_catalog_refresh_guard_rolls_back_every_change(base_world, guard):
    from scripts.schema_parity import schema_signature

    with psycopg2.connect(base_world) as conn:
        chain = seed_workspace_chain(conn, "guard-example")
        with conn.cursor() as cur:
            if guard == "legacy_queue_item_id":
                cur.execute(
                    "UPDATE post_intents SET legacy_queue_item_id = gen_random_uuid() WHERE id = %s",
                    (chain["intent"],),
                )
            else:
                cur.execute(
                    "UPDATE post_intents SET published_via = 'legacy_backfill' WHERE id = %s",
                    (chain["intent"],),
                )
            cur.execute(
                "COMMENT ON FUNCTION public.fn_safe_tz(text) IS 'guard sentinel'"
            )
    before = fetch_one(
        base_world,
        "SELECT obj_description('public.fn_safe_tz(text)'::regprocedure, 'pg_proc')",
    )[0]
    before_schema = schema_signature(base_world)
    with pytest.raises(MigrationRunnerError, match=guard):
        apply_manual(base_world, MIGRATIONS_DIR, 1)
    assert (
        fetch_one(
            base_world,
            "SELECT obj_description('public.fn_safe_tz(text)'::regprocedure, 'pg_proc')",
        )[0]
        == before
    )
    assert fetch_one(
        base_world, "SELECT count(*) FROM runner.schema_migrations WHERE version = 1"
    ) == (0,)
    assert fetch_one(
        base_world,
        "SELECT count(*) FROM pg_attribute WHERE attrelid = 'public.post_intents'::regclass AND attname = 'legacy_queue_item_id' AND NOT attisdropped",
    ) == (1,)
    # The count floors describe the schema code at its head, and this world is
    # the pinned base's, so the rollback is judged on the catalog alone.
    assert schema_signature(base_world)["catalog"] == before_schema["catalog"]


def test_catalog_refresh_targets_public_with_an_alternate_search_path(base_world):
    from psycopg2.extensions import make_dsn

    from scripts.migration_runner import _apply_one

    grants_query = (
        "SELECT p.oid, p.proowner, p.proacl::text AS acl FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'public' ORDER BY p.oid"
    )
    before_grants = fetch_all(base_world, grants_query)
    migration = next(m for m in discover_migrations(MIGRATIONS_DIR) if m.version == 1)
    connection = psycopg2.connect(
        make_dsn(base_world, options="-csearch_path=catalog_refresh_shadow,public")
    )
    connection.autocommit = True
    try:
        with connection.cursor() as cur:
            cur.execute("CREATE SCHEMA catalog_refresh_shadow")
            cur.execute("SHOW search_path")
            original_path = cur.fetchone()[0]
        _apply_one(connection, migration)
        with connection.cursor() as cur:
            cur.execute("SHOW search_path")
            assert cur.fetchone()[0] == original_path
        assert fetch_all(base_world, grants_query) == before_grants
        assert fetch_one(
            base_world,
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n"
            " ON n.oid = p.pronamespace WHERE n.nspname = 'catalog_refresh_shadow'",
        ) == (0,)
        assert fetch_one(
            base_world,
            "SELECT prosrc LIKE '%rate_counters%' AND prosrc NOT LIKE '%jobs_ok%'"
            " FROM pg_proc WHERE oid ="
            " 'public.fn_retention_batch(text,interval,integer)'::regprocedure",
        ) == (True,)
        assert fetch_one(
            base_world,
            "SELECT status FROM runner.schema_migrations WHERE version = 1",
        ) == ("applied",)
    finally:
        connection.close()


def test_partial_schema_does_not_adopt_catalog_refresh(base_world):
    report = adopt(
        base_world,
        MIGRATIONS_DIR,
        MIGRATIONS_DIR / "adoption_manifest.json",
        max_version=1,
    )
    assert [migration.version for migration in report.pending] == [1]
    assert report.adopted == []


def test_catalog_checks_are_validated_in_a_separate_transaction(base_world):
    validation_query = (
        "SELECT conname, convalidated FROM pg_constraint"
        " WHERE conrelid = 'public.post_intents'::regclass"
        " AND conname IN ('ck_intent_via', 'ck_posted_complete') ORDER BY conname"
    )
    apply_manual(base_world, MIGRATIONS_DIR, 1)

    assert fetch_all(base_world, validation_query) == [
        {"conname": "ck_intent_via", "convalidated": False},
        {"conname": "ck_posted_complete", "convalidated": False},
    ]
    with psycopg2.connect(base_world) as conn, conn.cursor() as cur:
        cur.execute(
            (REPO_ROOT / "scripts/validate_catalog_constraints.sql").read_text()
        )
    assert fetch_all(base_world, validation_query) == [
        {"conname": "ck_intent_via", "convalidated": True},
        {"conname": "ck_posted_complete", "convalidated": True},
    ]


def test_guard_observes_a_writer_that_commits_while_the_migration_waits(base_world):
    writer = psycopg2.connect(base_world)
    try:
        chain = seed_workspace_chain(writer, "concurrent-guard-example")
        with writer.cursor() as cur:
            cur.execute(
                "UPDATE post_intents SET legacy_queue_item_id = gen_random_uuid() WHERE id = %s",
                (chain["intent"],),
            )
        with ThreadPoolExecutor(max_workers=1) as pool:
            migration = pool.submit(apply_manual, base_world, MIGRATIONS_DIR, 1)
            deadline = time.monotonic() + 10
            try:
                while not fetch_one(
                    base_world,
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE database ="
                    " (SELECT oid FROM pg_database WHERE datname = current_database())"
                    " AND relation = 'public.post_intents'::regclass"
                    " AND mode = 'AccessExclusiveLock' AND NOT granted)",
                )[0]:
                    assert not migration.done(), (
                        "migration does not wait for the writer"
                    )
                    assert time.monotonic() < deadline, (
                        "migration never waits on the table"
                    )
                    time.sleep(0.01)
                writer.commit()
                with pytest.raises(MigrationRunnerError, match="legacy_queue_item_id"):
                    migration.result(timeout=10)
            finally:
                writer.rollback()
        assert fetch_one(
            base_world,
            "SELECT legacy_queue_item_id IS NOT NULL FROM post_intents WHERE id = %s",
            (chain["intent"],),
        ) == (True,)
        assert fetch_one(
            base_world,
            "SELECT count(*) FROM runner.schema_migrations WHERE version = 1",
        ) == (0,)
    finally:
        writer.close()


@pytest.mark.parametrize(
    "retention_class",
    [
        "audit_events",
        "jobs_ok",
        "jobs_bad",
        "provider_operations",
        "channel_outbox",
        "daily_post_counts",
    ],
)
def test_retention_refuses_classes_the_worker_does_not_call(world_db, retention_class):
    with psycopg2.connect(as_user(world_db, "svc_worker")) as conn:
        with conn.cursor() as cur:
            with pytest.raises(psycopg2.Error, match="unknown retention class"):
                cur.execute(
                    "SELECT fn_retention_batch(%s, interval '90 days', 5)",
                    (retention_class,),
                )


def _through_002(dsn):
    """The base as production stood before 003: 001, its validation, then 002."""
    assert [m.version for m in apply_manual(dsn, MIGRATIONS_DIR, 1).applied] == [1]
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            (REPO_ROOT / "scripts/validate_catalog_constraints.sql").read_text()
        )
    report = apply_manual(dsn, MIGRATIONS_DIR, 2, confirm_archive_backup=True)
    assert [m.version for m in report.applied] == [2]


def test_owner_read_storage_upgrades_atomically(base_world, monkeypatch):
    """A busy session table must leave neither a partial schema nor a ledger row."""
    _through_002(base_world)
    apply_pending(base_world, MIGRATIONS_DIR, max_version=_ERASURE_VERSION)
    with psycopg2.connect(base_world) as conn:
        chain = seed_workspace_chain(conn, "storage-upgrade")
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO session_tokens (user_id, token_hash, expires_at)"
                " VALUES (%s, gen_random_uuid()::text, now() + interval '1 day')"
                " RETURNING id",
                (chain["user"],),
            )
            session_id = cur.fetchone()[0]
        conn.commit()
        with conn.cursor() as cur, monkeypatch.context() as settings:
            cur.execute("LOCK TABLE session_tokens IN ACCESS EXCLUSIVE MODE")
            settings.setattr("scripts.migration_runner.LOCK_TIMEOUT", "100ms")
            settings.setattr("scripts.migration_runner.LOCK_RETRY_DELAYS_S", ())
            with pytest.raises(MigrationRunnerError) as failed:
                apply_pending(base_world, MIGRATIONS_DIR)
            assert isinstance(failed.value.__cause__, psycopg2.errors.LockNotAvailable)

    assert fetch_one(
        base_world,
        "SELECT to_regclass('public.owner_read_people'),"
        " to_regclass('public.owner_read_issued'), max(version)"
        " FROM runner.schema_migrations",
    ) == (None, None, _ERASURE_VERSION)
    applied = apply_pending(base_world, MIGRATIONS_DIR, max_version=_OWNER_READ_VERSION)
    assert [m.version for m in applied.applied] == [_OWNER_READ_VERSION]
    assert not apply_pending(
        base_world, MIGRATIONS_DIR, max_version=_OWNER_READ_VERSION
    ).applied
    assert fetch_one(
        base_world,
        "SELECT (SELECT count(*) FROM owner_read_people),"
        " (SELECT count(*) FROM owner_read_connections),"
        " (SELECT count(*) FROM owner_read_calls),"
        " (SELECT count(*) FROM owner_read_issued),"
        " (SELECT count(*) FROM workspace_members WHERE user_id=%s AND workspace_id=%s)",
        (chain["user"], chain["ws"]),
    ) == (0, 0, 0, 0, 1)
    with psycopg2.connect(as_user(base_world, "svc_ingress")) as upgraded:
        with upgraded.cursor() as cur:
            cur.execute(
                "UPDATE session_tokens SET revoked_at=now() WHERE id=%s AND revoked_at IS NULL",
                (session_id,),
            )
            assert cur.rowcount == 1


def test_owner_issuer_requires_independent_adoption_probes():
    corpus = discover_migrations(MIGRATIONS_DIR)
    issuer = next(m for m in corpus if m.version == _OWNER_OAUTH_VERSION)
    assert issuer.execution_mode == "wrapped" and not issuer.manual
    assert {name for name, _ in _definitions(issuer.sql)} == {
        "fn_owner_read_exchange_route",
        "trg_owner_read_epoch_retire",
        "fn_owner_read_prune",
    }
    assert len(set(issuer.postconditions)) == 38
    with pytest.raises(MigrationRunnerError, match="neither an adoption-manifest.*018"):
        migration_runner._load_manifest(
            MIGRATIONS_DIR / "adoption_manifest.json",
            [replace(issuer, postconditions=())],
            corpus,
        )


def test_owner_issuer_upgrade_preserves_017_and_rolls_back_as_a_unit(
    base_world, monkeypatch
):
    """An unexpected selection must block upgrade. A late failed check must
    also undo every new object, privilege change and ledger entry.
    """
    from scripts.schema_parity import schema_signature

    _through_002(base_world)
    apply_pending(base_world, MIGRATIONS_DIR, max_version=_OWNER_READ_VERSION)
    report = adopt(
        base_world,
        MIGRATIONS_DIR,
        MIGRATIONS_DIR / "adoption_manifest.json",
        max_version=_OWNER_OAUTH_VERSION,
    )
    assert [m.version for m in report.pending] == [_OWNER_OAUTH_VERSION]
    with txn(base_world) as conn, conn.cursor() as cur:
        chain = seed_workspace_chain(conn, "issuer-upgrade")
        user, ws = chain["user"], chain["ws"]
        cur.execute(
            "INSERT INTO session_tokens(user_id,token_hash,expires_at)"
            " VALUES (%s,gen_random_uuid()::text,now()+interval '1 day') RETURNING id",
            (user,),
        )
        session = cur.fetchone()[0]
        cur.execute("INSERT INTO owner_read_people(user_id) VALUES (%s)", (user,))
        cur.execute("INSERT INTO owner_read_issued VALUES (repeat('a',64))")
        cur.execute(
            "INSERT INTO owner_read_connections"
            " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes)"
            " VALUES (%s,%s,%s,0,'fixture','mcp','https://fixture.invalid/mcp',"
            " ARRAY['workspace:status']) RETURNING id",
            (user, ws, session),
        )
        unexpected = cur.fetchone()[0]
        conn.commit()
        before = schema_signature(base_world)["catalog"]
        with pytest.raises(
            MigrationRunnerError, match="018 refuses pre-issuer owner_read_connections"
        ):
            apply_pending(base_world, MIGRATIONS_DIR)
        cur.execute("DELETE FROM owner_read_connections WHERE id=%s", (unexpected,))
        assert cur.rowcount == 1
        conn.commit()

    check = migration_runner._run_postconditions

    def disable_attachment(cursor, migration):
        assert migration.version == _OWNER_OAUTH_VERSION
        cursor.execute(
            "ALTER TABLE owner_read_people DISABLE TRIGGER tg_owner_read_epoch_retire"
        )
        check(cursor, migration)

    with monkeypatch.context() as patch:
        patch.setattr(migration_runner, "_run_postconditions", disable_attachment)
        with pytest.raises(MigrationRunnerError, match="018 .*postcondition returned"):
            apply_pending(base_world, MIGRATIONS_DIR)
    assert schema_signature(base_world)["catalog"] == before
    assert fetch_one(
        base_world, "SELECT max(version) FROM runner.schema_migrations"
    ) == (_OWNER_READ_VERSION,)

    applied = apply_pending(
        base_world, MIGRATIONS_DIR, max_version=_OWNER_OAUTH_VERSION
    )
    assert [m.version for m in applied.applied] == [_OWNER_OAUTH_VERSION]
    assert not apply_pending(
        base_world, MIGRATIONS_DIR, max_version=_OWNER_OAUTH_VERSION
    ).applied
    assert fetch_one(
        base_world,
        "SELECT (SELECT count(*) FROM owner_read_issued WHERE digest=repeat('a',64)),"
        " (SELECT count(*) FROM owner_read_retirements),"
        " (SELECT count(*) FROM session_tokens WHERE id=%s AND user_id=%s),"
        " (SELECT count(*) FROM workspace_members WHERE workspace_id=%s AND user_id=%s)",
        (session, user, ws, user),
    ) == (1, 0, 1, 1)
    with (
        txn(as_user(base_world, "svc_ingress"), "svc_ingress") as conn,
        conn.cursor() as cur,
    ):
        cur.execute("SET LOCAL app.actor_user_id=%s", (user,))
        cur.execute(
            "UPDATE owner_read_people SET epoch=epoch+1 WHERE user_id=%s", (user,)
        )
        cur.execute("SELECT user_id,epoch,operation_id FROM owner_read_retirements")
        assert cur.fetchall() == [(user, 0, None)]


def test_owner_issuer_probes_reject_role_and_policy_drift(world_db):
    issuer = next(
        m
        for m in discover_migrations(MIGRATIONS_DIR)
        if m.version == _OWNER_OAUTH_VERSION
    )
    with txn(world_db) as conn, conn.cursor() as cur:
        migration_runner._run_postconditions(cur, issuer)
        for mutation in (
            "ALTER TABLE owner_read_refreshes DROP CONSTRAINT uq_owner_read_generation",
            "ALTER TABLE owner_read_refreshes DROP CONSTRAINT ck_owner_read_generation,"
            " ADD CONSTRAINT ck_owner_read_generation CHECK (generation > 1)",
            "ALTER TABLE owner_read_exchanges ALTER COLUMN consumed_at SET NOT NULL",
            "DROP INDEX uq_owner_read_unused",
            "REVOKE INSERT (pending_until) ON owner_read_connections FROM svc_ingress",
            "GRANT UPDATE (operation_id) ON owner_read_retirements TO svc_ingress",
            "GRANT SELECT (digest) ON owner_read_refreshes TO svc_worker",
            "GRANT EXECUTE ON FUNCTION fn_owner_read_prune() TO PUBLIC",
            "DROP POLICY p_owner_read_bound ON owner_read_exchanges",
            "DROP POLICY p_owner_read_bound ON owner_read_exchanges;"
            " CREATE POLICY p_owner_read_bound ON owner_read_exchanges AS RESTRICTIVE"
            " TO svc_ingress USING (user_id=nullif(current_setting('app.actor_user_id',true),'')::uuid"
            " AND workspace_id=nullif(current_setting('app.tenant_id',true),'')::uuid)",
            "ALTER TABLE owner_read_refreshes DISABLE ROW LEVEL SECURITY",
        ):
            cur.execute(mutation)
            with pytest.raises(
                MigrationRunnerError, match="018 .*postcondition returned"
            ):
                migration_runner._run_postconditions(cur, issuer)
            conn.rollback()


def test_owner_changes_probe_rejects_incomplete_storage(world_db):
    changes = next(
        m
        for m in discover_migrations(MIGRATIONS_DIR)
        if m.version == _OWNER_CHANGE_VERSION
    )
    with txn(world_db) as conn, conn.cursor() as cur:
        migration_runner._run_postconditions(cur, changes)
        for mutation in (
            "DROP POLICY p_owner_change_decide ON owner_changes",
            "ALTER POLICY p_owner_change_bound ON owner_changes USING (true)",
            "GRANT UPDATE (params) ON owner_changes TO svc_ingress",
            "GRANT SELECT ON owner_changes TO svc_worker",
            "ALTER TABLE owner_changes DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE owner_changes ALTER COLUMN proposal DROP NOT NULL",
            "DROP INDEX ix_owner_changes_latest",
        ):
            cur.execute(mutation)
            with pytest.raises(
                MigrationRunnerError, match="020 .*postcondition returned"
            ):
                migration_runner._run_postconditions(cur, changes)
            conn.rollback()


@pytest.fixture
def before_review(base_world):
    _through_002(base_world)
    prior = apply_pending(base_world, MIGRATIONS_DIR, max_version=_REVIEW_VERSION - 1)
    assert prior.applied[-1].path.name in {
        "013_enrollment_intake.sql",
        "014_suitability_reads_once.sql",
    }
    return {"owner": base_world, "ingress": as_user(base_world, "svc_ingress")}


def _wait_for_blocked_session(dsn, blocker, future):
    """Wait for a real lock dependency, not a presumed order of execution."""
    deadline = time.monotonic() + 10
    while not fetch_one(
        dsn,
        "SELECT EXISTS (SELECT 1 FROM pg_stat_activity"
        " WHERE datname = current_database() AND %s = ANY(pg_blocking_pids(pid)))",
        (blocker.get_backend_pid(),),
    )[0]:
        if future.done():
            future.result()
            pytest.fail("Expected a blocked session")
        assert time.monotonic() < deadline, "never observed the blocked session"
        time.sleep(0.01)


def test_review_upgrade_captures_a_generation_committing_during_install(before_review):
    from tests.scripts import test_meta_receipt_doors_gate as doors
    from tests.scripts.test_meta_deletion_review_gate import no_history

    db = before_review
    w, who = no_history(db)
    receipt = doors.receive(db, who, [doors.fingerprint()], issued=doors.T0)
    assert receipt["state"] == "needs_review"
    assert not doors.frozen(db, receipt["id"])
    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg2.connect(db["owner"]) as writer, writer.cursor() as cur:
            cur.execute(
                "INSERT INTO media_sources(workspace_id,provider,config,origin_ig_account_id)"
                " VALUES (%s,'instagram_past_posts','{}',%s) RETURNING id",
                (w["ws"], w["iga"]),
            )
            (source,) = cur.fetchone()
            cur.execute(
                "INSERT INTO instagram_past_posts_generations(workspace_id,source_id,"
                "origin_ig_account_id,credential_id,authorization_id,app_id,subject_id,"
                "authorized_at,lifecycle) VALUES (%s,%s,%s,%s,%s,'app','subject',now(),'active')"
                " RETURNING id",
                (w["ws"], source, w["iga"], w["credential"], w["authorization"]),
            )
            (generation,) = cur.fetchone()
            upgrade = pool.submit(
                apply_pending, db["owner"], MIGRATIONS_DIR, _REVIEW_VERSION
            )
            _wait_for_blocked_session(db["owner"], writer, upgrade)
        upgrade.result(timeout=10)
    assert doors.frozen(db, receipt["id"]) == {generation}


def test_review_upgrade_holds_undated_intake_already_in_flight(before_review):
    from tests.scripts import test_meta_receipt_doors_gate as doors
    from tests.scripts.test_meta_deletion_review_gate import no_history

    db = before_review
    w, who = no_history(db)
    fingerprint = doors.fingerprint()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg2.connect(db["owner"]) as blocker, blocker.cursor() as cur:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"meta_receipt:{doors.APP}:{fingerprint}",),
            )
            intake = pool.submit(doors.receive, db, who, [fingerprint])
            _wait_for_blocked_session(db["owner"], blocker, intake)
            apply_pending(db["owner"], MIGRATIONS_DIR, max_version=_REVIEW_VERSION)
        receipt = intake.result(timeout=10)
    assert doors.scopes(db, receipt["id"]) == [
        (w["ws"], w["authorization"], "held", "held")
    ]
    assert receipt["state"] == "needs_review"


def test_the_rename_refuses_where_past_posts_data_exists(base_world):
    """A stored item's identity and its tombstones name the provider, so the
    rename runs only where no Instagram source exists yet; with one it changes
    nothing."""
    _through_002(base_world)
    with psycopg2.connect(base_world) as conn:
        chain = seed_workspace_chain(conn, "rename-guard-example")
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO media_sources (workspace_id, provider, config,"
                " origin_ig_account_id) VALUES (%s, 'instagram_archive', '{}', %s)",
                (chain["ws"], chain["iga"]),
            )
        conn.commit()

    with pytest.raises(MigrationRunnerError, match="past-posts data exists"):
        apply_pending(base_world, MIGRATIONS_DIR)

    assert fetch_one(
        base_world, "SELECT count(*) FROM runner.schema_migrations WHERE version = 3"
    ) == (0,)
    assert fetch_one(
        base_world,
        "SELECT count(*) FROM media_sources WHERE provider = 'instagram_archive'",
    ) == (1,)


def test_the_rename_carries_stored_jobs_to_the_new_kinds(base_world):
    _through_002(base_world)
    with psycopg2.connect(base_world) as conn:
        chain = seed_workspace_chain(conn, "rename-jobs-example")
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO jobs (kind, workspace_id, lane, serialization_key,"
                " max_attempts) VALUES"
                " ('archive_lifecycle_sweep', NULL, 'bulk', 'archive_lifecycle_sweep', 1),"
                " ('reconcile_archive_accounts', %s, 'bulk', 'archive-reconcile:' || %s, 5)",
                (chain["ws"], str(chain["ws"])),
            )
        conn.commit()

    applied = apply_pending(base_world, MIGRATIONS_DIR).applied
    earlier = [
        3,
        4,
        5,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
    ]
    assert [m.version for m in applied] == [
        *earlier,
        _REVIEW_VERSION,
        _ERASURE_VERSION,
        _OWNER_READ_VERSION,
        _OWNER_OAUTH_VERSION,
        _INVITATION_LINK_VERSION,
        _OWNER_CHANGE_VERSION,
        _OWNER_PUBLICATION_VERSION,
    ]

    assert fetch_all(
        base_world,
        "SELECT kind, serialization_key = 'past-posts-reconcile:' || workspace_id::text"
        " OR serialization_key = kind AS key_follows FROM jobs"
        " WHERE kind LIKE '%past_posts%' ORDER BY kind",
    ) == [
        {"kind": "past_posts_lifecycle_sweep", "key_follows": True},
        {"kind": "reconcile_past_posts_accounts", "key_follows": True},
    ]


def test_base_with_catalog_refresh_equals_current_code(
    base_world, admin_conn, owner_actor
):
    """The base with the whole tail, in version order, is the current code."""
    from scripts.schema_parity import schema_diff, schema_signature

    _through_002(base_world)
    applied = apply_pending(base_world, MIGRATIONS_DIR).applied
    earlier = [
        3,
        4,
        5,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
    ]
    assert [m.version for m in applied] == [
        *earlier,
        _REVIEW_VERSION,
        _ERASURE_VERSION,
        _OWNER_READ_VERSION,
        _OWNER_OAUTH_VERSION,
        _INVITATION_LINK_VERSION,
        _OWNER_CHANGE_VERSION,
        _OWNER_PUBLICATION_VERSION,
    ]
    lifecycle = _scratch(admin_conn, owner=owner_actor)
    database = next(lifecycle)
    try:
        expected = build_world(database, owner_actor, admin_conn)
        assert (
            schema_diff(schema_signature(base_world), schema_signature(expected)) == []
        )
    finally:
        lifecycle.close()


def test_the_schema_passes_the_tenancy_gate_however_it_is_built(
    base_world, admin_conn, owner_actor
):
    """Every workspace-keyed table has RLS on, a policy and the shared FORCE
    posture, both in the base with the whole tail and in the schema built from
    the current code."""
    from scripts.tenancy_gate import (
        tenancy_signature,
        tenancy_violations,
        tenant_keyed_tables,
    )

    _through_002(base_world)
    apply_pending(base_world, MIGRATIONS_DIR)
    lifecycle = _scratch(admin_conn, owner=owner_actor)
    database = next(lifecycle)
    try:
        built = {
            "migrations": base_world,
            "code": build_world(database, owner_actor, admin_conn),
        }
        signatures = {how: tenancy_signature(dsn) for how, dsn in built.items()}
    finally:
        lifecycle.close()

    for how, signature in signatures.items():
        assert {"workspaces", "post_intents"} <= tenant_keyed_tables(signature), how
        assert tenancy_violations(signature) == [], how

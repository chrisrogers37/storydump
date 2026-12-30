"""`retention_sweep` gate — counter and authentication retention.

The executor is run exactly as the worker's registry runs it: connected as
`svc_worker`, no tenant, the `system` actor, at `WorkerConfig`'s numbers. It
must delete every `rate_counters` row whose window started more than 7 days
ago, keep every newer one and preserve replay evidence. An aged cap-ledger
day, an aged succeeded job and an aged archive table serve as retained
sentinels outside the rate-counter sweep.
"""

from __future__ import annotations

import asyncio
import uuid

import psycopg2
import pytest

from src.services.target import scheduler
from src.services.target.unit_of_work import make_session_for
from src.services.target.work_loop import WorkerConfig

from tests.scripts.conftest import (
    _scratch,
    as_user,
    execute,
    fetch_all,
    fetch_one,
    ingress_engine,
    build_world,
    run_as_worker,
    seed_workspace_chain,
    txn,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

#: (scope, key, age) — ages either side of the 7-day line, across scopes.
OLD = [
    ("preauth_ip", "203.0.113.7", "8 days"),
    ("preauth_ip", "waitlist:visitor:2001:db8:1::/64", "30 days"),
    ("tg_global", "", "7 days 1 minute"),
]
NEW = [
    ("preauth_ip", "203.0.113.7", "6 days 23 hours"),
    ("preauth_ip", "waitlist:accepted", "1 minute"),
    ("tg_chat", "binding-1", "0 seconds"),
]
NEW_KEYS = sorted((s, k) for s, k, _ in NEW)


@pytest.fixture(scope="module")
def migrated_db(admin_conn, owner_actor):
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        dsn = build_world(db, owner_actor, admin_conn)
        conn = psycopg2.connect(dsn)
        try:
            chain = seed_workspace_chain(conn, "retention-gate")
            with conn.cursor() as cur:
                # Aged sentinels outside the rate-counter sweep.
                cur.execute(
                    "INSERT INTO daily_post_counts"
                    " (workspace_id, ig_account_id, local_date, count, cap_at_write)"
                    " VALUES (%s, %s, (now() - interval '900 days')::date, 0, 5)",
                    (chain["ws"], chain["iga"]),
                )
                cur.execute(
                    "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
                    " payload, max_attempts, state, updated_at)"
                    " VALUES (NULL, 'reap_expired', 'bulk', %s, '{\"v\": 1}', 3,"
                    " 'succeeded', now() - interval '900 days')",
                    (f"old:{uuid.uuid4()}",),
                )
                cur.execute(
                    "CREATE TABLE archive.audit_export_20200101_000000_000000 (id int)"
                )
            conn.commit()
        finally:
            conn.close()
        yield dsn
    finally:
        gen.close()


@pytest.fixture()
def sweep_db(migrated_db):
    """The migrated database with `rate_counters` reset to `OLD + NEW`."""
    execute(migrated_db, "DELETE FROM rate_counters")
    for scope, key, age in OLD + NEW:
        execute(
            migrated_db,
            "INSERT INTO rate_counters (scope, key, window_start, count)"
            " VALUES (%s, %s, date_trunc('minute', now()) - %s::interval, 1)",
            (scope, key, age),
        )
    return migrated_db


def _counts(dsn) -> dict:
    """Row count of every table in `public` and `archive`, as the owner."""
    tables = fetch_all(
        dsn,
        "SELECT table_schema, table_name FROM information_schema.tables"
        " WHERE table_schema IN ('public', 'archive') AND table_type = 'BASE TABLE'",
    )
    return {
        f"{t['table_schema']}.{t['table_name']}": fetch_one(
            dsn, f'SELECT count(*) FROM "{t["table_schema"]}"."{t["table_name"]}"'
        )[0]
        for t in tables
    }


def _survivors(dsn) -> list:
    rows = fetch_all(dsn, "SELECT scope, key FROM rate_counters")
    return sorted((r["scope"], r["key"]) for r in rows)


#: A payload that names other classes, a zero keep and no batch. The executor
#: reads none of it: what it deletes is the worker's configuration alone.
HOSTILE = {"class": "audit_events", "p_class": "jobs_ok", "keep": 0, "batch": None}


@pytest.mark.parametrize("payload", [None, HOSTILE], ids=["plain", "hostile_payload"])
def test_the_sweep_deletes_only_rate_counter_rows_older_than_seven_days(
    sweep_db, payload
):
    before = _counts(sweep_db)
    assert before.pop("public.rate_counters") == len(OLD) + len(NEW)

    asyncio.run(run_as_worker(sweep_db, "retention_sweep", payload=payload))

    after = _counts(sweep_db)
    # Exactly the old rows went, every new one survived.
    assert _survivors(sweep_db) == NEW_KEYS
    # And no other table moved: the aged cap-ledger day, the aged job and the
    # aged archive table all remain in place.
    after.pop("public.rate_counters")
    assert after == before


def test_one_call_deletes_at_most_one_batch(sweep_db):
    """A batch of 2 against 3 aged rows, with the time budget already spent:
    the run makes ONE call, so one aged row is left."""
    one_call = WorkerConfig(retention_batch=2, retention_budget_seconds=0)
    asyncio.run(run_as_worker(sweep_db, "retention_sweep", config=one_call))
    assert len(_survivors(sweep_db)) == len(NEW) + len(OLD) - 2


def test_a_run_keeps_calling_until_a_call_comes_back_short(sweep_db):
    """The same batch of 2 with time left: the run calls again and drains."""
    drain = WorkerConfig(retention_batch=2)
    asyncio.run(run_as_worker(sweep_db, "retention_sweep", config=drain))
    assert _survivors(sweep_db) == NEW_KEYS


def test_each_batch_commits_on_its_own_and_a_short_batch_ends_the_run(sweep_db):
    """Each batch commits on its own; a short batch ends the run (the exact
    call count is what pins that, which the drain test does not)."""
    calls = []

    async def run(fail_second: bool):
        async with ingress_engine(as_user(sweep_db, "svc_worker")) as engine:
            sessions = make_session_for(engine)

            def factory():
                calls.append(None)
                if fail_second and len(calls) == 2:
                    raise RuntimeError("the 2nd batch fails")
                return sessions({})

            await scheduler.execute_retention_sweep(
                factory,
                keep_seconds=WorkerConfig().rate_counters_keep_seconds,
                batch=2,
                budget_seconds=60,
            )

    with pytest.raises(RuntimeError, match="2nd batch"):
        asyncio.run(run(fail_second=True))
    assert len(calls) == 2
    assert len(_survivors(sweep_db)) == len(NEW) + len(OLD) - 2

    calls.clear()
    asyncio.run(run(fail_second=False))
    assert len(calls) == 2  # One short counter batch and one short auth batch.
    assert _survivors(sweep_db) == NEW_KEYS


def test_worker_reaps_only_spent_auth_rows_past_retention(sweep_db):
    # Include a recently ended session with a delegated read. Its cascades
    # must wait for the entire history window, even after revocation.
    execute(
        sweep_db,
        """
        INSERT INTO oauth_states(state,provider,purpose,cookie_nonce_hash,expires_at,consumed_at)
        VALUES ('live','google','signin','fixture',now()+interval '10 minutes',NULL),
               ('recent','google','signin','fixture',now()-interval '29 minutes',NULL),
               ('old','google','signin','fixture',now()-interval '31 minutes',NULL),
               ('in-flight','google','signin','fixture',now()+interval '1 minute',now()-interval '1 hour');
        INSERT INTO session_tokens(user_id,token_hash,expires_at,revoked_at)
        SELECT m.user_id,s.name,now()+s.expiry,now()+s.revocation
          FROM (SELECT user_id FROM workspace_members LIMIT 1) m
          CROSS JOIN (VALUES
            ('live',interval '1 day',NULL),
            ('recent-expiry',interval '-719 hours',NULL),
            ('recent-revocation',interval '1 day',interval '-719 hours'),
            ('old-expiry',interval '-721 hours',NULL),
            ('old-revocation',interval '1 day',interval '-721 hours')
          ) s(name,expiry,revocation);
        INSERT INTO owner_read_people(user_id,epoch)
        SELECT user_id,1 FROM session_tokens WHERE token_hash='recent-revocation';
        INSERT INTO owner_read_connections(user_id,workspace_id,session_id,epoch,
                                            client_id,audience,resource,scopes,revoked_at)
        SELECT s.user_id,m.workspace_id,s.id,0,'fixture','cli','fixture',
               ARRAY['workspace:status'],s.revoked_at
          FROM session_tokens s JOIN workspace_members m ON m.user_id=s.user_id
         WHERE s.token_hash='recent-revocation' LIMIT 1;
        INSERT INTO owner_read_issued(digest) VALUES (repeat('a',64));
        INSERT INTO owner_read_retirements(user_id,epoch,retired_at)
        SELECT user_id,0,now()-interval '719 hours' FROM owner_read_people;
        INSERT INTO command_dedup(channel,principal,external_ref,fingerprint,created_at)
        SELECT channel,'fixture','delivery','fixture',now()-interval '900 days'
          FROM unnest(ARRAY['web','cli','telegram']) channel;
        """,
    )

    def records(table):
        return fetch_all(sweep_db, f"SELECT * FROM {table} ORDER BY 1")

    retained = (
        "command_dedup",
        "owner_read_connections",
        "owner_read_retirements",
        "owner_read_issued",
    )
    before = {table: records(table) for table in retained}
    assert len(before["command_dedup"]) == 3
    assert all(
        len(before[table]) == 1 for table in retained if table != "command_dedup"
    )
    # Leave the counter function drained first so the second old session
    # requires another auth transaction on its own.
    execute(
        sweep_db,
        "DELETE FROM rate_counters WHERE window_start < now()-interval '7 days'",
    )
    config = WorkerConfig(retention_batch=1)
    asyncio.run(
        run_as_worker(sweep_db, "retention_sweep", config=config, payload=HOSTILE)
    )
    assert {row["state"] for row in records("oauth_states")} == {
        "live",
        "recent",
        "in-flight",
    }
    assert {row["token_hash"] for row in records("session_tokens")} == {
        "live",
        "recent-expiry",
        "recent-revocation",
    }
    assert {table: records(table) for table in retained} == before
    assert _survivors(sweep_db) == NEW_KEYS


def test_auth_function_bounds_each_table_and_preserves_the_exact_cutoffs(sweep_db):
    # Hold now() fixed. Only this rolled-back fixture supplies a finite
    # dedup interval to exercise the function's third predicate.
    with txn(sweep_db) as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO oauth_states(state,provider,purpose,cookie_nonce_hash,expires_at)
            SELECT 'state-' || n,'google','signin','fixture',
                   now()-interval '30 minutes'-n*interval '1 second'
              FROM generate_series(0,2) n;
            INSERT INTO session_tokens(user_id,token_hash,expires_at)
            SELECT (SELECT id FROM users LIMIT 1),'session-' || n,
                   now()-interval '720 hours'-n*interval '1 second'
              FROM generate_series(0,2) n;
            INSERT INTO command_dedup(channel,principal,external_ref,fingerprint,created_at)
            SELECT 'web','bounded','key-' || n,'fixture',
                   now()-interval '901 days'-n*interval '1 second'
              FROM generate_series(0,2) n;
        """)
        for count in (3, 3, 0):
            cur.execute(
                "SELECT fn_auth_plane_sweep(interval '30 minutes', interval '720 hours', interval '901 days', 1)"
            )
            assert cur.fetchone() == (count,)
        for table, key, prefix in (
            ("oauth_states", "state", "state-"),
            ("session_tokens", "token_hash", "session-"),
            ("command_dedup", "external_ref", "key-"),
        ):
            cur.execute(
                f"SELECT {key} FROM {table} WHERE {key} LIKE %s", (prefix + "%",)
            )
            assert cur.fetchall() == [(prefix + "0",)]

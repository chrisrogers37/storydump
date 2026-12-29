"""Four reads that must not follow their table's history.

`ix_jobs_open_kind`, `ix_outbox_sending` and `ix_media_newest` each serve a read
that looks for a few rows in a table that only grows. That an index exists says
little, so each test runs the service's own read, as the login that runs it,
beside a few thousand rows it has no use for, and counts the rows it touched:
`pg_stat_xact_user_tables` counts the reading transaction's own.
"""

from __future__ import annotations

import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.services.target import outbox, scheduler, workspaces
from src.services.target.unit_of_work import unit_of_work
from tests.scripts.conftest import as_user, async_url, seed_workspace_chain

pytestmark = [pytest.mark.integration, pytest.mark.slow]

HISTORY = 3000
KINDS = ("reap_expired", "reconcile_ambiguous", "past_posts_lifecycle_sweep")
TOUCHED = text(
    "SELECT seq_tup_read + coalesce(idx_tup_fetch, 0)"
    "  FROM pg_stat_xact_user_tables WHERE relname = :table"
)


@pytest.fixture()
def world(world_db):
    """One workspace with a chat, and a history in each of the three tables:
    jobs that succeeded, messages that were sent, photos that are available."""
    conn = psycopg2.connect(world_db)
    chain = seed_workspace_chain(conn, "read-index")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO jobs (kind, lane, serialization_key, run_at, max_attempts,"
            " payload, state, created_at, updated_at)"
            " SELECT kind, 'bulk', kind, at, 3, '{\"v\": 1}'::jsonb, 'succeeded', at, at"
            " FROM unnest(%s) kind, (SELECT now() - make_interval(mins => g) AS at"
            "                          FROM generate_series(1, %s) g) beats",
            (list(KINDS), HISTORY),
        )
        # Each kind's next run is minted after its history, so it lies behind it.
        cur.execute(
            "INSERT INTO jobs (kind, lane, serialization_key, run_at, max_attempts,"
            " payload, state)"
            " SELECT kind, 'bulk', kind, now() + interval '1 minute', 3,"
            " '{\"v\": 1}'::jsonb, 'ready' FROM unnest(%s) kind",
            (list(KINDS),),
        )
        cur.execute(
            "INSERT INTO channel_bindings (workspace_id, channel, external_ref)"
            " VALUES (%s, 'telegram_group', '-100100') RETURNING id::text",
            (chain["ws"],),
        )
        binding = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO channel_outbox (workspace_id, binding_id, kind, payload,"
            " state, attempts)"
            " SELECT %s, %s, 'notification', '{\"v\": 1}'::jsonb,"
            " CASE WHEN g = %s THEN 'sending' ELSE 'sent' END, 1"
            " FROM generate_series(1, %s) g",
            (chain["ws"], binding, HISTORY, HISTORY),
        )
        cur.execute(
            "INSERT INTO media_items (workspace_id, source_id, content_hash,"
            " provider_file_ref, file_name, media_kind, created_at)"
            " SELECT %s, %s, 'index-' || g, 'index-' || g, g || '.jpg', 'image',"
            " now() - make_interval(mins => g) FROM generate_series(1, %s) g",
            (chain["ws"], chain["src"], HISTORY),
        )
    conn.commit()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("ANALYZE jobs, channel_outbox, media_items")
    conn.close()
    return {"dsn": world_db, "ws": str(chain["ws"]), "binding": binding}


async def touched(world, login, table, read, *, tenant=None):
    """What *read* answers as *login*, and the rows of *table* it touched."""
    engine = create_async_engine(async_url(as_user(world["dsn"], login)))
    try:
        if tenant is None:
            async with engine.connect() as conn:
                answer = await read(conn)
                rows = (await conn.execute(TOUCHED, {"table": table})).scalar_one()
                await conn.rollback()
        else:
            async with unit_of_work(engine, tenant, actor_kind="system").begin() as uow:
                answer = await read(uow)
                rows = (await uow.execute(TOUCHED, {"table": table})).scalar_one()
        return answer, rows
    finally:
        await engine.dispose()


async def test_a_tick_finds_each_kinds_open_job_without_its_finished_ones(world):
    async def tick(conn):
        return await scheduler.tick(
            conn,
            max_inserts=500,
            refresh_cadence_seconds=604800,
            recurring={"v": 1, **{kind: 60.0 for kind in KINDS}},
        )

    counts, rows = await touched(world, "svc_worker", "jobs", tick)

    assert counts["recurring_jobs"] == 0, "every kind has its next run already"
    assert rows < 100, f"the tick touched {rows} job rows"


async def test_a_delivery_finds_an_unfinished_send_without_the_sent_ones(world):
    async def recover(conn):
        return await outbox.recover_stranded(conn, binding_id=world["binding"])

    found, rows = await touched(
        world, "svc_worker", "channel_outbox", recover, tenant=world["ws"]
    )

    assert len(found) == 1
    assert rows < 100, f"the delivery touched {rows} messages"


@pytest.mark.parametrize("page", ["library", "media list"])
async def test_the_newest_photos_are_read_without_the_older_ones(world, page):
    async def newest(conn):
        if page == "library":
            answer = await workspaces.library_page(
                conn, workspace_id=world["ws"], limit=24
            )
            return answer["items"]
        return await workspaces.list_media(
            conn, workspace_id=world["ws"], state="available", limit=24
        )

    items, rows = await touched(
        world, "svc_ingress", "media_items", newest, tenant=world["ws"]
    )

    # The chain's own photo is the newest: it was created with the world.
    assert [i["file_name"] for i in items][1:] == [f"{g}.jpg" for g in range(1, 24)]
    assert rows < 200, f"the page touched {rows} photos"

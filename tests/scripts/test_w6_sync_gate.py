"""Gate — the media-sync executors against the real machinery.

The clock's leg 4 nulls `next_sync_at` at mint and ONLY the sync executor
re-arms it; without it a minted sync job parks forever and its source drops
out of the due-scan with the parked job as the sole carrier. These
scenarios prove the whole loop on the replayed schema: mint → list through
the drive seam → media_items upserted with the per-workspace dedup the
schema enforces → checkpoint persisted → next_sync_at re-armed with the
baseline → first_ingest_chunk chained while pages remain → the error/probe
state machine (the sync IS the probe).

The drive door is the seam; a scripted stub drives every scenario and
each stub outcome can go red on its own (the controls-can-fail standard).
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.services.target import jobs, oauth_states, vocabulary
from src.services.target.commands import CommandRefused
from src.services.target.work_loop import WorkerConfig
from src.worker import compose
from src.services.target.drive_adapter import checkpoint_incomplete, walk_saw_whole_tree
from tests.scripts.conftest import async_url, seed_workspace_chain

pytestmark = [pytest.mark.integration]


def _arm_source(conn, source_id, when="now()"):
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            f"UPDATE media_sources SET next_sync_at = {when} WHERE id = %s",
            (source_id,),
        )
    conn.commit()


def _tick(conn, max_jobs: int = 50) -> None:
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "SELECT fn_clock_tick(%s, %s::interval, %s::jsonb)",
            (max_jobs, "7 days", "{}"),
        )
    conn.commit()


def _source_row(conn, source_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state, next_sync_at, sync_checkpoint, last_sync_success_at,"
            "       alerted_at"
            " FROM media_sources WHERE id = %s",
            (source_id,),
        )
        r = cur.fetchone()
    return {
        "state": r[0],
        "next_sync_at": r[1],
        "sync_checkpoint": r[2],
        "last_sync_success_at": r[3],
        "alerted_at": r[4],
    }


def _jobs(conn, kind):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, payload, state, deadline_at, max_attempts, run_at FROM jobs"
            " WHERE kind = %s ORDER BY created_at",
            (kind,),
        )
        return [
            {
                "id": r[0],
                "payload": r[1],
                "state": r[2],
                "deadline_at": r[3],
                "max_attempts": r[4],
                "run_at": r[5],
            }
            for r in cur.fetchall()
        ]


def _items(conn, ws):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT provider_file_ref, content_hash, state FROM media_items"
            " WHERE workspace_id = %s ORDER BY provider_file_ref",
            (ws,),
        )
        return cur.fetchall()


#: Sentinel so `_item(mime=None)` can mean "the adapter said nothing", which is
#: a different fixture from "the caller did not choose".
_UNSET = object()


def _media_row(conn, ws, ref):
    """The columns this gate asserts CONTENT on, by ref."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT file_name, media_kind, mime_type FROM media_items"
            " WHERE workspace_id = %s AND provider_file_ref = %s",
            (ws, ref),
        )
        r = cur.fetchone()
    return None if r is None else {"file_name": r[0], "kind": r[1], "mime": r[2]}


class ScriptedDrive:
    """The seam, scripted. `pages` is a list of (items, next_page_token);
    an exception instance anywhere in the list is RAISED at that call.
    `final` rides the completed cursor (`{"truncated": True}`: a walk that
    did not see the whole tree)."""

    checkpoint_incomplete = staticmethod(checkpoint_incomplete)
    checkpoint_whole = staticmethod(walk_saw_whole_tree)

    @staticmethod
    def initial_checkpoint():
        return {"v": 2}

    def __init__(self, pages, *, on_call=None, final=None):
        self.pages = list(pages)
        self.calls = []
        self.on_call = on_call  # a side effect run inside the provider call
        self.final = dict(final or {})

    async def list_changes(self, config, checkpoint, *, source_id, workspace_id):
        if self.on_call is not None:
            self.on_call()
        # Both ids are RECORDED, not just accepted. They are the only channel a
        # per-source credential can travel on (`oauth_credentials` points at the
        # source and is RLS-scoped to the workspace), so a fake that swallowed
        # them would let the adapter resolve the wrong tenant's credential with
        # every test still green.
        self.calls.append(
            {
                "config": dict(config or {}),
                "checkpoint": checkpoint,
                "source_id": source_id,
                "workspace_id": workspace_id,
            }
        )
        step = self.pages.pop(0)
        if isinstance(step, Exception):
            raise step
        items, token = step
        # v2: the walk token the sync minted is echoed, and "more pages" is
        # never the bare token shape — `current` rides along.
        walk = (checkpoint or {}).get("walk") or "scripted"
        if not token:
            return items, {"v": 2, "walk": walk, **self.final}
        at_root = {
            "id": "root",
            "name": None,
            "top": "root",
            "top_name": None,
            "path": "",
            "listed": True,
        }
        return items, {
            "v": 2,
            "walk": walk,
            "current": at_root,
            "queue": [],
            "page_token": token,
        }


#: What the real adapter emits for each `kind`. Kept beside `_item` so the
#: fixture's mime and its kind cannot drift into disagreeing.
_MIME_FOR = {"image": "image/jpeg", "video": "video/mp4"}


def _item(ref, h=None, kind="image", name=None, mime=_UNSET, size=None):
    """One `list_changes` item. `mime=None` models an adapter that cannot
    state a content type; the default models the Drive adapter, which always
    can (`_kind_for` refuses the entry otherwise). `size` is the listing's
    `size_bytes`; absent, the adapter stated none."""
    item = {
        "ref": ref,
        "name": name if name is not None else f"{ref}.jpg",
        "kind": kind,
        "content_hash": h or f"hash-{ref}",
    }
    resolved = _MIME_FOR.get(kind) if mime is _UNSET else mime
    if resolved is not None:
        item["mime_type"] = resolved
    if size is not None:
        item["size_bytes"] = size
    return item


async def _drive_cycle(world_db, drive):
    engine = create_async_engine(async_url(world_db))
    try:
        app = compose(
            engine=engine, config=WorkerConfig(), env={}, adapters={"gdrive": drive}
        )
        wl = next(wl_ for wl_ in app.loops if wl_.lane == "bulk")
        conn = await engine.connect()
        try:
            wl.bind_claim_conn(conn)
            claimed = await wl.run_once()
        finally:
            await conn.close()
        return wl, claimed
    finally:
        await engine.dispose()


class TestBaselineSyncEndToEnd:
    @pytest.mark.asyncio
    async def test_mint_list_upsert_checkpoint_and_rearm(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w6-base")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        minted = _jobs(sync_conn, "sync_media_source")
        assert len(minted) == 1 and minted[0]["payload"]["reason"] == "baseline"
        assert _source_row(sync_conn, chain["src"])["next_sync_at"] is None, (
            "leg 4 nulls at mint; only the executor re-arms"
        )

        drive = ScriptedDrive([([_item("f1"), _item("f2")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and wl.processed == 1

        rows = _items(sync_conn, chain["ws"])
        refs = [r[0] for r in rows]
        assert "f1" in refs and "f2" in refs
        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "active"
        assert src["last_sync_success_at"] is not None
        assert src["sync_checkpoint"]["v"] == 2 and not checkpoint_incomplete(
            src["sync_checkpoint"]
        ), "a completed walk leaves its token and nothing pending"
        assert src["next_sync_at"] is not None, "the executor must re-arm"
        eta = (src["next_sync_at"] - datetime.now(timezone.utc)).total_seconds()
        assert 5 * 3600 < eta < 8 * 3600, (
            f"re-arm must be the sync baseline (6h jittered), got {eta}s"
        )
        assert _jobs(sync_conn, "sync_media_source")[0]["state"] == "succeeded"
        start = drive.calls[0]["checkpoint"]
        assert start["v"] == 2 and isinstance(start["walk"], str) and start["walk"], (
            "the sync mints the walk token and hands the adapter a start cursor"
        )
        assert src["sync_checkpoint"]["walk"] == start["walk"]

    @pytest.mark.asyncio
    async def test_the_workspace_hash_dedup_is_respected_not_violated(
        self, world_db, sync_conn
    ):
        """A second sync offering the same content hash must not crash on
        uq_media_dedup and must not mint a second row."""
        chain = seed_workspace_chain(sync_conn, "w6-dedup")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        drive = ScriptedDrive([([_item("d1", h="samehash")], None)])
        await _drive_cycle(world_db, drive)

        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        drive2 = ScriptedDrive([([_item("d1-renamed", h="samehash")], None)])
        wl, _ = await _drive_cycle(world_db, drive2)
        assert wl.processed == 1
        hashes = [r[1] for r in _items(sync_conn, chain["ws"])]
        assert hashes.count("samehash") == 1, "per-workspace dedup by schema"
        assert _jobs(sync_conn, "sync_media_source")[-1]["state"] == "succeeded"


class TestTheProviderContentTypeReachesTheColumn:
    """`media_items.mime_type` exists in `accounts_sources_media.py` and the media read already
    serves it. The seam derived `kind` from `mimeType` and then dropped it, so
    the column was NULL for every provider-sourced row and recoverable only by
    re-listing the folder.

    Asserted at the DATABASE, not at the adapter: carrying the key one function
    further and dropping it at the INSERT looks identical from the seam's side.
    """

    @pytest.mark.asyncio
    async def test_the_mime_lands_on_a_row_whose_name_has_no_extension(
        self, world_db, sync_conn
    ):
        """The fixture is extensionless BY DESIGN — this is the whole trap.

        Every other item in this gate is named `<ref>.jpg`, and a row like that
        passes whether or not the content type survived, because the filename
        carries the answer anyway. A Drive name is whatever a person typed and
        need not have a suffix, so this is the row that can only be classified
        from what the provider said.
        """
        chain = seed_workspace_chain(sync_conn, "w6-mime")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)

        drive = ScriptedDrive(
            [
                (
                    [
                        _item(
                            "f1",
                            kind="video",
                            name="sunset clip",
                            mime="video/quicktime",
                        )
                    ],
                    None,
                )
            ]
        )
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and wl.processed == 1

        row = _media_row(sync_conn, chain["ws"], "f1")
        assert row is not None, "the row must exist before its columns mean anything"
        assert row["mime"] == "video/quicktime"
        assert row["kind"] == "video"
        # The control: nothing about this stored name could have produced that
        # kind, so the value can only have come from the provider.
        assert row["file_name"] == "sunset clip"
        assert Path(row["file_name"]).suffix == ""

    @pytest.mark.asyncio
    async def test_an_adapter_that_states_no_content_type_leaves_it_null(
        self, world_db, sync_conn
    ):
        """The column is nullable and the port does not require the key. An
        adapter that cannot know the type must be able to say so and still
        write a row — absent is NULL, which is exactly the row this wrote
        before, rather than a crash or an invented default."""
        chain = seed_workspace_chain(sync_conn, "w6-mime-absent")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)

        drive = ScriptedDrive([([_item("f2", mime=None)], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and wl.processed == 1

        row = _media_row(sync_conn, chain["ws"], "f2")
        assert row is not None
        assert row["mime"] is None
        assert row["kind"] == "image"


class TestChunkChaining:
    @pytest.mark.asyncio
    async def test_pages_chain_first_ingest_chunk_and_the_last_rearms(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-chain")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)

        drive = ScriptedDrive(
            [
                ([_item("p1")], "tok-2"),
                ([_item("p2")], "tok-3"),
                ([_item("p3")], None),
            ]
        )
        wl, _ = await _drive_cycle(world_db, drive)
        assert wl.processed == 1
        chunks = _jobs(sync_conn, "first_ingest_chunk")
        walk = drive.calls[0]["checkpoint"]["walk"]
        assert len(chunks) == 1 and chunks[0]["payload"]["walk"] == walk, (
            "a page remaining must chain a first_ingest_chunk naming the walk"
        )
        # `jobs.enqueue` writes the chain, so a chained chunk carries
        # the lane's deadline beside its attempt budget, and a failing
        # chunk ends at whichever bound it reaches first. The lane's budget,
        # both halves, asserted as VALUES. `is not None` would accept any
        # interval at all — including one measured from the wrong instant.
        # The same reasoning means `max_attempts` is compared rather than merely
        # checked for presence.
        budget_attempts, budget_seconds = jobs.LANE_BUDGETS["bulk"]
        assert chunks[0]["deadline_at"] - chunks[0]["run_at"] == timedelta(
            seconds=budget_seconds
        ), "a chained chunk must carry the bulk lane's deadline, from its run_at"
        assert chunks[0]["max_attempts"] == budget_attempts, (
            "and the lane's attempt budget, not a hand-copied 5"
        )
        assert (
            _source_row(sync_conn, chain["src"])["sync_checkpoint"]["page_token"]
            == "tok-2"
        )
        assert _source_row(sync_conn, chain["src"])["next_sync_at"] is None, (
            "mid-chain must NOT re-arm — the chain is the carrier"
        )

        wl, _ = await _drive_cycle(world_db, drive)
        chunks = _jobs(sync_conn, "first_ingest_chunk")
        assert len(chunks) == 2 and chunks[1]["payload"]["walk"] == walk
        assert drive.calls[1]["checkpoint"]["page_token"] == "tok-2", (
            "the chunk resumes the ROW's cursor, token and all"
        )

        wl, _ = await _drive_cycle(world_db, drive)
        src = _source_row(sync_conn, chain["src"])
        assert src["next_sync_at"] is not None, "the LAST chunk re-arms"
        assert src["last_sync_success_at"] is not None
        refs = [r[0] for r in _items(sync_conn, chain["ws"])]
        assert {"p1", "p2", "p3"} <= set(refs)
        assert {j["state"] for j in _jobs(sync_conn, "first_ingest_chunk")} == {
            "succeeded"
        }


def _credential(conn, ws, state="active"):
    """The WORKSPACE's gdrive credential row (workspace Drive grant: one per workspace, no
    owner column), so `connect_purpose` reports `reconnect`."""
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "INSERT INTO oauth_credentials (workspace_id, provider,"
            " encrypted_payload, state) VALUES (%s, 'gdrive', %s, %s)"
            " ON CONFLICT (workspace_id, provider)"
            "   WHERE ig_account_id IS NULL AND media_source_id IS NULL"
            " DO UPDATE SET state = EXCLUDED.state",
            (ws, "ciphertext-placeholder", state),
        )
    conn.commit()


async def _command(world_db, kind, chain, **args):
    """Run one command executor against the real database."""
    from src.services.target import command_executors as ex
    from src.services.target.commands import Command
    from src.services.target.unit_of_work import unit_of_work

    # A UoW, not a bare session: `trg_governance_audit` REFUSES an anonymous
    # write to oauth_credentials, so a bare session does not merely skip the
    # GUCs — it cannot execute the statement at all. Running the executor any
    # other way would test a path production never takes.
    engine = create_async_engine(async_url(world_db))
    try:
        uow = unit_of_work(
            engine,
            str(chain["ws"]),
            actor_kind="user",
            actor_user_id=str(chain["user"]),
            channel="web",
        )
        async with uow.begin() as session:
            cmd = Command(
                kind=kind,
                workspace_id=str(chain["ws"]),
                actor_user_id=str(chain["user"]),
                channel="web",
                args={k: str(v) for k, v in args.items()},
            )
            result = await getattr(ex, kind)(session, cmd)
        return result
    finally:
        await engine.dispose()


async def _rearm(world_db, workspace_id, source_id) -> bool:
    """The connect flow's re-arm against the real database."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.services.target import media_sync

    engine = create_async_engine(async_url(world_db))
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            moved = await media_sync.rearm_after_connect(
                session, workspace_id=str(workspace_id), source_id=str(source_id)
            )
            await session.commit()
        return bool(moved)
    finally:
        await engine.dispose()


async def _sweep(world_db, *, age_seconds=0, limit=200) -> int:
    """Run the re-alert beat against the real database."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.services.target import media_sync

    engine = create_async_engine(async_url(world_db))
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            n = await media_sync.alert_stranded_sources(
                session, stale_after_seconds=age_seconds, limit=limit
            )
            await session.commit()
        return n
    finally:
        await engine.dispose()


def _bind(conn, workspace_id) -> str:
    binding = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "INSERT INTO channel_bindings (id, workspace_id, channel, external_ref)"
            " VALUES (%s, %s, 'telegram_group', %s)",
            (binding, workspace_id, "-100" + uuid.uuid4().hex[:9]),
        )
    conn.commit()
    return binding


def _notifications(conn, binding) -> list:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT payload FROM channel_outbox"
            " WHERE binding_id = %s AND kind = 'notification'",
            (binding,),
        )
        return [r[0] for r in cur.fetchall()]


def _strand(conn, source_id, *, state="error", alerted="now()"):
    """Put a source in a stranded shape directly, for the cases the real
    failure path cannot reach (an old `alerted_at`, `paused`, a NULL stamp)."""
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            f"UPDATE media_sources SET state = %s, alerted_at = {alerted}"
            " WHERE id = %s",
            (state, source_id),
        )
    conn.commit()


class TestAStrandedSourceKeepsSayingSo:
    """— the self-silencing stranded source.

    The persistent branch alerts once. Recovery to `active` happens only on a
    successful sync, and the clock enqueues only `active` sources, so the
    branch never runs again and no second alert ever fires. Stuckness causes
    the silence. These prove the mouth re-opens WITHOUT the stuckness being
    touched: nothing here re-arms, and the connect flow keeps that job.
    """

    @pytest.mark.asyncio
    async def test_a_failed_source_stays_stuck_and_the_sweep_re_alerts(
        self, world_db, sync_conn
    ):
        """Reaches `error` through the REAL failure path, not a hand-UPDATE.

        The first two assertions ARE the stuckness: after the failure the
        clock mints nothing for this source ever again, so the branch that
        alerts cannot run a second time. The third is the sweep's re-alert.
        """
        from src.services.target.media_sync import DriveSourceGone

        chain = seed_workspace_chain(sync_conn, "w6-strand")
        binding = _bind(sync_conn, chain["ws"])
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        await _drive_cycle(world_db, ScriptedDrive([DriveSourceGone("folder deleted")]))

        assert _source_row(sync_conn, chain["src"])["state"] == "error"
        assert len(_notifications(sync_conn, binding)) == 1, "the one alert it gets"

        # The stuckness, asserted rather than described: the clock will not
        # schedule this source again, so nothing can re-enter the alert branch.
        before = len(_jobs(sync_conn, "sync_media_source"))
        _tick(sync_conn)
        assert len(_jobs(sync_conn, "sync_media_source")) == before, (
            "an error source is never re-enqueued — this is why it fell silent"
        )

        # The re-alert: a beat that does not need the source scheduled.
        assert await _sweep(world_db, age_seconds=0) == 1
        assert len(_notifications(sync_conn, binding)) == 2

    @pytest.mark.asyncio
    async def test_the_sweep_re_alerts_but_does_not_re_arm(self, world_db, sync_conn):
        """The scope fence, as an assertion.

        Re-arming belongs to the connect flow. If this beat ever set
        `state` or `next_sync_at`, two things would be racing to revive
        one row — which is why the two are separate halves.
        """
        chain = seed_workspace_chain(sync_conn, "w6-noarm")
        _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="now() - interval '30 days'")
        jobs_before = len(_jobs(sync_conn, "sync_media_source"))

        assert await _sweep(world_db, age_seconds=3600) == 1

        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "error", "still errored — the beat does not revive"
        assert src["next_sync_at"] is None, "and does not re-arm the clock"
        assert len(_jobs(sync_conn, "sync_media_source")) == jobs_before, (
            "no sync enqueued: this path makes no provider call"
        )

    @pytest.mark.asyncio
    async def test_a_recent_alert_is_not_repeated_until_the_bound_passes(
        self, world_db, sync_conn
    ):
        """`alerted_at` is a real dedup bound: a sweep inside the bound
        sends nothing, and one past it alerts again."""
        chain = seed_workspace_chain(sync_conn, "w6-bound")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="now()")

        assert await _sweep(world_db, age_seconds=3600) == 0
        assert _notifications(sync_conn, binding) == []

        _strand(sync_conn, chain["src"], alerted="now() - interval '2 hours'")
        assert await _sweep(world_db, age_seconds=3600) == 1
        assert len(_notifications(sync_conn, binding)) == 1

    @pytest.mark.asyncio
    async def test_a_stranded_source_with_no_alerted_at_is_picked_up(
        self, world_db, sync_conn
    ):
        """`alerted_at` is nullable and rows written by paths that never
        stamped it are the realistic case. NULL must mean overdue, not
        skip-forever — the same silence in a different column."""
        chain = seed_workspace_chain(sync_conn, "w6-null")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="NULL")

        assert await _sweep(world_db, age_seconds=3600) == 1
        assert len(_notifications(sync_conn, binding)) == 1
        assert _source_row(sync_conn, chain["src"])["alerted_at"] is not None

    @pytest.mark.asyncio
    async def test_the_re_alert_names_the_way_that_ends_it(self, world_db, sync_conn):
        """Removing the folder ends it. Off in the mix does not: the sweep reads
        the folder's state, never its share."""
        from src.services.target import provisioning

        chain = seed_workspace_chain(sync_conn, "w6-ends")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="NULL")
        with sync_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO category_post_case_mix"
                " (workspace_id, source_id, category, ratio)"
                " VALUES (%s, %s, 'label', 0)",
                (chain["ws"], chain["src"]),
            )
        sync_conn.commit()

        assert await _sweep(world_db) == 1
        (said,) = (row["text"] for row in _notifications(sync_conn, binding))
        assert "or remove the folder under Settings › Connections" in said

        async def remove(session):
            return await provisioning.pause_media_source(
                session, workspace_id=chain["ws"], source_id=chain["src"]
            )

        assert await _in_session(world_db, remove) is True
        assert await _sweep(world_db) == 0

    @pytest.mark.asyncio
    async def test_paused_is_the_acknowledgement_and_it_is_silent(
        self, world_db, sync_conn
    ):
        """Why a paused source is silent rather than recurring noise.

        A source dead on purpose has a way to say so — `ck_sources_state`
        already admits `paused`. Silence then means somebody CHOSE it: the
        sweep never alerts on a paused source, so an acknowledged source
        never looks like a stranded one.
        """
        chain = seed_workspace_chain(sync_conn, "w6-paused")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], state="paused", alerted="NULL")

        assert await _sweep(world_db, age_seconds=0) == 0
        assert _notifications(sync_conn, binding) == []

    @pytest.mark.asyncio
    async def test_a_row_the_connect_flow_cleared_is_never_alerted(
        self, world_db, sync_conn
    ):
        """The connect-flow seam.

        The connect flow re-arms in one transaction: `state='active'`,
        `alerted_at=NULL`, `next_sync_at=now()`. That shape is what this beat
        must not fire against — and `alerted_at IS NULL` is precisely the
        predicate the previous test relies on, so the two could collide if the
        state filter were ever dropped. Both are asserted so neither can be
        loosened alone.
        """
        chain = seed_workspace_chain(sync_conn, "w6-f4")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], state="active", alerted="NULL")
        _arm_source(sync_conn, chain["src"])

        assert await _sweep(world_db, age_seconds=0) == 0
        assert _notifications(sync_conn, binding) == []

    @pytest.mark.asyncio
    async def test_the_reconnect_wins_the_row_and_leaves_no_stale_stamp(
        self, world_db, sync_conn
    ):
        """The connect-flow seam, as a real interleaving rather than argued.

        The connect flow re-arms in the SAME transaction as the credential
        write: `state='active'`, `alerted_at=NULL`, `next_sync_at=now()`. This
        beat re-alerts on `error` rows. The two touch one row, so the ordering
        has to be demonstrated, not reasoned about; this test issues the
        connect flow's statement itself.

        Asserted, in order:

        1. While the sweep's transaction is open, the re-arm's UPDATE
           **blocks** — the single `UPDATE … RETURNING` took the row lock, so
           the two cannot interleave mid-decision. That is what makes the
           shape safe rather than the timing.
        2. After the sweep commits, the re-arm proceeds and **wins the row**:
           `active` and `alerted_at IS NULL`. No stale stamp survives a
           reconnect, so the next strand is not silently deduped against this
           alert.
        3. Exactly ONE notification exists — the bounded staleness the module
           docstring discloses. It is one message naming a state the source
           was in moments earlier, not an ongoing wrong alert.
        4. A subsequent sweep alerts NOTHING, because the row is no longer in
           `error`. The reconnect actually stops the beat.
        """
        import psycopg2.extensions
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from src.services.target import media_sync

        chain = seed_workspace_chain(sync_conn, "w6-f4-race")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="NULL")

        # The connect flow's re-arm, verbatim in shape: one transaction.
        rearm = (
            "UPDATE media_sources"
            " SET state = 'active', alerted_at = NULL, next_sync_at = now()"
            " WHERE id = %s"
        )

        engine = create_async_engine(async_url(world_db))
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                alerted = await media_sync.alert_stranded_sources(
                    session, stale_after_seconds=0, limit=10
                )
                assert alerted == 1

                # (1) The re-arm cannot proceed while the sweep holds the row.
                blocked = psycopg2.connect(world_db)
                try:
                    with blocked.cursor() as cur:
                        cur.execute("SET app.actor_kind = 'migration'")
                        cur.execute("SET statement_timeout = '1500ms'")
                        with pytest.raises(psycopg2.errors.QueryCanceled):
                            cur.execute(rearm, (chain["src"],))
                finally:
                    blocked.rollback()
                    blocked.close()

                await session.commit()
        finally:
            await engine.dispose()

        # (2) Now the re-arm runs and wins the row.
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(rearm, (chain["src"],))
        sync_conn.commit()

        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "active"
        assert src["alerted_at"] is None, (
            "a reconnect must clear the stamp, or the next strand dedups"
            " against an alert about the previous one"
        )

        # (3) exactly one message, and (4) the beat stops.
        assert len(_notifications(sync_conn, binding)) == 1
        assert await _sweep(world_db, age_seconds=0) == 0
        assert len(_notifications(sync_conn, binding)) == 1

    @pytest.mark.asyncio
    async def test_only_the_stranded_workspace_is_told(self, world_db, sync_conn):
        """A second workspace with its own binding hears nothing. Two, not one,
        for the same reason every tenancy assertion needs two: "it went to A"
        is only a claim if there was a B it could have gone to."""
        a = seed_workspace_chain(sync_conn, "w6-tenant-a")
        b = seed_workspace_chain(sync_conn, "w6-tenant-b")
        bind_a = _bind(sync_conn, a["ws"])
        bind_b = _bind(sync_conn, b["ws"])
        _strand(sync_conn, a["src"], alerted="NULL")

        assert await _sweep(world_db, age_seconds=0) == 1
        assert len(_notifications(sync_conn, bind_a)) == 1
        assert _notifications(sync_conn, bind_b) == []


class TestTheConnectReArmMeetsTheAlertBeat:
    """The connect re-arm and stranded-source alert beat work together.

    The beat keeps a stranded source from going silent; the re-arm
    lets it recover. Both directions are checked against the real re-arm.
    """

    @pytest.mark.asyncio
    async def test_the_re_arm_makes_the_clock_see_the_source_again(
        self, world_db, sync_conn
    ):
        """Asserted against the CLOCK, not against the UPDATE.

        What matters is that the source becomes DUE, and `state` alone would
        not make it so —
        leg 4's predicate is a conjunction and `next_sync_at` has no default —
        so the only assertion that means anything is a real `fn_clock_tick`
        minting a job for this source.
        """
        chain = seed_workspace_chain(sync_conn, "p4-rearm")
        _strand(sync_conn, chain["src"], alerted="now()")
        _tick(sync_conn)
        assert _jobs(sync_conn, "sync_media_source") == [], (
            "before-state: an errored source is invisible to the clock"
        )

        assert await _rearm(world_db, chain["ws"], chain["src"]) is True

        row = _source_row(sync_conn, chain["src"])
        assert row["state"] == "active"
        assert row["alerted_at"] is None
        assert row["next_sync_at"] is not None, (
            "the cursor is the half that was missing"
        )

        _tick(sync_conn)
        minted = _jobs(sync_conn, "sync_media_source")
        assert len(minted) == 1, "the clock can see it now — this is the whole point"
        assert minted[0]["payload"]["source_id"] == str(chain["src"])

    @pytest.mark.asyncio
    async def test_the_beat_cannot_re_alert_a_row_the_re_arm_just_cleared(
        self, world_db, sync_conn
    ):
        """Direction 1, against real code.

        The beat scans `state = 'error'`. The re-arm moves the row out of that
        set and NULLs the stamp in one statement, so there is no window where
        a recovered source is still alertable — not because the two are timed,
        but because neither can observe the other mid-decision.
        """
        chain = seed_workspace_chain(sync_conn, "p4-seam")
        binding = _bind(sync_conn, chain["ws"])
        _strand(sync_conn, chain["src"], alerted="now() - interval '30 days'")

        assert await _sweep(world_db, age_seconds=3600) == 1, "overdue before recovery"
        assert len(_notifications(sync_conn, binding)) == 1

        assert await _rearm(world_db, chain["ws"], chain["src"]) is True

        assert await _sweep(world_db, age_seconds=0) == 0, "recovered — nothing to say"
        assert len(_notifications(sync_conn, binding)) == 1, "no second alert"

    @pytest.mark.asyncio
    async def test_a_reconnect_leaves_no_orphaned_alert_job(self, world_db, sync_conn):
        """Direction 2, against the real re-arm.

        The beat is a SINGLETON — leg 1 keys it on the kind itself, one row for
        the estate with `workspace_id NULL` — so there has never been a
        per-source alert job that a recovery could orphan. Asserted rather than
        restated: after a re-arm, no job anywhere names this source except the
        sync the clock legitimately minted.
        """
        chain = seed_workspace_chain(sync_conn, "p4-orphan")
        _strand(sync_conn, chain["src"], alerted="NULL")
        await _sweep(world_db, age_seconds=0)
        await _rearm(world_db, chain["ws"], chain["src"])

        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT kind, workspace_id, payload FROM jobs"
                " WHERE kind = 'alert_stranded_sources'"
            )
            alert_jobs = cur.fetchall()
        for kind, ws, payload in alert_jobs:
            assert ws is None, f"{kind} must be a system singleton, not per-workspace"
            assert "source_id" not in (payload or {}), (
                "a per-source alert job would be orphaned by this recovery;"
                " the singleton carries no source and cannot be"
            )

    @pytest.mark.asyncio
    async def test_a_paused_source_is_re_armed_too(self, world_db, sync_conn):
        """A reconnect is the explicit undo of a deliberate disconnect (which
        leaves the source `paused`), so the re-arm must not filter on `error`.
        A state filter would no-op on exactly the case a user is reversing."""
        chain = seed_workspace_chain(sync_conn, "p4-paused")
        _strand(sync_conn, chain["src"], state="paused", alerted="NULL")

        assert await _rearm(world_db, chain["ws"], chain["src"]) is True
        assert _source_row(sync_conn, chain["src"])["state"] == "active"

    @pytest.mark.asyncio
    async def test_the_re_arm_is_bound_to_its_tenant(self, world_db, sync_conn):
        """The explicit workspace predicate supplements runtime RLS, so the WHERE
        clause is what binds the row to its workspace. Another tenant's id must
        move nothing — and the row must be left exactly as it was."""
        a = seed_workspace_chain(sync_conn, "p4-tenant-a")
        b = seed_workspace_chain(sync_conn, "p4-tenant-b")
        _strand(sync_conn, a["src"], alerted="now()")

        assert await _rearm(world_db, b["ws"], a["src"]) is False
        row = _source_row(sync_conn, a["src"])
        assert row["state"] == "error" and row["next_sync_at"] is None


class TestTheConnectTrioIsThinAndTenantBound:
    """The trio is provider-general and the executor is
    the chat-side door that INITIATES and RECORDS. Exercised against the real
    database rather than a stand-in session, because every refusal below is a
    property of the SQL — a fake session would agree with whatever was written.
    """

    @pytest.mark.asyncio
    async def test_disconnect_revokes_the_credential_and_pauses_the_source(
        self, world_db, sync_conn
    ):
        """Revoke, KEEP the row, pause. `paused` not `error` — a
        disconnect is a decision, not a fault."""
        chain = seed_workspace_chain(sync_conn, "p4-disc")
        _credential(sync_conn, chain["ws"])

        res = await _command(world_db, "disconnect_account", chain)
        assert res.outcome == "executed"

        assert _source_row(sync_conn, chain["src"])["state"] == "paused"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM oauth_credentials"
                " WHERE workspace_id = %s AND provider = 'gdrive'"
                "   AND media_source_id IS NULL AND ig_account_id IS NULL",
                (chain["ws"],),
            )
            rows = cur.fetchall()
        assert rows == [("revoked",)], (
            "the row is KEPT — the FK cascade would erase audit"
        )

    async def test_a_second_disconnect_after_a_reconnect_records_its_own_withdrawal(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "gdrive-reconnect-with-pending-removal")
        _credential(sync_conn, chain["ws"])
        result = await _command(world_db, "disconnect_account", chain)
        assert result.data["manual_google_withdrawal_required"] is True
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind='migration'")
            cur.execute(
                "UPDATE oauth_credentials SET state='active', encrypted_payload='other-grant'"
                " WHERE workspace_id=%s AND provider='gdrive'",
                (chain["ws"],),
            )
        sync_conn.commit()
        await _command(world_db, "disconnect_account", chain)
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT entity_id, detail->>'grant_digest' FROM audit_events"
                " WHERE workspace_id=%s AND detail->>'event'='manual_withdrawal_required'"
                " AND detail->>'provider'='gdrive'",
                (chain["ws"],),
            )
            receipts = cur.fetchall()
            cur.execute(
                "SELECT count(*) FROM jobs WHERE workspace_id=%s"
                " AND kind='revoke_workspace_credentials'",
                (chain["ws"],),
            )
            assert cur.fetchone() == (0,)
        assert len(receipts) == 2
        assert len({cid for cid, _ in receipts}) == 1
        assert len({digest for _, digest in receipts}) == 2

    @pytest.mark.asyncio
    async def test_a_disconnected_source_is_silent_to_the_alerting_beat(
        self, world_db, sync_conn
    ):
        """Why a disconnect pauses and why it matters to the beat: it
        scans `error`. A user who disconnects on purpose must not then be
        alerted daily about it — that is how a real alert gets silenced."""
        chain = seed_workspace_chain(sync_conn, "p4-disc-quiet")
        _bind(sync_conn, chain["ws"])
        _credential(sync_conn, chain["ws"])

        await _command(world_db, "disconnect_account", chain)
        assert await _sweep(world_db, age_seconds=0) == 0

    @pytest.mark.asyncio
    async def test_a_disconnect_touches_only_this_workspaces_grant_and_folders(
        self, world_db, sync_conn
    ):
        """workspace Drive grant: the grant is the workspace's, so the disconnect names no
        source — and the executor's own WHERE is the tenant bind (RLS is inert
        on the deployed runtime connection): B's disconnect leaves A whole."""
        a = seed_workspace_chain(sync_conn, "p4-x-a")
        b = seed_workspace_chain(sync_conn, "p4-x-b")
        _credential(sync_conn, a["ws"])
        _credential(sync_conn, b["ws"])

        res = await _command(world_db, "disconnect_account", b)
        assert res.outcome == "executed"
        assert res.data["credential_revoked"] is True
        assert res.data["sources_paused"] == 1

        assert _source_row(sync_conn, a["src"])["state"] == "active", "untouched"
        assert _source_row(sync_conn, b["src"])["state"] == "paused"
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT workspace_id::text, state FROM oauth_credentials"
                " WHERE provider = 'gdrive' AND workspace_id IN (%s, %s)"
                " ORDER BY workspace_id::text",
                (a["ws"], b["ws"]),
            )
            rows = dict(cur.fetchall())
        assert rows == {str(a["ws"]): "active", str(b["ws"]): "revoked"}

        # A repeat disconnect flips nothing and says so.
        again = await _command(world_db, "disconnect_account", b)
        assert again.data["credential_revoked"] is False
        assert again.data["sources_paused"] == 0

    @pytest.mark.asyncio
    async def test_connect_on_a_credentialed_source_is_refused_not_silently_reconnected(
        self, world_db, sync_conn
    ):
        """The split is the SCHEMA's answer, not the caller's. A reconnect run
        as a connect would skip `issue_state`'s invalidate-prior-states step
        (last-issued-wins) and leave two live callbacks for one
        workspace."""
        chain = seed_workspace_chain(sync_conn, "p4-wrongway")
        _credential(sync_conn, chain["ws"])

        with pytest.raises(CommandRefused) as exc:
            await _command(world_db, "connect_account", chain)
        assert exc.value.reason == "illegal_transition"

    @pytest.mark.asyncio
    async def test_connect_mints_the_state_the_callback_will_consume(
        self, world_db, sync_conn
    ):
        """Initiating IS minting the state row: `connect_account` is the start
        leg of a Drive connect, and the callback consumes what it mints.
        The result carries the state and NOT a URL: composing one needs the
        redirect URI that `src/api/google_client.py` owns, and no service
        module imports from `src.api`."""
        chain = seed_workspace_chain(sync_conn, "p4-mint")

        res = await _command(world_db, "connect_account", chain)
        assert res.outcome == "executed"
        assert res.data["purpose"] == "connect"
        assert res.data["provider"] == "gdrive"
        assert res.data["state"] and "http" not in str(res.data.get("state"))

        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT workspace_id, reconnect_target, provider, consumed_at,"
                "       encrypted_code_verifier"
                " FROM oauth_states WHERE state = %s",
                (res.data["state"],),
            )
            row = cur.fetchone()
        assert row is not None, "the callback has nothing to consume otherwise"
        assert str(row[0]) == str(chain["ws"])
        assert str(row[1]) == str(chain["ws"]), "the workspace is its own target (069)"
        assert row[2] == "gdrive" and row[3] is None

        # PKCE (RFC 7636): the callback redeems the code only with
        # the verifier stored, encrypted, beside the state. The result carries
        # its S256 challenge for the URL, never the verifier itself.
        verifier = oauth_states.ring().decrypt(row[4])
        assert res.data["code_challenge"] == oauth_states.code_challenge(verifier)
        assert verifier not in res.data.values()


def _remove_source(conn, source_id):
    """What `provisioning.pause_media_source` writes — a removal."""
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "UPDATE media_sources SET state = 'paused',"
            " config = config || '{\"removed\": true}'::jsonb WHERE id = %s",
            (source_id,),
        )
    conn.commit()


class TestASyncLandingAfterARemovalChangesNothing:
    """Remove is a first-class button, and a job minted
    before the click still runs. Neither its success stamp nor its error
    branch may un-pause the folder — or alert about it."""

    @pytest.mark.asyncio
    async def test_the_success_stamp_does_not_revive_a_removed_folder(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-removed-ok")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        assert len(_jobs(sync_conn, "sync_media_source")) == 1
        _remove_source(sync_conn, chain["src"])

        drive = ScriptedDrive([([_item("f1")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and wl.processed == 1

        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "paused", (
            "the person removed it; the job must not undo that"
        )
        assert src["next_sync_at"] is None

    @pytest.mark.asyncio
    async def test_the_error_branch_neither_flips_nor_alerts_a_removed_folder(
        self, world_db, sync_conn
    ):
        from src.services.target.media_sync import DriveCredentialDead

        chain = seed_workspace_chain(sync_conn, "w6-removed-err")
        _bind(sync_conn, chain["ws"])
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        _remove_source(sync_conn, chain["src"])

        drive = ScriptedDrive([DriveCredentialDead("grant gone")])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True

        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "paused" and src["alerted_at"] is None
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM channel_outbox WHERE workspace_id = %s",
                (chain["ws"],),
            )
            (notices,) = cur.fetchone()
        assert notices == 0, "no alert for a folder the person removed"


class TestFailureRouting:
    @pytest.mark.asyncio
    async def test_transient_failure_rides_the_ladder_and_arms_nothing(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-flaky")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        drive = ScriptedDrive([RuntimeError("network blip")])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True
        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "active"
        assert src["next_sync_at"] is None, "the alive job is the carrier"
        job = _jobs(sync_conn, "sync_media_source")[0]
        assert job["state"] == "ready", "on the ladder, not dead, not done"

    @pytest.mark.asyncio
    async def test_persistent_failure_flips_error_alerts_once_and_succeeds(
        self, world_db, sync_conn
    ):
        from src.services.target.media_sync import DriveSourceGone

        chain = seed_workspace_chain(sync_conn, "w6-gone")
        binding = str(uuid.uuid4())
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO channel_bindings (id, workspace_id, channel, external_ref)"
                " VALUES (%s, %s, 'telegram_group', '-100666001')",
                (binding, chain["ws"]),
            )
        sync_conn.commit()
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        drive = ScriptedDrive([DriveSourceGone("folder deleted")])
        wl, _ = await _drive_cycle(world_db, drive)
        assert wl.processed == 1
        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "error", "persistent failure is the error state"
        assert src["alerted_at"] is not None
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT payload FROM channel_outbox"
                " WHERE binding_id = %s AND kind = 'notification'",
                (binding,),
            )
            rows = cur.fetchall()
        assert len(rows) == 1 and "sync" in rows[0][0]["text"].lower()
        assert _jobs(sync_conn, "sync_media_source")[0]["state"] == "succeeded", (
            "a classified persistent failure is handled work, not a retry loop"
        )

    @pytest.mark.asyncio
    async def test_an_error_source_recovers_to_active_on_a_successful_sync(
        self, world_db, sync_conn
    ):
        """Error → active on successful sync — the sync IS the probe."""
        chain = seed_workspace_chain(sync_conn, "w6-probe")
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE media_sources SET state = 'error', alerted_at = now()"
                " WHERE id = %s",
                (chain["src"],),
            )
            cur.execute(
                "INSERT INTO jobs (kind, workspace_id, lane, serialization_key,"
                " run_at, max_attempts, payload)"
                " VALUES ('sync_media_source', %s, 'bulk', %s, now(), 5, %s::jsonb)",
                (
                    chain["ws"],
                    f"src:{chain['src']}",
                    json.dumps(
                        {"v": 1, "source_id": str(chain["src"]), "reason": "demand"}
                    ),
                ),
            )
        sync_conn.commit()
        drive = ScriptedDrive([([_item("back")], None)])
        wl, _ = await _drive_cycle(world_db, drive)
        assert wl.processed == 1
        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "active", "recovery is the successful sync itself"
        assert src["alerted_at"] is None, "recovery clears the alert dedup"


class TestSubfoldersAreCategories:
    """A picked folder's subfolders are categories.
    The adapter tags each item with its subfolder; the sync writes it, and a
    file that MOVES between subfolders changes category on the next walk —
    nothing else about a known row is touched."""

    def _categories(self, conn, ws):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT provider_file_ref, category, folder_path FROM media_items"
                " WHERE workspace_id = %s"
                "   AND provider_file_ref IN ('loose-1', 'photo-1', 'video-1')"
                " ORDER BY provider_file_ref",
                (ws,),
            )
            return cur.fetchall()

    @pytest.mark.asyncio
    async def test_items_carry_their_subfolder_and_a_move_is_followed(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-cats")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        first = _item("photo-1")
        first["category"], first["folder_path"] = "news", "news/2025/july"
        clip = _item("video-1", kind="video")
        clip["category"], clip["folder_path"] = "tips", "tips"
        loose = _item("loose-1")
        loose["folder_path"] = ""
        drive = ScriptedDrive([([first, clip, loose], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and wl.processed == 1
        assert self._categories(sync_conn, chain["ws"]) == [
            ("loose-1", None, ""),
            ("photo-1", "news", "news/2025/july"),
            ("video-1", "tips", "tips"),
        ], "a nested file carries its top-level folder as the label and its path"

        # The same file, now under `tips`: the row's label and path follow.
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        moved = _item("photo-1")
        moved["category"], moved["folder_path"] = "tips", "tips/extra"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([moved], None)]))
        assert claimed is True
        assert ("photo-1", "tips", "tips/extra") in self._categories(
            sync_conn, chain["ws"]
        )

        # A move that changes only the path (same top-level folder) follows too.
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        deeper = _item("video-1", kind="video")
        deeper["category"], deeper["folder_path"] = "tips", "tips/2026"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([deeper], None)]))
        assert claimed is True
        assert ("video-1", "tips", "tips/2026") in self._categories(
            sync_conn, chain["ws"]
        )

    @pytest.mark.asyncio
    async def test_a_different_file_with_the_same_bytes_never_relabels_the_row(
        self, world_db, sync_conn
    ):
        """The dedup is per workspace by content hash; only the SAME file
        (source + provider ref) moving may change the row's label or path."""
        chain = seed_workspace_chain(sync_conn, "w6-samebytes")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        a = _item("dup-a", h="samehash")
        a["category"], a["folder_path"] = "news", "news"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([a], None)]))
        assert claimed is True

        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        b = _item("dup-b", h="samehash")
        b["category"], b["folder_path"] = "tips", "tips"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([b], None)]))
        assert claimed is True
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT provider_file_ref, category, folder_path FROM media_items"
                " WHERE workspace_id = %s AND content_hash = 'samehash'",
                (chain["ws"],),
            )
            rows = cur.fetchall()
        assert rows == [("dup-a", "news", "news")], "one row, its label untouched"

    @pytest.mark.asyncio
    async def test_a_pre_v2_cursor_stored_mid_walk_starts_the_walk_over(
        self, world_db, sync_conn
    ):
        """The one-level cursor still in flight at deploy is not
        resumed: the sync mints a token and the adapter starts over."""
        chain = seed_workspace_chain(sync_conn, "w6-prev2")
        with sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE media_sources SET sync_checkpoint = %s WHERE id = %s",
                (
                    '{"v": 1, "current": {"id": "X", "name": "x"}, "queue": [],'
                    ' "page_token": "stale"}',
                    chain["src"],
                ),
            )
        sync_conn.commit()
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        drive = ScriptedDrive([([_item("n1")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True
        start = drive.calls[0]["checkpoint"]
        assert start["v"] == 2 and start["walk"] and "current" not in start
        assert "page_token" not in start


def _set_cursor(conn, src, cursor):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE media_sources SET sync_checkpoint = %s::jsonb WHERE id = %s",
            (json.dumps(cursor) if cursor is not None else None, src),
        )
    conn.commit()


def _enqueue_chunk(conn, ws, src, walk, *, payload=None):
    """A first_ingest_chunk as the sync chains it (media_sync `_run_sync`);
    `payload` overrides the shape (the pre- chunk carried a page token)."""
    body = payload if payload is not None else {"v": 2, "source_id": src, "walk": walk}
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO jobs (kind, workspace_id, lane, serialization_key, run_at,"
            " max_attempts, payload) VALUES ('first_ingest_chunk', %s, 'bulk', %s,"
            " now(), 5, %s::jsonb)",
            (ws, f"src:{src}", json.dumps(body)),
        )
    conn.commit()


IN_FLIGHT = {
    "v": 2,
    "walk": "w-row",
    "current": {
        "id": "NEWS",
        "name": "news",
        "top": "NEWS",
        "top_name": "news",
        "path": "news",
        "listed": True,
    },
    "queue": [],
    "page_token": "p2",
}


class TestAChunkCarriesOneWalk:
    """A chunk is a carrier for the walk it names. On another
    walk, or a completed one, it does nothing — above all it never mints a
    walk, which would re-walk the whole tree once per stray chunk."""

    @pytest.mark.asyncio
    async def test_a_chunk_for_another_walk_is_dropped_without_a_provider_call(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-stale-chunk")
        _set_cursor(sync_conn, chain["src"], IN_FLIGHT)
        _enqueue_chunk(sync_conn, chain["ws"], chain["src"], "w-old")
        drive = ScriptedDrive([([_item("never")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and drive.calls == [], (
            "no provider call for a stale chunk"
        )
        src = _source_row(sync_conn, chain["src"])
        assert src["sync_checkpoint"] == IN_FLIGHT, "the row's walk is untouched"
        assert "never" not in [r[0] for r in _items(sync_conn, chain["ws"])]
        assert _jobs(sync_conn, "first_ingest_chunk")[0]["state"] == "succeeded"

    @pytest.mark.asyncio
    async def test_a_chunk_after_completion_does_not_start_a_new_walk(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-late-chunk")
        _set_cursor(sync_conn, chain["src"], {"v": 2, "walk": "w-done", "seen": 2})
        _enqueue_chunk(sync_conn, chain["ws"], chain["src"], "w-done")
        drive = ScriptedDrive([([_item("never")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and drive.calls == []
        assert _source_row(sync_conn, chain["src"])["sync_checkpoint"] == {
            "v": 2,
            "walk": "w-done",
            "seen": 2,
        }

    @pytest.mark.asyncio
    async def test_a_paused_source_ends_its_chain(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w6-paused-chain")
        _set_cursor(sync_conn, chain["src"], IN_FLIGHT)
        with sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE media_sources SET state = 'paused' WHERE id = %s",
                (chain["src"],),
            )
        sync_conn.commit()
        _enqueue_chunk(sync_conn, chain["ws"], chain["src"], "w-row")
        drive = ScriptedDrive([([_item("never")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and drive.calls == [], "a removed folder's chain stops"
        assert _source_row(sync_conn, chain["src"])["state"] == "paused"
        assert _jobs(sync_conn, "first_ingest_chunk")[0]["state"] == "succeeded"

    @pytest.mark.asyncio
    async def test_a_pre_v2_chain_in_flight_at_deploy_starts_over_from_its_chunk(
        self, world_db, sync_conn
    ):
        """The one-level chain still in flight at deploy has a chunk
        queued with no walk and a row with `next_sync_at` NULL. That chunk is
        the chain's only carrier, so it starts the walk over rather than being
        dropped as stale — which would leave the source silently dead."""
        chain = seed_workspace_chain(sync_conn, "w6-prev2-chunk")
        _set_cursor(
            sync_conn,
            chain["src"],
            {
                "v": 1,
                "current": {"id": "X", "name": "x"},
                "queue": [],
                "page_token": "p",
            },
        )
        _enqueue_chunk(
            sync_conn,
            chain["ws"],
            chain["src"],
            None,
            payload={"v": 1, "source_id": chain["src"], "page_token": "p"},
        )
        drive = ScriptedDrive([([_item("n2")], None)])
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and len(drive.calls) == 1
        start = drive.calls[0]["checkpoint"]
        assert start["v"] == 2 and start["walk"] and "current" not in start
        src = _source_row(sync_conn, chain["src"])
        assert not checkpoint_incomplete(src["sync_checkpoint"])
        assert src["next_sync_at"] is not None, "the walk completed and re-armed"
        assert "n2" in [r[0] for r in _items(sync_conn, chain["ws"])]

    @pytest.mark.asyncio
    async def test_a_cursor_moved_under_a_carrier_is_not_overwritten(
        self, world_db, sync_conn
    ):
        """The cursor write is a compare-and-swap against what the carrier
        read: a re-pick, a reset or a parallel carrier that moved it first wins,
        and this carrier writes nothing — not the cursor, not the rows, not a
        chunk."""
        chain = seed_workspace_chain(sync_conn, "w6-cas")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        other = {**IN_FLIGHT, "walk": "w-other"}

        def moved_under():
            _set_cursor(sync_conn, chain["src"], other)

        drive = ScriptedDrive([([_item("c1")], "tok-2")], on_call=moved_under)
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and len(drive.calls) == 1
        assert _source_row(sync_conn, chain["src"])["sync_checkpoint"] == other, (
            "the other carrier's cursor stands"
        )
        assert "c1" not in [r[0] for r in _items(sync_conn, chain["ws"])], (
            "no rows from the dropped carrier"
        )
        assert _jobs(sync_conn, "first_ingest_chunk") == [], "no chunk chained"


def _media_rows(conn, ws):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content_hash, source_id, state, category, folder_path, provider_file_ref,"
            "       file_size, thumbnail_url"
            "  FROM media_items WHERE workspace_id = %s ORDER BY content_hash",
            (ws,),
        )
        return [
            {
                "hash": r[0],
                "source_id": str(r[1]),
                "state": r[2],
                "category": r[3],
                "path": r[4],
                "ref": r[5],
                "size": r[6],
                "thumbnail": r[7],
            }
            for r in cur.fetchall()
        ]


def _second_source(conn, ws, name):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO media_sources (workspace_id, provider, config)"
            " VALUES (%s, 'gdrive', %s) RETURNING id",
            (
                ws,
                json.dumps(
                    {"v": 1, "folder_ref": uuid.uuid4().hex[:12], "folder_name": name}
                ),
            ),
        )
        sid = str(cur.fetchone()[0])
    conn.commit()
    return sid


async def _in_session(world_db, fn):
    engine = create_async_engine(async_url(world_db))
    try:
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            async with session.begin():
                return await fn(session)
    finally:
        await engine.dispose()


class TestMediaFollowsTheConnectedFolder:
    """The media row is the ENTITY (posting history and locks hang off it),
    never deleted. Removing a folder retires its media (`state = 'removed'`:
    out of the library, never drawn); picking the folder again revives it; and
    a connected folder that lists the same bytes ADOPTS the row — the same
    item, revived, with its new folder, label and path.
    Two connected folders that share bytes keep the first owner."""

    @pytest.mark.asyncio
    async def test_removing_a_folder_retires_its_media_and_a_re_pick_revives_it(
        self, world_db, sync_conn
    ):
        from src.services.target import media_sync as ms, provisioning

        chain = seed_workspace_chain(sync_conn, "w6-retire")
        assert _media_rows(sync_conn, chain["ws"])[0]["state"] == "available"

        async def remove(session):
            return await provisioning.pause_media_source(
                session, workspace_id=chain["ws"], source_id=chain["src"]
            )

        assert await _in_session(world_db, remove) is True
        assert {r["state"] for r in _media_rows(sync_conn, chain["ws"])} == {"removed"}

        async def repick(session):
            return await ms.rearm_after_connect(
                session, workspace_id=chain["ws"], source_id=chain["src"]
            )

        assert await _in_session(world_db, repick) == 1
        assert {r["state"] for r in _media_rows(sync_conn, chain["ws"])} == {
            "available"
        }

    @pytest.mark.asyncio
    async def test_a_connected_folder_that_lists_the_same_bytes_adopts_a_retired_row(
        self, world_db, sync_conn
    ):
        from src.services.target import provisioning

        chain = seed_workspace_chain(sync_conn, "w6-adopt")
        parent_rows = _media_rows(sync_conn, chain["ws"])
        assert len(parent_rows) == 1 and parent_rows[0]["source_id"] == str(
            chain["src"]
        )

        async def remove(session):
            return await provisioning.pause_media_source(
                session, workspace_id=chain["ws"], source_id=chain["src"]
            )

        await _in_session(world_db, remove)
        child = _second_source(sync_conn, chain["ws"], "news")
        _arm_source(sync_conn, child)
        _tick(sync_conn)
        same_bytes = _item("news-copy", h=parent_rows[0]["hash"])
        same_bytes["category"], same_bytes["folder_path"] = "news", "news/2026"
        wl, claimed = await _drive_cycle(
            world_db, ScriptedDrive([([same_bytes], None)])
        )
        assert claimed is True
        rows = _media_rows(sync_conn, chain["ws"])
        assert len(rows) == 1, "the same item, not a second row"
        assert rows[0]["source_id"] == child and rows[0]["state"] == "available"
        assert rows[0]["category"] == "news" and rows[0]["path"] == "news/2026"
        assert rows[0]["ref"] == "news-copy", (
            "the new folder's reference, so its walk follows the file"
        )

    @pytest.mark.asyncio
    async def test_the_same_bytes_in_two_connected_folders_stay_with_the_first(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-twoowners")
        first = _media_rows(sync_conn, chain["ws"])[0]
        other = _second_source(sync_conn, chain["ws"], "tips")
        _arm_source(sync_conn, other)
        _tick(sync_conn)
        dup = _item("dup", h=first["hash"])
        dup["category"], dup["folder_path"] = "tips", "tips"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([dup], None)]))
        assert claimed is True
        rows = _media_rows(sync_conn, chain["ws"])
        assert len(rows) == 1 and rows[0]["source_id"] == str(chain["src"])
        assert rows[0]["ref"] == first["ref"], "a connected owner keeps its file"

    @pytest.mark.asyncio
    async def test_a_remove_landing_mid_walk_keeps_the_rows_retired(
        self, world_db, sync_conn
    ):
        """The removed folder's own in-flight chunk must not land its page: the
        cursor CAS is fenced on `state <> 'paused'`, and a source never adopts
        its own retired rows."""
        chain = seed_workspace_chain(sync_conn, "w6-remove-midwalk")
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        first = _media_rows(sync_conn, chain["ws"])[0]

        def remove_between_phases():
            with sync_conn.cursor() as cur:
                cur.execute(
                    "UPDATE media_sources SET state = 'paused',"
                    " config = config || '{\"removed\": true}'::jsonb WHERE id = %s",
                    (chain["src"],),
                )
                cur.execute(
                    "UPDATE media_items SET state = 'removed'"
                    " WHERE workspace_id = %s AND source_id = %s AND state = 'available'",
                    (chain["ws"], chain["src"]),
                )
            sync_conn.commit()

        same_file = _item(first["ref"], h=first["hash"])
        same_file["category"], same_file["folder_path"] = "news", "news"
        drive = ScriptedDrive(
            [([same_file, _item("brand-new")], None)], on_call=remove_between_phases
        )
        wl, claimed = await _drive_cycle(world_db, drive)
        assert claimed is True and len(drive.calls) == 1
        rows = _media_rows(sync_conn, chain["ws"])
        assert {r["state"] for r in rows} == {"removed"}, (
            "the retired rows stay retired"
        )
        assert "brand-new" not in [r["ref"] for r in rows], "the page did not land"
        src = _source_row(sync_conn, chain["src"])
        assert src["state"] == "paused" and src["sync_checkpoint"] is None

    @pytest.mark.asyncio
    async def test_a_removed_source_with_available_media_is_reconciled_by_the_next_walk(
        self, world_db, sync_conn
    ):
        """A removed parent can keep its rows `available` (the source is
        marked, its media is not); a connected subfolder listing the same bytes
        would then sync to nothing. The next walk in the workspace (here the
        subfolder's, however it was started — Sync Now, the schedule, a pick)
        retires them first and adopts what it lists; what it does not list
        stays retired."""
        chain = seed_workspace_chain(sync_conn, "w6-predeploy")
        first = _media_rows(sync_conn, chain["ws"])[0]
        # The source is marked removed and its media is not, plus a
        # second file only the parent's root ever held.
        with sync_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " VALUES (%s, %s, 'hash-root-only', 'root.jpg', 'image', 'ref-root')",
                (chain["ws"], chain["src"]),
            )
            cur.execute(
                "UPDATE media_sources SET state = 'paused',"
                " config = config || '{\"removed\": true}'::jsonb WHERE id = %s",
                (chain["src"],),
            )
        sync_conn.commit()
        assert {r["state"] for r in _media_rows(sync_conn, chain["ws"])} == {
            "available"
        }
        child = _second_source(sync_conn, chain["ws"], "news")
        _arm_source(sync_conn, child)
        _tick(sync_conn)
        same_file = _item("news-ref", h=first["hash"])
        same_file["category"], same_file["folder_path"] = "news", "news"
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([same_file], None)]))
        assert claimed is True
        rows = {r["hash"]: r for r in _media_rows(sync_conn, chain["ws"])}
        assert len(rows) == 2
        adopted, root_only = rows[first["hash"]], rows["hash-root-only"]
        assert adopted["source_id"] == child and adopted["state"] == "available"
        assert adopted["category"] == "news" and adopted["ref"] == "news-ref"
        assert root_only["state"] == "removed" and root_only["source_id"] == str(
            chain["src"]
        ), "what no connected folder lists stays retired under the removed one"

    @pytest.mark.asyncio
    async def test_a_connected_folders_walk_revives_its_own_row_found_retired(
        self, world_db, sync_conn
    ):
        """A row retired under a CONNECTED folder is an anomaly (a reconcile
        racing a re-pick); the folder's own walk heals it, even when the file
        is otherwise unchanged."""
        chain = seed_workspace_chain(sync_conn, "w6-selfheal")
        first = _media_rows(sync_conn, chain["ws"])[0]
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE media_items SET state = 'removed' WHERE content_hash = %s",
                (first["hash"],),
            )
        sync_conn.commit()
        _arm_source(sync_conn, chain["src"])
        _tick(sync_conn)
        unchanged = _item(first["ref"], h=first["hash"])
        unchanged["category"], unchanged["folder_path"] = (
            first["category"],
            first["path"],
        )
        wl, claimed = await _drive_cycle(world_db, ScriptedDrive([([unchanged], None)]))
        assert claimed is True
        rows = _media_rows(sync_conn, chain["ws"])
        assert len(rows) == 1 and rows[0]["state"] == "available"
        assert rows[0]["source_id"] == str(chain["src"])


def _states(conn, ws):
    """Every row's state in the workspace, by ref (`_media_rows`)."""
    return {r["ref"]: r["state"] for r in _media_rows(conn, ws)}


def _insert_row(conn, ws, src, ref, *, state="available"):
    """A media row landed outside any walk, as the seeded chain's is. The
    commit first ends whatever the connection had open, so the row's
    `created_at` is the time of this call, not of an earlier read."""
    conn.commit()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO media_items (workspace_id, source_id, content_hash,"
            " file_name, media_kind, provider_file_ref, state)"
            " VALUES (%s, %s, %s, %s, 'image', %s, %s)",
            (ws, src, f"hash-{ref}", f"{ref}.jpg", ref, state),
        )
    conn.commit()


async def _walk(world_db, sync_conn, src, drive, *, jobs_to_run=1):
    """Arm the source, let the clock mint its sync, and run `jobs_to_run`
    bulk claims: one per page of the walk."""
    _arm_source(sync_conn, src)
    _tick(sync_conn)
    for _ in range(jobs_to_run):
        await _drive_cycle(world_db, drive)


#: What the Drive adapter's last cursor says after a walk that skipped nothing
#: (`drive_adapter.walk_saw_whole_tree`). A scripted walk says it only where a
#: test means it, so every other scripted walk judges nothing.
_WHOLE = {"whole": True}


async def _whole_walk(world_db, sync_conn, src, items):
    """One single-page walk of *src* that saw the whole tree, listing *items*."""
    await _walk(world_db, sync_conn, src, ScriptedDrive([(items, None)], final=_WHOLE))


#: The publish's byte caps. The gate pins the comparison (a file AT the cap
#: posts, one byte past it never can); the numbers are pinned beside the
#: worker's fetch (`tests/src/test_worker.py`).
_IMAGE_CAP = vocabulary.PUBLISH_MAX_BYTES["image"]
_VIDEO_CAP = vocabulary.PUBLISH_MAX_BYTES["video"]


class TestTheSyncRetiresWhatThePublishCanNeverFetch:
    """A Drive file the publish can never fetch — deleted from Drive
    after it synced, or over the publish's byte cap — stalled its folder:
    every slot redrew it until someone tapped Skip. The sync, where Drive's
    state enters, records each file's size, lands a file over the cap
    `unsupported`, and a walk that saw the whole tree tombstones what it no
    longer lists (`missing`). The draw takes `available` rows only."""

    @pytest.mark.asyncio
    async def test_the_listings_size_lands_on_the_row(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w6-size")
        drive = ScriptedDrive([([_item("s1", size=1234), _item("s2")], None)])
        await _walk(world_db, sync_conn, chain["src"], drive)
        sizes = {r["ref"]: r["size"] for r in _media_rows(sync_conn, chain["ws"])}
        assert sizes["s1"] == 1234
        assert sizes["s2"] is None, "an adapter that states no size leaves it NULL"

    @pytest.mark.asyncio
    async def test_a_relisting_that_states_no_size_keeps_the_stored_size(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-size-kept")
        drive = ScriptedDrive([([_item("s1", size=1234)], None)])
        await _walk(world_db, sync_conn, chain["src"], drive)
        drive = ScriptedDrive([([_item("s1")], None)])
        await _walk(world_db, sync_conn, chain["src"], drive)
        rows = {r["ref"]: r for r in _media_rows(sync_conn, chain["ws"])}
        assert (rows["s1"]["state"], rows["s1"]["size"]) == ("available", 1234)

    @pytest.mark.asyncio
    async def test_a_file_over_the_publish_cap_lands_unsupported(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-cap")
        page = [
            _item("img-at-cap", size=_IMAGE_CAP),
            _item("img-over", size=_IMAGE_CAP + 1),
            _item("vid-at-cap", kind="video", size=_VIDEO_CAP),
            _item("vid-over", kind="video", size=_VIDEO_CAP + 1),
        ]
        await _walk(world_db, sync_conn, chain["src"], ScriptedDrive([(page, None)]))
        states = _states(sync_conn, chain["ws"])
        assert {item["ref"]: states[item["ref"]] for item in page} == {
            "img-at-cap": "available",
            "img-over": "unsupported",
            "vid-at-cap": "available",
            "vid-over": "unsupported",
        }, "the publish refuses past its cap, per kind; a file AT the cap posts"

    @pytest.mark.asyncio
    async def test_a_row_synced_before_sizes_were_kept_is_judged_when_next_listed(
        self, world_db, sync_conn
    ):
        """Every row synced before has no size. The next walk that lists
        it records the size and, past the cap, takes it out of the draw."""
        chain = seed_workspace_chain(sync_conn, "w6-judged")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        assert (seeded["state"], seeded["size"]) == ("available", None)
        same_file = _item(seeded["ref"], h=seeded["hash"], size=_IMAGE_CAP + 1)
        await _walk(
            world_db, sync_conn, chain["src"], ScriptedDrive([([same_file], None)])
        )
        [after] = _media_rows(sync_conn, chain["ws"])
        assert (after["state"], after["size"]) == ("unsupported", _IMAGE_CAP + 1)

    @pytest.mark.asyncio
    async def test_a_complete_walk_tombstones_what_it_no_longer_lists(
        self, world_db, sync_conn
    ):
        """The first whole walk judges nothing, since no whole walk came
        before it. Each one after tombstones what it and the one before both
        missed."""
        chain = seed_workspace_chain(sync_conn, "w6-tomb")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("t1"), _item("t2")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "t1": "available",
            "t2": "available",
        }, "one whole walk missed the seeded file: nothing is judged yet"
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("t1")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "t1": "available",
            "t2": "available",
        }, "two whole walks missed the seeded file, one missed t2"
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("t1")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "t1": "available",
            "t2": "missing",
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("case", ["moved_inside_the_tree", "trashed_and_restored"])
    async def test_a_file_one_whole_walk_missed_is_not_tombstoned(
        self, world_db, sync_conn, case
    ):
        """A file that still exists can miss one whole walk: moved from a
        folder the walk had not reached into one it had already listed, or
        trashed and restored across the walk's end. One miss judges nothing,
        so a planned story on the file does not expire, and the next walk
        lists it as the same row."""
        chain = seed_workspace_chain(sync_conn, f"w6-one-miss-{case}")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        kept = _item(seeded["ref"], h=seeded["hash"])
        await _whole_walk(world_db, sync_conn, chain["src"], [kept, _item("f1")])
        await _whole_walk(world_db, sync_conn, chain["src"], [kept])
        assert _states(sync_conn, chain["ws"])["f1"] == "available", (
            "one whole walk missed a file that still exists: not judged"
        )
        back = _item("f1")
        if case == "moved_inside_the_tree":
            back["category"], back["folder_path"] = "later", "later"
        await _whole_walk(world_db, sync_conn, chain["src"], [kept, back])
        [row] = [r for r in _media_rows(sync_conn, chain["ws"]) if r["ref"] == "f1"]
        assert (row["state"], row["category"], row["path"]) == (
            "available",
            back.get("category"),
            back.get("folder_path"),
        )

    @pytest.mark.asyncio
    async def test_an_over_cap_file_deleted_from_drive_ends_missing(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-tomb-over-cap")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        drive = ScriptedDrive([([_item("big", size=_IMAGE_CAP + 1)], None)])
        await _walk(world_db, sync_conn, chain["src"], drive)
        assert _states(sync_conn, chain["ws"])["big"] == "unsupported"
        for _ in range(2):
            await _whole_walk(world_db, sync_conn, chain["src"], [_item("t1")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "big": "missing",
            "t1": "available",
        }, "an over-cap file deleted from Drive is absent like any other"

    @pytest.mark.asyncio
    async def test_a_whole_walk_leaves_an_unlisted_retired_row_retired(
        self, world_db, sync_conn
    ):
        """The tombstone moves `available` and `unsupported` rows and nothing
        else. A row found retired under a connected folder (the anomaly of a
        reconcile racing a re-pick) that whole walks do not list stays
        `removed`, for a re-pick to revive, rather than turning `missing`."""
        chain = seed_workspace_chain(sync_conn, "w6-tomb-retired")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE media_items SET state = 'removed' WHERE content_hash = %s",
                (seeded["hash"],),
            )
        sync_conn.commit()
        for _ in range(2):
            await _whole_walk(world_db, sync_conn, chain["src"], [_item("t1")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "removed",
            "t1": "available",
        }

    @pytest.mark.asyncio
    async def test_a_tombstoned_file_listed_again_comes_back(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w6-back")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        for _ in range(2):
            await _whole_walk(world_db, sync_conn, chain["src"], [_item("b1")])
        assert _states(sync_conn, chain["ws"])[seeded["ref"]] == "missing"
        again = _item(seeded["ref"], h=seeded["hash"])
        await _whole_walk(world_db, sync_conn, chain["src"], [again, _item("b1")])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "b1": "available",
        }, "restored in Drive and listed again: the same item, drawable again"

    @pytest.mark.asyncio
    async def test_a_deleted_twins_row_is_adopted_by_the_twin_still_listed(
        self, world_db, sync_conn
    ):
        """Identical bytes twice in one folder are one row, under the reference
        listed first. Deleting that file leaves the row `missing` once two
        whole walks have missed it, and the next walk adopts it under the
        twin."""
        chain = seed_workspace_chain(sync_conn, "w6-twin")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        twin_a = _item("twin-a", h="hash-twin")
        twin_b = _item("twin-b", h="hash-twin")
        drive = ScriptedDrive([([twin_a, twin_b], None)])
        await _walk(world_db, sync_conn, chain["src"], drive)
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "twin-a": "available",
        }
        # twin-a is deleted from Drive; twin-b stays.
        for _ in range(2):
            await _whole_walk(world_db, sync_conn, chain["src"], [twin_b])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "twin-a": "missing",
        }
        await _whole_walk(world_db, sync_conn, chain["src"], [twin_b])
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "twin-b": "available",
        }, "the same row, under the reference still in the folder"

    @pytest.mark.asyncio
    async def test_a_file_two_connected_folders_list_keeps_one_owner(
        self, world_db, sync_conn
    ):
        """One Drive file reachable from two connected folders (two parents,
        or a folder connected inside another) keeps its first owner while
        that folder still lists it: four whole walks, alternating between the
        folders, and no owner flip."""
        chain = seed_workspace_chain(sync_conn, "w6-two-parents")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        other = _second_source(sync_conn, chain["ws"], "tips")
        here = _item(seeded["ref"], h=seeded["hash"])
        there = _item(seeded["ref"], h=seeded["hash"])
        there["category"], there["folder_path"] = "tips", ""
        owners = []
        for src, item in ((chain["src"], here), (other, there)) * 2:
            await _whole_walk(world_db, sync_conn, src, [item])
            [row] = _media_rows(sync_conn, chain["ws"])
            owners.append(row["source_id"])
        assert owners == [str(chain["src"])] * 4, (
            "the first owner keeps a file it still lists"
        )

    @pytest.mark.asyncio
    async def test_a_file_moved_to_another_connected_folder_is_adopted_there(
        self, world_db, sync_conn
    ):
        """A move keeps the Drive id. The old folder's whole walk misses the
        file once, which judges nothing, and the new folder's walk takes the
        live row over by that id, because a whole walk of the old folder has
        missed it. The file never passes through `missing`, and the
        old folder's walks no longer judge it."""
        chain = seed_workspace_chain(sync_conn, "w6-moved")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        other = _second_source(sync_conn, chain["ws"], "tips")
        listed = _item(seeded["ref"], h=seeded["hash"])
        await _whole_walk(world_db, sync_conn, chain["src"], [listed, _item("kept")])
        # The file moves to the other connected folder.
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("kept")])
        assert _states(sync_conn, chain["ws"])[seeded["ref"]] == "available", (
            "one whole walk of the old folder missed it: not judged"
        )
        moved = _item(seeded["ref"], h=seeded["hash"])
        moved["category"], moved["folder_path"] = "tips", ""
        await _walk(world_db, sync_conn, other, ScriptedDrive([([moved], None)]))
        rows = {r["hash"]: r for r in _media_rows(sync_conn, chain["ws"])}
        adopted = rows[seeded["hash"]]
        assert (adopted["source_id"], adopted["state"]) == (other, "available")
        assert (adopted["ref"], adopted["category"], adopted["path"]) == (
            seeded["ref"],
            "tips",
            "",
        )
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("kept")])
        assert _states(sync_conn, chain["ws"])[seeded["ref"]] == "available", (
            "the new folder's row: the old folder's walks no longer judge it"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "case, final",
        [
            ("silent", {}),
            ("truncated", {**_WHOLE, "truncated": True}),
            ("partial", {**_WHOLE, "partial": True}),
        ],
    )
    async def test_a_walk_not_known_to_be_whole_tombstones_nothing(
        self, world_db, sync_conn, case, final
    ):
        """An adapter that does not say `whole` (silent), or says a skip
        beside it, saw part of the tree at best: nothing is judged, even
        after a whole walk that missed the same file."""
        chain = seed_workspace_chain(sync_conn, f"w6-notwhole-{case}")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("q1")])
        drive = ScriptedDrive([([_item("q1")], None)], final=final)
        await _walk(world_db, sync_conn, chain["src"], drive)
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "q1": "available",
        }

    @pytest.mark.asyncio
    async def test_a_partial_walk_between_two_whole_ones_keeps_the_two_walk_rule(
        self, world_db, sync_conn
    ):
        """A partial walk judges nothing and is not a whole walk's start: the
        next whole walk still judges against the whole walk before the partial
        one, so a file one whole walk missed stays."""
        chain = seed_workspace_chain(sync_conn, "w6-partial-between")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        kept = _item(seeded["ref"], h=seeded["hash"])
        await _whole_walk(world_db, sync_conn, chain["src"], [kept, _item("f1")])
        await _walk(
            world_db,
            sync_conn,
            chain["src"],
            ScriptedDrive([([kept], None)], final={"partial": True}),
        )
        await _whole_walk(world_db, sync_conn, chain["src"], [kept])
        assert _states(sync_conn, chain["ws"])["f1"] == "available"

    @pytest.mark.asyncio
    async def test_a_file_deleted_before_a_whole_walk_is_retired_across_a_partial_one(
        self, world_db, sync_conn
    ):
        """A partial walk carries the last whole walk's start on, so a file
        two whole walks missed is retired even with a partial walk between
        them."""
        chain = seed_workspace_chain(sync_conn, "w6-partial-carry")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        kept = _item(seeded["ref"], h=seeded["hash"])
        await _walk(
            world_db,
            sync_conn,
            chain["src"],
            ScriptedDrive([([kept, _item("gone")], None)]),
        )
        await _whole_walk(world_db, sync_conn, chain["src"], [kept])
        await _walk(
            world_db,
            sync_conn,
            chain["src"],
            ScriptedDrive([([kept], None)], final={"partial": True}),
        )
        await _whole_walk(world_db, sync_conn, chain["src"], [kept])
        assert _states(sync_conn, chain["ws"])["gone"] == "missing"

    @pytest.mark.asyncio
    async def test_a_row_listed_on_an_earlier_page_of_the_walk_is_kept(
        self, world_db, sync_conn
    ):
        """A walk spans chunks, one page each in its own transaction: what an
        earlier page listed stays, and what no page listed goes."""
        chain = seed_workspace_chain(sync_conn, "w6-pages")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        _insert_row(sync_conn, chain["ws"], chain["src"], "old-unlisted")
        first_page = [_item(seeded["ref"], h=seeded["hash"])]
        for _ in range(2):
            drive = ScriptedDrive(
                [(first_page, "tok-2"), ([_item("m2")], None)], final=_WHOLE
            )
            await _walk(world_db, sync_conn, chain["src"], drive, jobs_to_run=2)
            assert len(drive.calls) == 2, "two pages, two chunks"
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "m2": "available",
            "old-unlisted": "missing",
        }

    @pytest.mark.asyncio
    async def test_a_row_landed_after_the_walk_began_is_not_tombstoned(
        self, world_db, sync_conn
    ):
        """The device-native drop relay lands a row outside any walk. A walk
        that listed the folder before the upload and completes after it must
        not tombstone the drop: only what predates the last whole walk is
        judged."""
        chain = seed_workspace_chain(sync_conn, "w6-race")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        await _whole_walk(world_db, sync_conn, chain["src"], [_item("r1")])

        def relay_lands_a_drop():
            _insert_row(sync_conn, chain["ws"], chain["src"], "dropped")

        drive = ScriptedDrive(
            [([_item("r1")], None)], on_call=relay_lands_a_drop, final=_WHOLE
        )
        await _walk(world_db, sync_conn, chain["src"], drive)
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "r1": "available",
            "dropped": "available",
        }, "missed by two whole walks: tombstoned; landed during the second: kept"

    @pytest.mark.asyncio
    async def test_a_walk_minted_without_a_start_time_tombstones_nothing(
        self, world_db, sync_conn
    ):
        """A walk in flight at the deploy carries no start time: it finishes
        without judging anything, and the next walk does the judging."""
        chain = seed_workspace_chain(sync_conn, "w6-nostart")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        _set_cursor(sync_conn, chain["src"], IN_FLIGHT)
        _enqueue_chunk(sync_conn, chain["ws"], chain["src"], IN_FLIGHT["walk"])
        drive = ScriptedDrive([([_item("n1")], None)], final=_WHOLE)
        await _drive_cycle(world_db, drive)
        assert len(drive.calls) == 1 and not checkpoint_incomplete(
            _source_row(sync_conn, chain["src"])["sync_checkpoint"]
        ), "the walk completed"
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "available",
            "n1": "available",
        }

    @pytest.mark.asyncio
    async def test_a_re_pick_revives_retired_rows_but_not_a_tombstone(
        self, world_db, sync_conn
    ):
        """`removed` is the folder's retirement, and a re-pick undoes it;
        `missing` is the file's own absence, and only a listing undoes that."""
        chain = seed_workspace_chain(sync_conn, "w6-repick")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        for _ in range(2):
            await _whole_walk(world_db, sync_conn, chain["src"], [_item("k1")])
        assert _states(sync_conn, chain["ws"])[seeded["ref"]] == "missing"
        _insert_row(sync_conn, chain["ws"], chain["src"], "retired", state="removed")
        assert await _rearm(world_db, chain["ws"], chain["src"]) is True
        assert _states(sync_conn, chain["ws"]) == {
            seeded["ref"]: "missing",
            "k1": "available",
            "retired": "available",
        }

    @pytest.mark.asyncio
    async def test_a_listing_never_moves_the_stamp_backwards(self, world_db, sync_conn):
        """now() is a transaction's start: a writer through this upsert that
        opened before a walk and lands after a page re-stamped the row would
        write an older stamp. The stamp is monotonic, so the newer one
        stands."""
        chain = seed_workspace_chain(sync_conn, "w6-monotonic")
        [seeded] = _media_rows(sync_conn, chain["ws"])
        with sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE media_items SET last_listed_at = now() + interval '1 hour'"
                " WHERE workspace_id = %s AND content_hash = %s"
                " RETURNING last_listed_at",
                (chain["ws"], seeded["hash"]),
            )
            newer = cur.fetchone()[0]
        sync_conn.commit()
        same_file = _item(seeded["ref"], h=seeded["hash"])
        await _walk(
            world_db, sync_conn, chain["src"], ScriptedDrive([([same_file], None)])
        )
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT last_listed_at FROM media_items"
                " WHERE workspace_id = %s AND content_hash = %s",
                (chain["ws"], seeded["hash"]),
            )
            stamp = cur.fetchone()[0]
        sync_conn.commit()
        assert stamp == newer, "the newer stamp stands"


def _thumbnail_links(conn, ws):
    return {r["ref"]: r["thumbnail"] for r in _media_rows(conn, ws)}


class TestTheThumbnailLinkReachesTheColumn:
    """The sync stores the provider's thumbnail link in
    `media_items.thumbnail_url`, which only the thumbnail route reads. The
    link is short-lived, so each listing's replaces the stored one, and a
    listing without one clears it. Asserted at the database: a key carried as
    far as the INSERT and dropped there looks the same from the seam."""

    LINK = "https://lh3.googleusercontent.com/drive-storage/thumb-1=s220"
    NEXT = "https://lh3.googleusercontent.com/drive-storage/thumb-2=s220"

    @pytest.mark.asyncio
    async def test_a_listed_link_lands_and_an_unlisted_one_stays_null(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-thumb")
        page = [_item("t1") | {"thumbnail_link": self.LINK}, _item("t2")]
        await _walk(world_db, sync_conn, chain["src"], ScriptedDrive([(page, None)]))
        links = _thumbnail_links(sync_conn, chain["ws"])
        assert links["t1"] == self.LINK
        assert links["t2"] is None

    @pytest.mark.asyncio
    async def test_each_listing_replaces_the_link_and_one_without_clears_it(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w6-thumb-moves")
        for listed in (self.LINK, self.NEXT, None):
            item = _item("t1")
            if listed is not None:
                item["thumbnail_link"] = listed
            await _walk(
                world_db, sync_conn, chain["src"], ScriptedDrive([([item], None)])
            )
            assert _thumbnail_links(sync_conn, chain["ws"])["t1"] == listed

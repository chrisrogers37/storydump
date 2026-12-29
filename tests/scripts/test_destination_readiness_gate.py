"""Destination readiness on the mix resource, under the actual runtime roles.

Destination readiness and its contract, read through
`versioned_mix.resource` as `svc_ingress` and `svc_worker` against the replayed
schema: a converted mix, and the past-posts capability injected the way only tests
inject it. Every scenario is a world here: A's history
On beside B's history Off with no Drive, a handle-only B, a shared Drive, a
moved B, all sources Off, no source at all, a reauth-required B and a
partial-coverage past-posts source that is also ready. Tenancy is proven rather than
assumed: another workspace is seeded beside this one.

Beyond those, states no service reaches are built as owner fixtures: a past-posts source
also assigned to a second destination, or with its own assignment retired; a
handle reference with a grant on file; a stalled history and a failed folder.
The resource's own additions are pinned too: the exact key sets of the wire
shape, `media_count` and `indexed`, the protocol-1 shape that gained nothing,
`past_posts_available`, and the statement budget of one GET.
"""

import asyncio
import json
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from src.exceptions.mix import MixInvalid
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    category_mix,
    content_runway,
    instagram_sync,
    scheduler,
    source_policy,
    tenant_resolution,
    versioned_mix,
    workspaces,
)
from src.services.target.instagram_sources import ensure_past_posts_source
from src.services.target.unit_of_work import unit_of_work
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_instagram_sources_gate as foundation
from tests.scripts import test_versioned_mix_gate as mix_gate
from tests.scripts.conftest import seed_workspace_chain
from tests.scripts.test_candidate_selection_gate import metadata
from tests.scripts.test_instagram_progress_gate import RecordedExecutor
from tests.scripts.test_source_suitability_gate import activate

past_posts_engine = foundation.past_posts_engine
origin = foundation.origin
#: The API's own login (`svc_ingress`), for the test that reads over HTTP.
ingress = mix_gate.ingress
pytestmark = [pytest.mark.integration, pytest.mark.slow]

REMOVED = "UPDATE media_sources SET config=config || '{\"removed\": true}'::jsonb"


def add_account(sync_conn, chain, ref, handle, *, credential=True, display_name=None):
    """A destination in *chain*'s workspace, as the migration actor, with its
    own `ig_login` grant unless told otherwise. Committed on its own, so the
    listed order (oldest first) is the order of these calls."""
    with sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ig_accounts (workspace_id, provider_account_ref, handle,"
            " display_name) VALUES (%s, %s, %s, %s) RETURNING id::text",
            (chain["ws"], ref, handle, display_name),
        )
        account = cur.fetchone()[0]
        if credential:
            cur.execute(
                "INSERT INTO oauth_credentials (workspace_id, ig_account_id,"
                " provider, encrypted_payload)"
                " VALUES (%s, %s, 'ig_login', 'test-ciphertext')",
                (chain["ws"], account),
            )
    sync_conn.commit()
    return account


def owner_write(sync_conn, sql, *params):
    """A fixture change as the migration actor, for a state no service reaches
    (an assignment of one past-posts source to a second destination, a source whose
    folder is gone). Committed on its own."""
    with sync_conn.cursor() as cur:
        cur.execute(sql, params)
    sync_conn.commit()


def age(sync_conn, source_id, *, days=3):
    """*source_id*'s progress anchors, its creation and the audit of its use
    epoch, *days* in the past: a disposable fixture aged the way the progress
    gate ages one, with no clock mocked. Three days is past the two-interval
    budget (`media_sync.BASELINE_SECONDS`), so an indexing history stalls."""
    owner_write(
        sync_conn,
        "UPDATE media_sources SET created_at = now() - make_interval(days => %s)"
        " WHERE id = %s",
        days,
        source_id,
    )
    owner_write(
        sync_conn,
        "UPDATE audit_events SET created_at = now() - make_interval(days => %s)"
        " WHERE entity_kind = 'instagram_source' AND entity_id = %s",
        days,
        source_id,
    )


async def history(engine, chain, account, *, enabled):
    """*account*'s own past-posts source, created Off as a new connection lands it."""
    async with obs.uow(engine, chain) as conn:
        source = await ensure_past_posts_source(
            conn,
            workspace_id=str(chain["ws"]),
            origin_ig_account_id=account,
            authorization=foundation.authorization(),
            capability=foundation.capability(),
        )
        if enabled:
            await ratio(conn, chain, source["source_id"], 1)
    return source


async def ratio(conn, chain, source_id, value):
    await conn.execute(
        text(
            "INSERT INTO category_post_case_mix(workspace_id,source_id,category,ratio)"
            " VALUES(:ws,:sid,'synthetic',:ratio)"
            " ON CONFLICT (workspace_id,source_id)"
            " WHERE effective_to IS NULL AND source_id IS NOT NULL"
            " DO UPDATE SET ratio=EXCLUDED.ratio"
        ),
        {"ws": str(chain["ws"]), "sid": str(source_id), "ratio": value},
    )


async def inventory(conn, chain, tag, n):
    """*n* more available items in the chain's Drive folder. The chain's own
    item has a live intent for the chain's account, so it is no candidate for
    that account, only for the others."""
    await conn.execute(
        text(
            "INSERT INTO media_items(workspace_id,source_id,content_hash,"
            "provider_file_ref,file_name,media_kind)"
            " SELECT :ws,:sid,:tag||n,:tag||n,'r.jpg','image'"
            " FROM generate_series(1,CAST(:n AS integer)) n"
        ),
        {"ws": str(chain["ws"]), "sid": str(chain["src"]), "tag": tag, "n": n},
    )


async def write(engine, chain, sql, **params):
    async with obs.uow(engine, chain) as conn:
        await conn.execute(text(sql), {"ws": str(chain["ws"]), **params})


async def read(engine, chain, *, capability=True):
    """The mix resource as the API reads it, the past-posts capability injected
    the way only tests inject it, unless told otherwise."""
    async with obs.uow(engine, chain) as conn:
        if capability:
            conn.info["past_posts_capability"] = foundation.capability()
        return await versioned_mix.resource(conn, workspace_id=str(chain["ws"]))


def by_account(view):
    return {d["account_id"]: d for d in view["destinations"]}


def verdict(destination):
    return destination["state"], destination["tone"], destination["remedy"]


def entry(view, account, source_id):
    return next(
        s for s in by_account(view)[account]["sources"] if s["source_id"] == source_id
    )


def incomplete(account, state, remedy):
    return {"account_id": account, "state": state, "remedy": remedy}


def checkpoint(generation, **fields):
    """A saved sync checkpoint as `_land` writes one: a typed envelope of the
    counted generation, whose recent lane recorded a batch committed just now.
    *fields* replaces whole top-level fields of it, so a malformed shape is that
    one well-formed envelope with one field wrong, and a finished scan is the
    same envelope with its lanes complete."""
    saved = {
        "v": 1,
        "type": "instagram_past_posts_sync",
        "generation_id": generation,
        "revision": 1,
        "next_lane": "recent",
        "next_metadata": "recent",
        "recent": {"complete": False, "checkpoint": {}},
        "history": {"complete": False, "checkpoint": {}},
        "pending_helpers": [],
        "deferred_helpers": [],
        "progress": {
            "recent": {"last_committed_at": datetime.now(timezone.utc).isoformat()}
        },
        **fields,
    }
    return json.dumps(saved)


async def test_a_history_on_and_b_history_off_without_drive(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    mine, item = await metadata(past_posts_engine, origin)
    b = add_account(
        sync_conn, origin, "acct-readiness-b", "example_b", display_name="Example B"
    )
    theirs = await history(past_posts_engine, origin, b, enabled=False)
    await write(
        past_posts_engine, origin, REMOVED + " WHERE id=:sid", sid=origin["src"]
    )
    view = await read(past_posts_engine, origin)
    assert view["past_posts_available"] is True
    rows = {r["source_id"]: r for r in view["rows"]}
    assert list(rows) == [mine["source_id"], theirs["source_id"]]
    assert (
        rows[mine["source_id"]]["media_count"],
        rows[mine["source_id"]]["indexed"],
    ) == (1, 1)
    # Nothing observed yet: an unknown count, not zero.
    assert (
        rows[theirs["source_id"]]["media_count"],
        rows[theirs["source_id"]]["indexed"],
    ) == (0, None)
    assert [d["account_id"] for d in view["destinations"]] == [a, b]
    da, db = by_account(view)[a], by_account(view)[b]
    assert verdict(da) == ("ready", "active", None)
    assert (da["candidates"], da["eligible"], da["handle"]) == (1, 0, None)
    assert da["display_name"] is None
    # A's past-posts source cannot complete B's setup; B's own history is Off.
    assert verdict(db) == ("no_assignable_source", "attention", "enable_history")
    assert (db["candidates"], db["handle"]) == (0, "example_b")
    assert db["display_name"] == "Example B"
    assert [s["assignable"] for s in da["sources"]] == [True, False]
    assert [s["assignable"] for s in db["sources"]] == [False, True]
    # Metadata matches, not yet verified for posting: the two counts differ.
    held = entry(view, a, mine["source_id"])
    assert (held["candidates"], held["eligible"]) == (1, 0)
    assert held["effective_share"] == "1"
    assert entry(view, b, mine["source_id"])["effective_share"] == "0"
    assert view["guidance"] == {
        "active": 2,
        "ready": 1,
        "intentional": None,
        "incomplete": [incomplete(b, "no_assignable_source", "enable_history")],
    }

    # B's history On: indexing, with nothing observed yet. Never A's supply.
    async with obs.uow(past_posts_engine, origin) as conn:
        await ratio(conn, origin, theirs["source_id"], 1)
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[b]) == ("indexing", "progress", None)
    assert verdict(by_account(view)[a]) == ("ready", "active", None)
    own = entry(view, b, theirs["source_id"])
    assert own["indexing"] and own["candidates"] == 0 and not own["stalled"]
    assert entry(view, b, mine["source_id"])["candidates"] == 0

    # B's history removed: nothing of B's to enable, so a source is the remedy.
    await write(
        past_posts_engine, origin, REMOVED + " WHERE id=:sid", sid=theirs["source_id"]
    )
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[b]) == (
        "no_assignable_source",
        "attention",
        "add_source",
    )


async def test_a_handle_only_destination_needs_connection_and_a_dead_grant_reconnect(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    b = add_account(
        sync_conn, origin, "manual:example_b", "example_b", credential=False
    )
    c = add_account(sync_conn, origin, "acct-readiness-c", "example_c")
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "handle-", 2)
    view = await read(past_posts_engine, origin)
    assert view["past_posts_available"] is True and view["rows"][0]["indexed"] is None
    assert view["rows"][0]["media_count"] == 3
    d = by_account(view)
    assert verdict(d[a]) == verdict(d[c]) == ("ready", "active", None)
    assert (d[a]["candidates"], d[c]["candidates"]) == (2, 3)
    # A folder's files are counted, and none is named: the example is a past post.
    assert all(x["possible_match"] is None for x in view["destinations"])
    # A connection is owed by a handle-only destination, whatever it could draw.
    assert verdict(d[b]) == ("needs_connection", "attention", "connect")
    assert d[b]["candidates"] == 3

    # One item locked for C alone: the reason it would give, were its grant usable.
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_locks(workspace_id,ig_account_id,media_item_id,kind,expires_at)"
        " SELECT :ws,:acct,id,'recent',now()+interval '1 day' FROM media_items"
        " WHERE workspace_id=:ws AND provider_file_ref='handle-1'",
        acct=c,
    )
    locked = {"reason": "locked", "count": 1}
    own = by_account(await read(past_posts_engine, origin))[c]["sources"][0]
    assert (own["candidates"], own["leading_exclusion"]) == (2, locked)
    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET state='reauth_required' WHERE id=:id",
        id=c,
    )
    view = await read(past_posts_engine, origin)
    d = by_account(view)
    assert verdict(d[c]) == ("needs_reconnect", "attention", "reconnect")
    # Nothing can be posted to it: no supply shows, nor a reason of a source's own.
    assert d[c]["candidates"] == d[c]["eligible"] == 0
    assert [
        (s["candidates"], s["effective_share"], s["leading_exclusion"])
        for s in d[c]["sources"]
    ] == [(0, "0", None)]
    assert view["guidance"] == {
        "active": 3,
        "ready": 1,
        "intentional": None,
        "incomplete": [
            incomplete(b, "needs_connection", "connect"),
            incomplete(c, "needs_reconnect", "reconnect"),
        ],
    }

    # The account active again, its own credential revoked: still its grant.
    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET state='active' WHERE id=:id",
        id=c,
    )
    await write(
        past_posts_engine,
        origin,
        "UPDATE oauth_credentials SET state='revoked' WHERE ig_account_id=:id",
        id=c,
    )
    d = by_account(await read(past_posts_engine, origin))
    assert verdict(d[c]) == ("needs_reconnect", "attention", "reconnect")
    assert d[c]["candidates"] == 0
    assert verdict(d[a]) == ("ready", "active", None) and d[a]["candidates"] == 2


async def test_a_shared_drive_readies_both_and_a_moved_one_leaves_the_denominator(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "shared-", 1)
    view = await read(past_posts_engine, origin)
    d = by_account(view)
    assert verdict(d[a]) == verdict(d[b]) == ("ready", "active", None)
    assert all(s["assignable"] for s in d[a]["sources"] + d[b]["sources"])
    assert [s["effective_share"] for s in d[a]["sources"] + d[b]["sources"]] == [
        "1",
        "1",
    ]
    assert view["guidance"] == {
        "active": 2,
        "ready": 2,
        "intentional": None,
        "incomplete": [],
    }

    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET state='moved' WHERE id=:id",
        id=b,
    )
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[b]) == ("inactive", "inert", None)
    assert view["guidance"] == {
        "active": 1,
        "ready": 1,
        "intentional": None,
        "incomplete": [],
    }

    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET state='moved' WHERE id=:id",
        id=a,
    )
    assert (await read(past_posts_engine, origin))["guidance"] == {
        "active": 0,
        "ready": 0,
        "intentional": "all_inactive",
        "incomplete": [],
    }


async def test_a_folder_paused_by_a_disconnect_readies_nobody_until_drive_is_back(
    past_posts_engine, origin
):
    """The planner draws nothing from it, so it is no supply here either. The
    saved share stays, for the reconnect."""
    account, folder = str(origin["iga"]), str(origin["src"])
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, folder, 1)
        await inventory(conn, origin, "paused-", 2)

    async def look(state):
        await write(
            past_posts_engine,
            origin,
            "UPDATE media_sources SET state=:state WHERE id=:sid",
            state=state,
            sid=folder,
        )
        view = await read(past_posts_engine, origin)
        assert [r["target_share"] for r in view["rows"]] == ["1"]
        source = entry(view, account, folder)
        return (
            verdict(by_account(view)[account]),
            source["candidates"],
            source["effective_share"],
        )

    waits = ("zero_eligible", "attention", "add_source")
    assert await look("paused") == (waits, 0, "0")
    assert await look("active") == (("ready", "active", None), 2, "1")


async def test_all_sources_off_is_intentional_and_no_source_at_all_needs_one(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    await history(past_posts_engine, origin, a, enabled=False)
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 0)
    view = await read(past_posts_engine, origin)
    d = by_account(view)
    # A's own history is Off too, yet the choice is the workspace's: all Off.
    assert verdict(d[a]) == verdict(d[b]) == ("sources_off", "inert", None)
    assert view["guidance"] == {
        "active": 2,
        "ready": 0,
        "intentional": "all_sources_off",
        "incomplete": [],
    }

    await write(past_posts_engine, origin, REMOVED + " WHERE workspace_id=:ws")
    view = await read(past_posts_engine, origin)
    assert view["rows"] == []
    d = by_account(view)
    assert (
        verdict(d[a])
        == verdict(d[b])
        == (
            "no_assignable_source",
            "attention",
            "add_source",
        )
    )
    assert view["guidance"] == {
        "active": 2,
        "ready": 0,
        "intentional": None,
        "incomplete": [
            incomplete(a, "no_assignable_source", "add_source"),
            incomplete(b, "no_assignable_source", "add_source"),
        ],
    }


async def test_a_partial_past_posts_is_ready_and_the_leading_exclusion_names_a_remedy(
    past_posts_engine, origin
):
    a = str(origin["iga"])
    mine, item = await metadata(past_posts_engine, origin)
    view = await read(past_posts_engine, origin)
    da = by_account(view)[a]
    # Never scanned to the end: partial coverage, and ready all the same.
    assert verdict(da) == ("ready", "active", None) and da["partial_coverage"]
    own = entry(view, a, mine["source_id"])
    assert own["partial_coverage"] and own["indexing"] and not own["stalled"]
    assert not own["needs_reconnect"] and own["exclusions"] == {}
    assert datetime.fromisoformat(own["oldest_observed_at"]) == datetime(
        2020, 1, 1, tzinfo=timezone.utc
    )

    complete = checkpoint(
        mine["generation_id"],
        recent={"complete": True, "checkpoint": {}},
        history={"complete": True, "checkpoint": {}},
        progress={},
    )
    await write(
        past_posts_engine,
        origin,
        "UPDATE media_sources SET sync_checkpoint=CAST(:cp AS jsonb) WHERE id=:sid",
        cp=complete,
        sid=mine["source_id"],
    )
    view = await read(past_posts_engine, origin)
    da = by_account(view)[a]
    assert verdict(da) == ("ready", "active", None) and not da["partial_coverage"]
    assert not entry(view, a, mine["source_id"])["indexing"]

    # Its one post too recent: nothing matches, and the policy is the remedy.
    await write(
        past_posts_engine,
        origin,
        "UPDATE instagram_media_index SET original_at=now()-interval '1 day'"
        " WHERE source_id=:sid",
        sid=mine["source_id"],
    )
    view = await read(past_posts_engine, origin)
    da = by_account(view)[a]
    assert verdict(da) == ("zero_eligible", "attention", "review_policy")
    assert da["leading_exclusion"] == {"reason": "too_recent", "count": 1}
    assert entry(view, a, mine["source_id"])["exclusions"] == {"too_recent": 1}

    # Held by a lock instead: no policy leads, so no remedy is named.
    await write(
        past_posts_engine,
        origin,
        "UPDATE instagram_media_index SET original_at='2020-01-01T00:00:00Z'"
        " WHERE source_id=:sid",
        sid=mine["source_id"],
    )
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_locks(workspace_id,media_item_id,kind)"
        " VALUES(:ws,:item,'hold')",
        item=item.media_item_id,
    )
    view = await read(past_posts_engine, origin)
    da = by_account(view)[a]
    assert verdict(da) == ("zero_eligible", "attention", None)
    assert da["leading_exclusion"] == {"reason": "locked", "count": 1}
    assert entry(view, a, mine["source_id"])["exclusions"] == {"locked": 1}

    # Its generation pending deletion: the origin grant is unusable and no
    # Drive folder is usable, while the destination's own grant is fine.
    await write(
        past_posts_engine,
        origin,
        "UPDATE instagram_past_posts_generations SET lifecycle='deletion_pending'"
        " WHERE id=:gid",
        gid=mine["generation_id"],
    )
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[a]) == ("needs_reconnect", "attention", "reconnect")
    assert entry(view, a, mine["source_id"])["needs_reconnect"]
    # A usable Drive folder, empty for A: waiting on content, not a reconnect.
    async with obs.uow(past_posts_engine, origin) as conn:
        await ratio(conn, origin, origin["src"], 1)
    da = by_account(await read(past_posts_engine, origin))[a]
    assert verdict(da) == ("zero_eligible", "attention", "add_source")


async def test_a_zero_names_the_day_its_first_post_is_old_enough(
    past_posts_engine, origin, sync_conn
):
    """Every post here but the removed one is newer than the minimum age, and the
    relation says only that of each, whatever else leaves it out. The day is the
    first post's that nothing else leaves out: at that instant the relation
    admits it and no other."""
    a, ws = str(origin["iga"]), str(origin["ws"])
    mine, _ = await metadata(past_posts_engine, origin, recent=True)
    sid = mine["source_id"]
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    midnight = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    posts = {}
    for parent, name, days, attribution in (
        ("200", "removed", 120, "not_detected"),
        ("201", "credited", 80, "credited"),
        ("202", "unknown", 79, "unknown"),
        ("203", "locked", 78, "not_detected"),
        ("204", "planned", 77, "not_detected"),
        ("208", "posted", 76, "not_detected"),
        ("205", "first", 60, "not_detected"),
        ("206", "second", 59, "not_detected"),
    ):
        # Half an hour before midnight in UTC: the next morning in Tokyo, still
        # the same evening in New York.
        at = midnight - timedelta(days=days, minutes=30)
        post = replace(
            obs.bundle(parent=parent, attribution=attribution), original_at=at
        )
        item = await obs.observe(past_posts_engine, origin, mine, post)
        posts[name] = (at + timedelta(days=90), item.media_item_id)
    await write(
        past_posts_engine,
        origin,
        "UPDATE media_items SET state='removed' WHERE workspace_id=:ws AND id=:item",
        item=posts["removed"][1],
    )
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_locks(workspace_id,media_item_id,kind)"
        " VALUES(:ws,:item,'hold')",
        item=posts["locked"][1],
    )
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_locks(workspace_id,ig_account_id,media_item_id,kind,expires_at)"
        " VALUES(:ws,:acct,:item,'recent',now()+interval '1 year')",
        acct=a,
        item=posts["posted"][1],
    )
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,"
        "provider_account_ref,approval_mode,schedule_slot_at)"
        " VALUES(:ws,:acct,:item,'synthetic','manual',now())",
        acct=a,
        item=posts["planned"][1],
    )
    await write(
        past_posts_engine, origin, "UPDATE workspaces SET tz='Asia/Tokyo' WHERE id=:ws"
    )

    async def look():
        view, calls = await counted_read(past_posts_engine, origin)
        own, other = entry(view, a, sid), entry(view, b, sid)
        assert own["leading_exclusion"] == {"reason": "too_recent", "count": 8}
        # The other account does not draw on it: no reason of its own, and no day.
        assert other["exclusions"]["too_recent"] == 8
        assert other["leading_exclusion"] is other["first_old_enough_on"] is None
        return by_account(view)[a]["state"], own["first_old_enough_on"], len(calls)

    # An older post may still be found, so no day is named, and none is asked for.
    state, day, statements = await look()
    assert (state, day) == ("indexing", None)
    await write(
        past_posts_engine,
        origin,
        "UPDATE media_sources SET sync_checkpoint=CAST(:cp AS jsonb) WHERE id=:sid",
        cp=checkpoint(
            mine["generation_id"],
            recent={"complete": True, "checkpoint": {}},
            history={"complete": True, "checkpoint": {}},
            progress={},
        ),
        sid=sid,
    )
    first, item = posts["first"]
    assert await look() == (
        "zero_eligible",
        (first + timedelta(days=1)).date().isoformat(),
        statements + 1,
    )

    async def admitted(at):
        async with obs.uow(past_posts_engine, origin) as conn:
            context = await source_policy.suitability_context(
                conn, workspace_id=ws, capability=foundation.capability()
            )
            rows = await source_policy.suitability(
                conn,
                workspace_id=ws,
                ig_account_id=a,
                source_id=sid,
                require_validation=False,
                context=replace(context, evaluated_at=at),
            )
        return [str(r["media_item_id"]) for r in rows if r["suitable"]]

    assert await admitted(first - timedelta(microseconds=1)) == []
    assert await admitted(first) == [item]

    # The account's own clock comes before the workspace's.
    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET tz='America/New_York' WHERE id=:acct AND workspace_id=:ws",
        acct=a,
    )
    assert (await look())[1] == first.date().isoformat()

    # Let in, a post whose author is unknown counts, and so does a credited one.
    for let_in, name in (
        ("include_unknown=true", "unknown"),
        ("include_unknown=false,include_credited=true", "credited"),
    ):
        await write(
            past_posts_engine,
            origin,
            f"UPDATE instagram_source_policies SET {let_in} WHERE source_id=:sid",
            sid=sid,
        )
        assert (await look())[1] == posts[name][0].date().isoformat()

    # With nothing left out by age alone there is no day to promise.
    await write(
        past_posts_engine,
        origin,
        "UPDATE instagram_media_index SET attribution='unknown' WHERE source_id=:sid",
        sid=sid,
    )
    assert (await look())[1] is None

    # Nor is one asked for once a post matches: the read more is the one that
    # describes that post.
    old = replace(
        obs.bundle(parent="207", attribution="not_detected"),
        original_at=midnight - timedelta(days=100),
    )
    await obs.observe(past_posts_engine, origin, mine, old)
    assert await look() == ("ready", None, statements + 1)


async def test_a_zero_names_the_day_its_first_locked_post_is_free(
    past_posts_engine, origin
):
    """The day comes from the locks as they are stored: at that instant the
    relation admits that post and no other. Where something else could free one
    sooner, or nothing ever ends, no day is named."""
    a, ws = str(origin["iga"]), str(origin["ws"])
    mine, seeded = await metadata(past_posts_engine, origin)
    sid = mine["source_id"]
    midnight = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    def late(days):
        # Half an hour before midnight in UTC: the next morning in Tokyo.
        return midnight + timedelta(days=days, minutes=-30)

    def tokyo(at):
        return (at + timedelta(days=1)).date().isoformat()

    items = {"rejected": seeded.media_item_id}
    for parent, name, days_old in (
        ("301", "twice", 400),
        ("302", "once", 400),
        ("303", "young", 60),
    ):
        post = replace(
            obs.bundle(parent=parent, attribution="not_detected"),
            original_at=midnight - timedelta(days=days_old, minutes=30),
        )
        item = await obs.observe(past_posts_engine, origin, mine, post)
        items[name] = item.media_item_id

    async def lock(name, kind, ends):
        await write(
            past_posts_engine,
            origin,
            "INSERT INTO post_locks(workspace_id,ig_account_id,media_item_id,kind,expires_at)"
            " VALUES(:ws,CAST(:acct AS uuid),:item,:kind,CAST(:ends AS timestamptz))",
            acct=a if kind == "recent" else None,
            item=items[name],
            kind=kind,
            ends=ends,
        )

    await lock("rejected", "reject", None)
    await lock("rejected", "recent", late(3))
    await lock("twice", "recent", late(12))
    await lock("twice", "skip", late(40))
    await lock("once", "recent", late(20))
    # Old enough in 30 days, and until then locked for longer.
    await lock("young", "recent", late(35))
    await write(
        past_posts_engine, origin, "UPDATE workspaces SET tz='Asia/Tokyo' WHERE id=:ws"
    )

    async def look():
        view, calls = await counted_read(past_posts_engine, origin)
        own = by_account(view)[a]
        return own["state"], own["next_free_on"], len(calls)

    # An older post may still be found, so no day is named, and none is asked for.
    state, day, statements = await look()
    assert (state, day) == ("indexing", None)
    await write(
        past_posts_engine,
        origin,
        "UPDATE media_sources SET sync_checkpoint=CAST(:cp AS jsonb) WHERE id=:sid",
        cp=checkpoint(
            mine["generation_id"],
            recent={"complete": True, "checkpoint": {}},
            history={"complete": True, "checkpoint": {}},
            progress={},
        ),
        sid=sid,
    )
    assert (await look())[:2] == ("zero_eligible", tokyo(late(20)))

    async def admitted(at):
        async with obs.uow(past_posts_engine, origin) as conn:
            context = await source_policy.suitability_context(
                conn, workspace_id=ws, capability=foundation.capability()
            )
            rows = await source_policy.suitability(
                conn,
                workspace_id=ws,
                ig_account_id=a,
                source_id=sid,
                require_validation=False,
                context=replace(context, evaluated_at=at),
            )
        return [str(r["media_item_id"]) for r in rows if r["suitable"]]

    assert await admitted(late(20) - timedelta(microseconds=1)) == []
    assert await admitted(late(20)) == [items["once"]]

    # The account's own clock comes before the workspace's.
    account_tz = "UPDATE ig_accounts SET tz=:tz WHERE id=:acct AND workspace_id=:ws"
    await write(past_posts_engine, origin, account_tz, acct=a, tz="America/New_York")
    assert (await look())[1] == late(20).date().isoformat()
    await write(past_posts_engine, origin, account_tz, acct=a, tz=None)

    # A post both too young and locked is free when the later of the two ends.
    await write(
        past_posts_engine,
        origin,
        "UPDATE post_locks SET expires_at=:ends WHERE workspace_id=:ws"
        " AND media_item_id=:item AND kind='recent'",
        item=items["once"],
        ends=late(38),
    )
    assert (await look())[1] == tokyo(late(35))

    # A Story that waits may expire, and then its post is free that day already.
    await write(
        past_posts_engine,
        origin,
        "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,"
        "provider_account_ref,approval_mode,schedule_slot_at)"
        " VALUES(:ws,:acct,:item,'synthetic','manual',now())",
        acct=a,
        item=items["once"],
    )
    assert (await look())[:2] == ("zero_eligible", None)
    await write(
        past_posts_engine,
        origin,
        "UPDATE post_intents SET state='cancelled' WHERE workspace_id=:ws",
    )
    assert (await look())[1] == tokyo(late(35))

    # Rejected, every one of them: nothing ever ends.
    for name in ("twice", "once", "young"):
        await lock(name, "reject", None)
    assert (await look())[:2] == ("zero_eligible", None)

    # Nor is a day asked for once a post matches: the read more is the one that
    # describes that post.
    await write(
        past_posts_engine,
        origin,
        "UPDATE post_locks SET expires_at=now() WHERE workspace_id=:ws AND media_item_id=:item",
        item=items["once"],
    )
    assert await look() == ("ready", None, statements + 1)


async def test_a_destination_names_one_of_the_posts_that_match_and_nothing_chooses_it(
    past_posts_engine, origin, sync_conn, monkeypatch
):
    """The post named is one of those counted, described as the Library describes
    it. Naming it writes nothing, and the next slot takes another."""
    a, ws = str(origin["iga"]), str(origin["ws"])
    mine, item = await metadata(past_posts_engine, origin)
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    await write(
        past_posts_engine,
        origin,
        "UPDATE ig_accounts SET handle='example_a' WHERE id=:acct AND workspace_id=:ws",
        acct=a,
    )
    # Neither of these matches.
    now = datetime.now(timezone.utc)
    for parent, fields in (
        ("301", {"attribution": "credited"}),
        ("302", {"attribution": "not_detected", "original_at": now}),
    ):
        post = replace(obs.bundle(parent=parent), **fields)
        await obs.observe(past_posts_engine, origin, mine, post)

    written = text(
        "SELECT sum(n_tup_ins + n_tup_upd + n_tup_del) FROM pg_stat_xact_user_tables"
    )

    async def named():
        async with obs.uow(past_posts_engine, origin) as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            before = (await conn.execute(written)).scalar_one()
            d = by_account(await versioned_mix.resource(conn, workspace_id=ws))
            assert (await conn.execute(written)).scalar_one() == before
        # B cannot post what A's account posted.
        assert (d[b]["candidates"], d[b]["possible_match"]) == (0, None)
        return d[a]["candidates"], d[a]["possible_match"]

    count, only = await named()
    async with obs.uow(past_posts_engine, origin) as conn:
        media = await workspaces.get_media(
            conn, workspace_id=ws, media_id=item.media_item_id
        )
    assert count == 1
    assert only == {
        "media_item_id": item.media_item_id,
        "file_name": "Instagram post",
        "media_kind": "image",
        "has_thumbnail": True,
        # The version the picture's own route answers for.
        "thumbnail_version": media["thumbnail_version"],
        "provenance": {
            "provider": "instagram_past_posts",
            "origin_handle": "example_a",
            "original_at": "2020-01-01T00:00:00+00:00",
            "slide": None,
        },
    }

    matching = {item.media_item_id}
    for parent in ("303", "304"):
        post = obs.bundle(parent=parent, attribution="not_detected")
        observed = await obs.observe(past_posts_engine, origin, mine, post)
        matching.add(observed.media_item_id)
    count, example = await named()
    assert count == 3 and example["media_item_id"] in matching
    # The same one on a second look, so a refresh does not read as a choice.
    assert await named() == (3, example)

    monkeypatch.setattr(content_runway, "after_mint", AsyncMock())
    async with obs.uow(past_posts_engine, origin) as conn:
        conn.info["past_posts_capability"] = foundation.capability()
        slot = await scheduler.execute_plan_slot(
            conn,
            workspace_id=ws,
            ig_account_id=a,
            slot_at=now,
            provider_account_ref="synthetic",
            no_media_notice_after_seconds=86400,
            low_runway_days=7,
        )
        taken = await conn.execute(
            text("SELECT media_item_id::text FROM post_intents WHERE id=:id"),
            {"id": slot.intent_id},
        )
        matching.remove(taken.scalar_one())
    # The slot took another, and left this one where it was.
    assert example["media_item_id"] in matching
    assert await named() == (2, example)

    # Planned by hand, it no longer matches, so the last one left is named.
    async def plan(media_item_id):
        await write(
            past_posts_engine,
            origin,
            "INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,"
            "provider_account_ref,approval_mode,schedule_slot_at,origin)"
            " VALUES(:ws,:acct,:item,'synthetic','manual',now(),'planned')",
            acct=a,
            item=media_item_id,
        )

    await plan(example["media_item_id"])
    matching.remove(example["media_item_id"])
    count, last = await named()
    assert (count, {last["media_item_id"]}) == (1, matching)
    await plan(last["media_item_id"])
    assert await named() == (0, None)


async def test_a_manual_reference_needs_connection_even_with_a_grant_on_file(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    # Added by handle alone, though a credential row exists for it.
    b = add_account(sync_conn, origin, "manual:example_b", "example_b")
    # Control: the same grant under a real reference connects.
    c = add_account(sync_conn, origin, "acct-readiness-c", "example_c")
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "manual-", 1)
    d = by_account(await read(past_posts_engine, origin))
    assert verdict(d[b]) == ("needs_connection", "attention", "connect")
    assert verdict(d[a]) == verdict(d[c]) == ("ready", "active", None)


async def test_a_past_posts_serves_its_origin_alone_through_an_active_assignment(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    mine, _ = await metadata(past_posts_engine, origin)
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    theirs = await history(past_posts_engine, origin, b, enabled=True)
    await write(
        past_posts_engine, origin, REMOVED + " WHERE id=:sid", sid=origin["src"]
    )
    # B's history is assigned to A as well. A past-posts source serves its own origin,
    # whatever else it is assigned to (the v1 `origin_only` rule).
    owner_write(
        sync_conn,
        "INSERT INTO media_source_destinations (workspace_id, source_id,"
        " ig_account_id) VALUES (%s, %s, %s)",
        origin["ws"],
        theirs["source_id"],
        a,
    )
    view = await read(past_posts_engine, origin)
    d = by_account(view)
    assert [s["assignable"] for s in d[a]["sources"]] == [True, False]
    assert [s["assignable"] for s in d[b]["sources"]] == [False, True]
    assert verdict(d[a]) == ("ready", "active", None)
    assert verdict(d[b]) == ("indexing", "progress", None)

    # B's own assignment retired: its history is On, yet serves nobody. It is
    # not B's to enable, since it is enabled, so a source is the remedy.
    owner_write(
        sync_conn,
        "UPDATE media_source_destinations SET state = 'retired'"
        " WHERE source_id = %s AND ig_account_id = %s",
        theirs["source_id"],
        b,
    )
    d = by_account(await read(past_posts_engine, origin))
    assert [s["assignable"] for s in d[b]["sources"]] == [False, False]
    assert verdict(d[b]) == ("no_assignable_source", "attention", "add_source")
    # Control: A, still holding its own, is unmoved.
    assert [s["assignable"] for s in d[a]["sources"]] == [True, False]
    assert verdict(d[a]) == ("ready", "active", None)


async def test_a_stalled_history_and_a_failed_folder_are_problems_to_retry(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    await write(
        past_posts_engine, origin, REMOVED + " WHERE id=:sid", sid=origin["src"]
    )
    theirs = await history(past_posts_engine, origin, b, enabled=True)
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[b]) == ("indexing", "progress", None)
    assert not entry(view, b, theirs["source_id"])["stalled"]

    # Three days without a committed batch: past its budget. A retry is the
    # remedy, and A, with nothing to draw on, is listed before B's problem.
    age(sync_conn, theirs["source_id"])
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[b]) == ("stalled", "problem", "retry")
    assert entry(view, b, theirs["source_id"])["stalled"]
    assert view["guidance"]["incomplete"] == [
        incomplete(a, "no_assignable_source", "add_source"),
        incomplete(b, "stalled", "retry"),
    ]

    # The shared folder back, but its folder is gone in Drive: a named failure
    # for the destination waiting on it. B's stall still outranks it for B, and
    # the guidance lists B before A: state order, not account order.
    owner_write(
        sync_conn,
        "UPDATE media_sources SET state = 'error', config = config - 'removed'"
        " WHERE id = %s",
        origin["src"],
    )
    async with obs.uow(past_posts_engine, origin) as conn:
        await ratio(conn, origin, origin["src"], 1)
    view = await read(past_posts_engine, origin)
    assert verdict(by_account(view)[a]) == ("error", "problem", "retry")
    assert verdict(by_account(view)[b]) == ("stalled", "problem", "retry")
    assert view["guidance"]["incomplete"] == [
        incomplete(b, "stalled", "retry"),
        incomplete(a, "error", "retry"),
    ]


#: Every way a saved checkpoint of the counted generation can be unreadable.
#: The first is a time that does not parse. The next four would each be a
#: `TypeError` or `AttributeError` at their own line of `instagram_sync.status`
#: if indexed unchecked. The last three read without a crash yet are unusable:
#: a `complete` that is a string is truthy, and a `revision` below zero or a
#: `type` that is not the sync's is a checkpoint the sync itself will not
#: resume from. The lanes are made complete so a read reaches the bad field
#: (`all` stops at the first incomplete lane, and a scan with work remaining
#: never asks for a cursor's ceiling).
FINISHED = {"complete": True, "checkpoint": {}}
MALFORMED_CHECKPOINTS = {
    "an_unparseable_time": {
        "progress": {"recent": {"last_committed_at": "not-a-timestamp"}}
    },
    "a_null_helper_queue": {"pending_helpers": None},
    "a_lane_that_is_not_an_object": {"recent": []},
    "the_other_lane_a_string": {"recent": FINISHED, "history": "done"},
    "a_progress_record_that_is_a_list": {"progress": []},
    "a_lane_whose_cursor_is_null": {
        "recent": {"complete": True, "checkpoint": None},
        "history": FINISHED,
    },
    "a_lane_flag_that_is_not_a_boolean": {
        "history": {"complete": "yes", "checkpoint": {}}
    },
    "a_revision_below_zero": {"revision": -1},
    "a_type_that_is_not_the_syncs": {"type": "provider_cursor"},
}


@pytest.mark.parametrize(
    "corrupted",
    MALFORMED_CHECKPOINTS.values(),
    ids=MALFORMED_CHECKPOINTS.keys(),
)
async def test_a_malformed_checkpoint_reads_that_past_posts_as_stalled_and_the_get_still_answers(
    ingress, origin, sync_conn, caplog, corrupted
):
    """One unreadable checkpoint degrades that past-posts source alone, not the whole mix
    GET and with it the editor an admin acts from: stalled and partial, no
    coverage, a retry the remedy, and one warning naming the source and the
    reason, never the checkpoint.

    The histories are created in the mix's row order: B's, then A's (the one
    under test), then C's. A read that gave up at the first bad checkpoint
    would lose C's facts, and one that degraded every past-posts source once any was bad
    would show on B."""
    a = str(origin["iga"])
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    c = add_account(sync_conn, origin, "acct-readiness-c", "example_c")
    first = await history(ingress, origin, b, enabled=True)
    # A's history is On with one post, too recent to match: still being indexed.
    mine, _ = await metadata(ingress, origin, recent=True)
    last = await history(ingress, origin, c, enabled=True)
    mix = f"/api/v1/workspaces/{origin['ws']}/category-mix"

    async def save(**fields):
        await write(
            ingress,
            origin,
            "UPDATE media_sources SET sync_checkpoint = CAST(:cp AS jsonb)"
            " WHERE id = :sid",
            cp=checkpoint(mine["generation_id"], **fields),
            sid=mine["source_id"],
        )

    async def get_and_listen(client):
        """The GET's answer, which must be a 200, and what the projection said."""
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=category_mix.__name__):
            response = await client.get(mix)
        assert response.status_code == 200, response.text
        return response.json(), [
            r.getMessage() for r in caplog.records if r.name == category_mix.__name__
        ]

    async with mix_gate.mix_api(
        ingress, origin["user"], capability=foundation.capability()
    ) as client:
        # Control: no checkpoint saved yet. Indexing, not stalled, and A's one
        # observation is its coverage.
        view, said = await get_and_listen(client)
        own = entry(view, a, mine["source_id"])
        assert verdict(by_account(view)[a]) == ("indexing", "progress", None)
        assert (own["indexing"], own["stalled"], own["partial_coverage"]) == (
            True,
            False,
            True,
        )
        assert own["oldest_observed_at"] is not None
        coverage = own["oldest_observed_at"]
        assert said == []

        # The checkpoint corrupted: the same read answers 200, and only A's
        # past-posts source is degraded.
        await save(**corrupted)
        view, said = await get_and_listen(client)
        da = by_account(view)[a]
        own = entry(view, a, mine["source_id"])
        assert verdict(da) == ("stalled", "problem", "retry")
        assert da["partial_coverage"] is True
        assert (own["stalled"], own["partial_coverage"]) == (True, True)
        assert (own["indexing"], own["needs_reconnect"]) == (False, False)
        assert own["oldest_observed_at"] is None
        # The candidates' own read is untouched by it.
        assert da["leading_exclusion"] == {"reason": "too_recent", "count": 1}
        # The histories on either side, in the same read, are read as ever.
        for account, source in ((b, first), (c, last)):
            assert verdict(by_account(view)[account]) == ("indexing", "progress", None)
            unharmed = entry(view, account, source["source_id"])
            assert (unharmed["indexing"], unharmed["stalled"]) == (True, False)
        assert view["guidance"]["incomplete"] == [
            incomplete(a, "stalled", "retry"),
            incomplete(b, "indexing", None),
            incomplete(c, "indexing", None),
        ]
        # The whole message: the source and the reason, nothing of the value.
        assert said == [
            f"past-posts source {mine['source_id']}: checkpoint unreadable"
            " (unsupported_past_posts_sync_checkpoint); read as stalled"
        ]

        # Positive control: the same past-posts source, its checkpoint well-formed and
        # fresh, is not stalled, keeps its coverage and says nothing.
        await save()
        view, said = await get_and_listen(client)
        own = entry(view, a, mine["source_id"])
        assert verdict(by_account(view)[a]) == ("indexing", "progress", None)
        assert (own["indexing"], own["stalled"]) == (True, False)
        assert own["oldest_observed_at"] == coverage
        assert said == []


async def source_status(engine, chain, source_id):
    """`instagram_sync.status` of one past-posts source, read as the projection reads it:
    under one suitability context, the past-posts capability injected."""
    async with obs.uow(engine, chain) as conn:
        context = await source_policy.suitability_context(
            conn, workspace_id=str(chain["ws"])
        )
        return await instagram_sync.status(
            conn,
            context=context,
            source_id=source_id,
            capability=foundation.capability(),
        )


async def test_a_source_config_that_is_not_an_object_does_not_fail_the_get(
    past_posts_engine, origin, sync_conn
):
    """`media_sources.config` is an object wherever a writer builds it, but its
    CHECK lets any other JSON through (`config->'v'` is NULL for one, and a CHECK
    passes on NULL), so one such row must not fail the whole GET. "Removed" is
    the database's own expression there, as in every other statement of the
    read, so a config it cannot read is not removed."""
    a = str(origin["iga"])
    mine, _ = await metadata(past_posts_engine, origin)
    before = await read(past_posts_engine, origin)
    held = entry(before, a, mine["source_id"])
    assert (held["indexing"], held["stalled"], held["needs_reconnect"]) == (
        True,
        False,
        False,
    )

    owner_write(
        sync_conn,
        "UPDATE media_sources SET config = '[1]'::jsonb WHERE id = %s",
        mine["source_id"],
    )
    after = await read(past_posts_engine, origin)

    # The same read, unchanged by it: nothing degrades, nothing is retired.
    assert after == before
    live = await source_status(past_posts_engine, origin, mine["source_id"])
    assert (live["connected"], live["enabled"]) == (True, True)

    # Control: a `removed` it can read still retires the source in `status`.
    owner_write(
        sync_conn,
        'UPDATE media_sources SET config = \'{"v": 1, "removed": true}\'::jsonb'
        " WHERE id = %s",
        mine["source_id"],
    )
    gone = await source_status(past_posts_engine, origin, mine["source_id"])
    assert (gone["connected"], gone["enabled"], gone["needs_reconnect"]) == (
        False,
        False,
        False,
    )
    assert mine["source_id"] not in [
        r["source_id"] for r in (await read(past_posts_engine, origin))["rows"]
    ]


async def test_media_count_is_the_retained_catalog_and_indexed_the_current_generation(
    past_posts_engine, origin, sync_conn
):
    first, _ = await metadata(past_posts_engine, origin)
    await obs.observe(past_posts_engine, origin, first, obs.bundle(parent="456"))

    async def past_posts_counts():
        rows = {
            r["source_id"]: r for r in (await read(past_posts_engine, origin))["rows"]
        }
        mine = rows[first["source_id"]]
        return (mine["media_count"], mine["indexed"]), rows

    counts, rows = await past_posts_counts()
    assert counts == (2, 2)
    # The chain's own Drive item counts, whatever its intent or its folder's
    # Off, and a Drive has no observations to count.
    drive = rows[str(origin["src"])]
    assert (drive["media_count"], drive["indexed"]) == (1, None)

    # A reauthorization opens a new generation: the posts stay retained, but
    # none is observed in it yet, which is an unknown count, not the old two.
    second = await foundation.ensure(
        past_posts_engine, origin, foundation.authorization()
    )
    assert second["source_id"] == first["source_id"]
    assert (await past_posts_counts())[0] == (2, None)
    await obs.observe(past_posts_engine, origin, second, obs.bundle(parent="789"))
    assert (await past_posts_counts())[0] == (3, 1)

    # Erasing the first generation tombstones its posts: they leave the
    # catalog count, and the current generation's observation is untouched.
    await obs.redact(past_posts_engine, origin, first)
    assert (await past_posts_counts())[0] == (1, 1)

    # A generation marked deleted before its posts are redacted: they are not
    # retained either, though nothing has tombstoned them yet.
    owner_write(
        sync_conn,
        "UPDATE instagram_past_posts_generations SET lifecycle = 'deleted' WHERE id = %s",
        second["generation_id"],
    )
    assert (await past_posts_counts())[0][0] == 0


async def test_a_member_reads_the_same_projection_and_no_other_workspace_appears(
    past_posts_engine, origin, sync_conn
):
    a = str(origin["iga"])
    mine, _ = await metadata(past_posts_engine, origin)
    other = seed_workspace_chain(sync_conn, "readiness-other")
    with sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO oauth_credentials (workspace_id, ig_account_id, provider,"
            " encrypted_payload) VALUES (%s, %s, 'ig_login', 'test-ciphertext')",
            (other["ws"], other["iga"]),
        )
        cur.execute(
            "INSERT INTO category_post_case_mix (workspace_id, source_id, category,"
            " ratio) VALUES (%s, %s, 'synthetic', 1)",
            (other["ws"], other["src"]),
        )
        cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id::text")
        member = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role)"
            " VALUES (%s, %s, 'member')",
            (origin["ws"], member),
        )
    sync_conn.commit()
    async with obs.uow(past_posts_engine, other) as conn:
        await activate(conn, other["ws"])

    owner = await read(past_posts_engine, origin)
    async with unit_of_work(
        past_posts_engine,
        str(origin["ws"]),
        actor_kind="user",
        actor_user_id=member,
        channel="web",
    ).begin() as conn:
        conn.info["past_posts_capability"] = foundation.capability()
        # The GET's own floor: a member passes it, and is no admin.
        assert (
            await tenant_resolution.authorize_member(conn, str(origin["ws"]), member)
            == "member"
        )
        with pytest.raises(TenantResolutionError):
            await tenant_resolution.authorize_member(
                conn, str(origin["ws"]), member, minimum_role="admin"
            )
        assert (
            await versioned_mix.resource(conn, workspace_id=str(origin["ws"])) == owner
        )

    sources = {str(origin["src"]), mine["source_id"]}
    assert [d["account_id"] for d in owner["destinations"]] == [a]
    assert {r["source_id"] for r in owner["rows"]} == sources
    assert {s["source_id"] for s in owner["destinations"][0]["sources"]} == sources
    theirs = await read(past_posts_engine, other)
    assert [d["account_id"] for d in theirs["destinations"]] == [str(other["iga"])]
    assert [r["source_id"] for r in theirs["rows"]] == [str(other["src"])]
    # Bound to the other tenant, this workspace is absent, refused by name.
    async with obs.uow(past_posts_engine, other) as conn:
        with pytest.raises(MixInvalid) as refused:
            await versioned_mix.resource(conn, workspace_id=str(origin["ws"]))
    assert refused.value.reason == "unknown_workspace"


#: The names the web builds against: exactly these, no more and no fewer.
RESOURCE_KEYS = {
    "protocol_version",
    "policy_version",
    "revision",
    "mode",
    "supported_actions",
    "conversion",
    "past_posts_available",
    "rows",
    "destinations",
    "guidance",
    "reset_explanation",
}
ROW_KEYS = {
    "source_id",
    "provider",
    "state",
    "origin_account_id",
    "origin_handle",
    "name",
    "enabled",
    "ratio",
    "target_share",
    "media_count",
    "indexed",
}
DESTINATION_KEYS = {
    "account_id",
    "handle",
    "display_name",
    "state",
    "tone",
    "partial_coverage",
    "candidates",
    "eligible",
    "possible_match",
    "leading_exclusion",
    "next_free_on",
    "remedy",
    "sources",
}
POSSIBLE_MATCH_KEYS = {
    "media_item_id",
    "file_name",
    "media_kind",
    "has_thumbnail",
    "thumbnail_version",
    "provenance",
}
DESTINATION_SOURCE_KEYS = {
    "source_id",
    "assignable",
    "candidates",
    "eligible",
    "effective_share",
    "exclusions",
    "leading_exclusion",
    "first_old_enough_on",
    "indexing",
    "partial_coverage",
    "stalled",
    "needs_reconnect",
    "oldest_observed_at",
}


async def test_the_wire_shape_is_exactly_the_contracts(
    past_posts_engine, origin, sync_conn
):
    await metadata(past_posts_engine, origin)
    add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    view = await read(past_posts_engine, origin)
    assert set(view) == RESOURCE_KEYS
    assert len(view["rows"]) == len(view["destinations"]) == 2
    assert all(set(row) == ROW_KEYS for row in view["rows"])
    for destination in view["destinations"]:
        assert set(destination) == DESTINATION_KEYS
        assert len(destination["sources"]) == len(view["rows"])
        for source in destination["sources"]:
            assert set(source) == DESTINATION_SOURCE_KEYS
            # A decimal string, never a float or a Decimal on the wire.
            assert isinstance(source["effective_share"], str)
    first, second = (d["possible_match"] for d in view["destinations"])
    assert set(first) == POSSIBLE_MATCH_KEYS and second is None
    assert set(view["guidance"]) == {"active", "ready", "intentional", "incomplete"}
    # Plain JSON all the way down: no Decimal, datetime or UUID leaks out.
    assert json.loads(json.dumps(view)) == view


#: A protocol-1 row: exactly the legacy card's own keys.
LEGACY_ROW_KEYS = {
    "source_id",
    "provider",
    "name",
    "state",
    "media_count",
    "ratio",
    "effective",
}


async def test_protocol_1_is_unchanged_and_past_posts_available_follows_the_capability(
    past_posts_engine, origin
):
    # A workspace not yet converted answers protocol 1: its rows and nothing
    # else, whether or not the capability is injected.
    for capability in (True, False):
        legacy = await read(past_posts_engine, origin, capability=capability)
        assert set(legacy) == {
            "protocol_version",
            "rows",
            "supported_actions",
            "conversion",
        }
        assert legacy["protocol_version"] == 1
        assert legacy["supported_actions"] == ["legacy_save"]
        assert legacy["conversion"] == {"state": "pending"}
        assert [set(r) for r in legacy["rows"]] == [LEGACY_ROW_KEYS]

    # Converted, the capability alone decides `past_posts_available`.
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "protocol-", 1)
    on = await read(past_posts_engine, origin)
    off = await read(past_posts_engine, origin, capability=False)
    assert on["protocol_version"] == off["protocol_version"] == 2
    assert (on["past_posts_available"], off["past_posts_available"]) == (True, False)
    # A Drive-only workspace reads the same either way: ready, with its
    # supply, and nothing else tells the two apart.
    a = str(origin["iga"])
    assert verdict(by_account(off)[a]) == ("ready", "active", None)
    assert by_account(off)[a]["candidates"] == 1
    assert {**on, "past_posts_available": None} == {**off, "past_posts_available": None}


async def counted_read(engine, chain):
    async with obs.uow(engine, chain) as conn:
        conn.info["past_posts_capability"] = foundation.capability()
        recorded = RecordedExecutor(conn)
        view = await versioned_mix.resource(recorded, workspace_id=str(chain["ws"]))
        return view, recorded.calls


def locking(statements):
    """The statements among *statements* that take a lock the worker's writes
    contend on: a row lock or an advisory lock."""
    return [
        i for i, s in enumerate(statements) if "FOR UPDATE" in s or "pg_advisory" in s
    ]


async def test_a_protocol_1_get_takes_no_lock_and_a_converted_one_takes_the_prefix_after_its_probe(
    past_posts_engine, origin
):
    """A workspace not yet converted, the state every workspace starts in:
    the GET is its state and the card's rows, two plain SELECTs, and none of the
    prefix (the workspace, its accounts and its sources, row-locked). A
    converted workspace reads that state first with no lock too, then takes the
    prefix, then reads the state again under it: the probe, ten statements of
    prefix, the state."""
    async with obs.uow(past_posts_engine, origin) as conn:
        recorded = RecordedExecutor(conn)
        legacy = await versioned_mix.resource(recorded, workspace_id=str(origin["ws"]))
    assert legacy["protocol_version"] == 1
    statements = [" ".join(str(s).split()) for s, _ in recorded.calls]
    assert len(statements) == 2
    assert "source_mix_mode,source_mix_policy_version" in statements[0]
    assert locking(statements) == []

    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
    view, calls = await counted_read(past_posts_engine, origin)
    assert view["protocol_version"] == 2
    statements = [" ".join(str(s).split()) for s, _ in calls]
    reads = [
        i
        for i, s in enumerate(statements)
        if "source_mix_mode,source_mix_policy_version" in s
    ]
    # The resource's own two reads: the probe first, then the state again under
    # the prefix. (`pool` reads it once more per destination, later on.)
    assert reads[:2] == [0, 11]
    assert locking(statements[:1]) == [] and locking(statements[1:11]) != []


async def test_the_overviews_runway_takes_no_lock_until_past_posts_are_live(
    past_posts_engine, origin, sync_conn
):
    """The Overview loads the runway for every workspace, and a person skips or
    approves a story under the same locks. So while past posts are off it reads
    no lock, whether or not the workspace has converted: no locking statement,
    and a writer at work on the workspace delays it not at all. With past posts
    live it takes the prefix, waits for the writer and then answers."""
    ws, account = str(origin["ws"]), str(origin["iga"])

    async def runway(executor):
        return await content_runway.runway(executor, workspace_id=ws, below_days=7)

    async def beside_a_writer():
        async with obs.uow(past_posts_engine, origin) as conn:
            return await runway(conn)

    async def with_no_lock():
        async with obs.uow(past_posts_engine, origin) as conn:
            recorded = RecordedExecutor(conn)
            quiet = await runway(recorded)
        statements = [" ".join(str(s).split()) for s, _ in recorded.calls]
        assert locking(statements) == []
        hold_the_workspace(sync_conn, ws)
        try:
            # A read that waited here would sit until the writer left.
            assert await asyncio.wait_for(beside_a_writer(), timeout=10) == quiet
        finally:
            sync_conn.rollback()
        return quiet

    async with obs.uow(past_posts_engine, origin) as conn:
        await inventory(conn, origin, "runway-", 3)
    legacy = await with_no_lock()
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
    converted = await with_no_lock()
    for answer in (legacy, converted):
        assert [(a["id"], a["candidates"]) for a in answer["accounts"]] == [
            (account, 3)
        ]

    hold_the_workspace(sync_conn, ws)

    async def live():
        async with obs.uow(past_posts_engine, origin) as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            return await runway(conn)

    waiting = asyncio.create_task(live())
    try:
        await a_request_waits_on_a_lock(sync_conn)
        assert not waiting.done(), "past posts are live: the runway takes the prefix"
    finally:
        sync_conn.rollback()
    after = await asyncio.wait_for(waiting, timeout=10)
    assert [a["id"] for a in after["accounts"]] == [account]


async def test_a_display_context_takes_the_prefix_only_where_past_posts_are_live(
    past_posts_engine, origin
):
    ws = str(origin["ws"])

    async def context(conn):
        recorded = RecordedExecutor(conn)
        built = await source_policy.display_context(recorded, workspace_id=ws)
        statements = [" ".join(str(s).split()) for s, _ in recorded.calls]
        return built.past_posts_enabled, len(statements), locking(statements) != []

    async with obs.uow(past_posts_engine, origin) as conn:
        conn.info["past_posts_capability"] = foundation.capability()
        # Not converted: nothing is activated, whatever the capability says.
        assert await context(conn) == (False, 1, False)

    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
    async with obs.uow(past_posts_engine, origin) as conn:
        # Converted with no capability injected: there is no past-posts fact to see.
        assert await context(conn) == (False, 1, False)
        conn.info["past_posts_capability"] = foundation.capability()
        enabled, _, locked = await context(conn)
        assert (enabled, locked) == (True, True)


async def pool_beside_both_relations(conn, chain, *, capability):
    """What `category_mix.pool` counts for the chain's account, and the same
    counts taken from the two relations it stands for, each asked on its own."""
    conn.info["past_posts_capability"] = capability
    context = await source_policy.suitability_context(
        conn, workspace_id=str(chain["ws"])
    )
    counted = await category_mix.pool(
        conn,
        workspace_id=str(chain["ws"]),
        ig_account_id=str(chain["iga"]),
        context=context,
    )
    binds = dict(
        context.binds(), acct=str(chain["iga"]), sid=None, media=None, intent=None
    )
    asked = {}
    for name, relation in (
        ("candidates", source_policy.CANDIDATE_SQL),
        ("verified", source_policy.SUITABILITY_SQL),
    ):
        rows = await conn.execute(
            text(
                "SELECT source_id::text, count(*) FILTER (WHERE suitable)"
                f" FROM ({relation}) v GROUP BY 1"
            ),
            binds,
        )
        asked[name] = dict(rows.fetchall())
    return counted, asked


@pytest.mark.parametrize("past_posts", ["off", "live"])
@pytest.mark.parametrize("state", ["active", "reauth_required", "disabled", "moved"])
async def test_the_pool_counts_what_the_two_relations_count(
    past_posts_engine, origin, sync_conn, state, past_posts
):
    """The pool asks for the candidates and for the proven files. While past
    posts are off it asks once and derives the second count, so it is compared
    here with the relation that owns it, for an account in each state: a Drive file is
    proven for an active account alone."""
    source, item = await metadata(past_posts_engine, origin)
    async with obs.uow(past_posts_engine, origin) as conn:
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "pool-", 4)
        await conn.execute(
            text(
                "INSERT INTO post_locks(workspace_id,media_item_id,kind)"
                " SELECT workspace_id,id,'skip' FROM media_items"
                " WHERE workspace_id=:ws AND file_name='r.jpg' ORDER BY id LIMIT 1"
            ),
            {"ws": str(origin["ws"])},
        )
        await conn.execute(
            text(
                "UPDATE instagram_media_assets SET validation_state='supported',"
                "validation_generation_id=data_generation_id,"
                "validation_observation_revision=observation_revision,"
                "validation_fingerprint='synthetic',validated_at=now()"
            )
        )
    owner_write(
        sync_conn, "UPDATE ig_accounts SET state=%s WHERE id=%s", state, origin["iga"]
    )
    async with obs.uow(past_posts_engine, origin) as conn:
        counted, asked = await pool_beside_both_relations(
            conn,
            origin,
            capability=foundation.capability() if past_posts == "live" else None,
        )
    drive, past = str(origin["src"]), source["source_id"]
    expected = {
        # Three of the four files: the skipped one is not a candidate.
        "active": (3, 3),
        "reauth_required": (3, 0),
        "disabled": (0, 0),
        "moved": (0, 0),
    }[state]
    assert (asked["candidates"][drive], asked["verified"][drive]) == expected
    live = 1 if (state, past_posts) == ("active", "live") else 0
    assert (asked["candidates"][past], asked["verified"][past]) == (live, live)

    drawn = {sid: n for sid, n in asked["candidates"].items() if n}
    assert {sid: n for sid, n in counted.counts.items() if n} == drawn
    assert counted.verified_counts == {sid: asked["verified"][sid] for sid in drawn}
    assert counted.candidates == sum(drawn.values())
    assert counted.eligible == sum(asked["verified"][sid] for sid in drawn)


async def test_the_pool_reads_the_library_once_while_past_posts_are_off(
    past_posts_engine, origin
):
    """The Overview counts every account's pool and the planner counts one for
    each slot, so a second pass over the library is paid on each."""
    files = 60
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "once-", files)
    reads = text(
        "SELECT seq_tup_read + idx_tup_fetch FROM pg_stat_xact_user_tables"
        " WHERE relname = 'media_items'"
    )
    async with obs.uow(past_posts_engine, origin) as conn:
        context = await source_policy.display_context(
            conn, workspace_id=str(origin["ws"])
        )
        before = (await conn.execute(reads)).scalar_one()
        counted = await category_mix.pool(
            conn,
            workspace_id=str(origin["ws"]),
            ig_account_id=str(origin["iga"]),
            context=context,
        )
        after = (await conn.execute(reads)).scalar_one()
    assert counted.candidates == counted.eligible == files
    assert files <= after - before < 2 * files, after - before


async def test_a_workspace_converted_by_an_unknown_release_is_refused_by_name_with_no_lock(
    past_posts_engine, origin, sync_conn
):
    """Neither the protocol this code serves nor pending: a conversion a newer
    release made (its policy version is one this reader does not know). It is
    refused by name from the first read, before the prefix, as it was after it."""
    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
    owner_write(
        sync_conn,
        "UPDATE workspaces SET source_mix_policy_version = 2 WHERE id = %s",
        origin["ws"],
    )
    async with obs.uow(past_posts_engine, origin) as conn:
        recorded = RecordedExecutor(conn)
        with pytest.raises(versioned_mix.MixProtocolRequired):
            await versioned_mix.resource(recorded, workspace_id=str(origin["ws"]))
    statements = [" ".join(str(s).split()) for s, _ in recorded.calls]
    assert len(statements) == 1 and locking(statements) == []

    # Control: the version this code knows is served.
    owner_write(
        sync_conn,
        "UPDATE workspaces SET source_mix_policy_version = 1 WHERE id = %s",
        origin["ws"],
    )
    assert (await read(past_posts_engine, origin))["protocol_version"] == 2


def hold_the_workspace(sync_conn, ws):
    """What a writer holds while it works: the workspace's two advisory locks
    and the row locks of the workspace, its accounts and its sources, on another
    connection that has not committed."""
    with sync_conn.cursor() as cur:
        for key in ("sources", "case_mix"):
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{key}:{ws}",),
            )
        cur.execute("SELECT id FROM workspaces WHERE id = %s FOR UPDATE", (ws,))
        for table in ("ig_accounts", "media_sources"):
            cur.execute(
                f"SELECT id FROM {table} WHERE workspace_id = %s FOR UPDATE", (ws,)
            )


async def a_request_waits_on_a_lock(sync_conn, *, timeout=10.0):
    """Until some backend of this database waits on a lock, which is the
    evidence that a read is held by the writer and not merely slow."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_locks l"
                " JOIN pg_stat_activity a ON a.pid = l.pid"
                " WHERE a.datname = current_database() AND NOT l.granted"
            )
            if cur.fetchone()[0]:
                return
        await asyncio.sleep(0.05)
    raise AssertionError("no request ever waited on the writer's lock")


async def test_a_writer_holding_the_workspace_delays_no_protocol_1_read_and_a_protocol_2_read_sees_its_commit(
    past_posts_engine, origin, sync_conn
):
    """Behaviour, not statements. The workspace's locks held as the worker holds
    them: a protocol-1 read answers at once. Once converted, a protocol-2 read
    waits for the same writer, which is what the prefix is for, and answers with
    what the writer committed, the saved state read again under the prefix and
    not the one it probed before waiting."""
    ws = str(origin["ws"])
    hold_the_workspace(sync_conn, ws)
    try:
        # A read that waited here would sit until the writer left.
        legacy = await asyncio.wait_for(read(past_posts_engine, origin), timeout=10)
    finally:
        sync_conn.rollback()
    assert legacy["protocol_version"] == 1

    async with obs.uow(past_posts_engine, origin) as conn:
        await activate(conn, origin["ws"])
        await ratio(conn, origin, origin["src"], 1)
    before = await read(past_posts_engine, origin)
    assert before["protocol_version"] == 2 and before["mode"] == "equal"

    hold_the_workspace(sync_conn, ws)
    waiting = asyncio.create_task(read(past_posts_engine, origin))
    try:
        await a_request_waits_on_a_lock(sync_conn)
        assert not waiting.done(), "a converted read takes the prefix, so it waits"
        with sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE workspaces SET source_mix_mode = 'custom',"
                " source_mix_revision = source_mix_revision + 1 WHERE id = %s",
                (ws,),
            )
        sync_conn.commit()
    finally:
        sync_conn.rollback()
        after = await asyncio.wait_for(asyncio.gather(waiting), timeout=10)
    assert after[0]["protocol_version"] == 2
    assert (after[0]["revision"], after[0]["mode"]) == (
        before["revision"] + 1,
        "custom",
    )


#: The statements one protocol-2 GET issues for three destinations and three
#: sources, two of them past-posts sources: the conversion state read with no lock (1), the
#: resource's lock prefix (10), its saved state read again under it, rows and row
#: counts (3), the suitability context's own lock prefix and reads (13), the
#: destinations (1), each past-posts source's `instagram_sync.status` (4 each), the
#: planner's folders (1 for all destinations), `pool` per destination (2 each), the
#: posts named as possible matches (1 for them all) and the conversion record (1).
THREE_BY_THREE_STATEMENTS = 1 + 10 + 3 + 13 + 1 + 2 * 4 + 1 + 3 * 2 + 1 + 1


async def test_a_get_for_three_destinations_and_three_sources_has_a_fixed_budget(
    past_posts_engine, origin, sync_conn
):
    mine, _ = await metadata(past_posts_engine, origin)
    b = add_account(sync_conn, origin, "acct-readiness-b", "example_b")
    add_account(sync_conn, origin, "acct-readiness-c", "example_c")
    theirs = await history(past_posts_engine, origin, b, enabled=True)
    post = obs.bundle(parent="456", attribution="not_detected")
    await obs.observe(past_posts_engine, origin, theirs, post)
    async with obs.uow(past_posts_engine, origin) as conn:
        await ratio(conn, origin, origin["src"], 1)
        await inventory(conn, origin, "budget-", 1)
    view, calls = await counted_read(past_posts_engine, origin)
    assert (len(view["destinations"]), len(view["rows"])) == (3, 3)
    assert view["guidance"]["ready"] == 3
    # Two of them name a post, and one read describes both.
    assert sum(d["possible_match"] is not None for d in view["destinations"]) == 2

    # More media changes no statement: every read is setwise, never per item.
    async with obs.uow(past_posts_engine, origin) as conn:
        await inventory(conn, origin, "more-", 25)
        await conn.execute(
            text(
                "WITH items AS (INSERT INTO media_items(workspace_id,source_id,"
                "source_data_generation_id,content_hash,provider_file_ref,file_name,"
                "media_kind) SELECT :ws,:sid,:gid,'budget-past-posts-'||n,"
                "'budget-past-posts-'||n,'x.jpg','image' FROM generate_series(1,25) n"
                " RETURNING id,provider_file_ref)"
                " INSERT INTO instagram_media_index(workspace_id,source_id,"
                "parent_media_id,data_generation_id,media_item_id,original_at,"
                "attribution) SELECT :ws,:sid,provider_file_ref,:gid,id,"
                "'2020-01-01','not_detected' FROM items"
            ),
            {
                "ws": str(origin["ws"]),
                "sid": mine["source_id"],
                "gid": mine["generation_id"],
            },
        )
    grown, more = await counted_read(past_posts_engine, origin)
    assert (
        next(r for r in grown["rows"] if r["source_id"] == mine["source_id"])["indexed"]
        == 26
    )
    assert len(calls) == len(more) == THREE_BY_THREE_STATEMENTS
    print(
        "READINESS_GET_STATEMENTS="
        + json.dumps({"destinations": 3, "sources": 3, "statements": len(calls)})
    )

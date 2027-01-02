"""Library reads through the authenticated router as svc_ingress."""

import json
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import event

from src.services.target import egress, vocabulary, workspaces
from tests.scripts import test_destination_readiness_gate as readiness
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_instagram_sources_gate as foundation
from tests.scripts import test_past_posts_preview_gate as preview
from tests.scripts.conftest import seed_workspace_chain
from tests.scripts.test_instagram_progress_gate import RecordedExecutor
from tests.scripts.test_source_suitability_gate import activate

pytestmark = pytest.mark.integration
ingress = preview.ingress
origin = foundation.origin


def _url(chain):
    return f"/api/v1/workspaces/{chain['ws']}/library"


def _items(page):
    return [item["id"] for item in page["items"]]


async def _get(client, chain, **params):
    response = await client.get(_url(chain), params=params)
    assert response.status_code == 200, response.json()
    return response.json()


async def _observe(engine, chain, source, parent, posted_at):
    bundle = replace(obs.bundle(parent), original_at=datetime.fromisoformat(posted_at))
    item = await obs.observe(engine, chain, source, bundle)
    return str(item.media_item_id)


def _insert_drive(cur, chain, name, added_at, *, category="Travel"):
    cur.execute(
        "INSERT INTO media_items (workspace_id, source_id, content_hash, provider_file_ref,"
        " file_name, media_kind, created_at, category)"
        " VALUES (%s, %s, %s, %s, %s, 'image', %s, %s) RETURNING id",
        (chain["ws"], chain["src"], name, name, name, added_at, category),
    )
    return str(cur.fetchone()[0])


@pytest.fixture
async def archive(ingress, origin, sync_conn):
    other = seed_workspace_chain(sync_conn, "archive-other")
    source = await obs.enabled(ingress, origin)
    early = await _observe(
        ingress, origin, source, "900000000101", "2026-04-19T03:30:00+00:00"
    )
    deep = await _observe(
        ingress, origin, source, "900000010001", "2026-04-20T03:30:00+00:00"
    )
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE workspaces SET tz = 'America/New_York' WHERE id = %s",
            (origin["ws"],),
        )
        cur.execute(
            "UPDATE media_items SET state = 'removed' WHERE id = %s", (origin["media"],)
        )
        cur.execute(
            "INSERT INTO media_items (id, workspace_id, source_id, content_hash, provider_file_ref,"
            " file_name, media_kind, created_at, category, caption, thumbnail_url)"
            " SELECT lpad(to_hex(n),32,'0')::uuid, %s, %s, 'fixture-' || n, 'private-ref-' || n,"
            " 'fixture.jpg', 'image', '2026-12-04 04:30:00+00'::timestamptz"
            " - (CASE WHEN n BETWEEN 200 AND 399 THEN 200 ELSE n END) * interval '1 microsecond',"
            " CASE WHEN n BETWEEN 200 AND 399 THEN 'Tie' ELSE 'Travel' END,"
            " 'synthetic-caption', 'https://private.example.test/provider-preview'"
            " FROM generate_series(1, 10025) AS n WHERE n NOT IN (101, 10001)",
            (origin["ws"], origin["src"]),
        )
        for rank, item, parent in (
            (101, early, "900000000101"),
            (10001, deep, "900000010001"),
        ):
            cur.execute(
                "UPDATE media_items SET created_at = '2026-12-04 04:30:00+00'::timestamptz"
                " - %s * interval '1 microsecond', category = 'Travel',"
                " file_name = %s, times_posted = 1 WHERE id = %s",
                (rank, f"Instagram {parent}", item),
            )
        cur.execute(
            "SELECT id FROM media_items WHERE workspace_id = %s AND state = 'available'"
            " ORDER BY created_at DESC, id",
            (origin["ws"],),
        )
        ordered = [str(row[0]) for row in cur.fetchall()]
    assert len(ordered) == 10025 and ordered[100] == early and ordered[10000] == deep
    return origin, other, source, early, deep, ordered


async def test_filters_reach_both_photos_and_preserve_legacy_read(
    ingress, archive, monkeypatch
):
    chain, _, source, early, deep, ordered = archive

    async def refuse_egress(*args, **kwargs):
        raise AssertionError("a Library read attempted provider egress")

    monkeypatch.setattr(egress, "request", refuse_egress)
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(ingress.sync_engine, "before_cursor_execute", record)
    try:
        async with preview.api(ingress, chain["user"], preview.unreachable()) as client:
            before = await client.get(
                _url(chain).replace("/library", "/media"),
                params={"state": "available", "limit": 100},
            )
            assert before.status_code == 200
            assert list(before.json()) == ["media", "limit"]
            assert [item["id"] for item in before.json()["media"]] == ordered[:100]

            statements.clear()
            spring = await _get(
                client,
                chain,
                provider="instagram_past_posts",
                source=source["source_id"],
                category="Travel",
                kind="image",
                date="original",
                **{"from": "2026-04-18", "to": "2026-04-19"},
            )
            assert _items(spring) == [early]
            assert spring["workspace_tz"] == "America/New_York"
            assert set(spring) == {"items", "next", "first", "as_of", "workspace_tz"}
            item = spring["items"][0]
            assert item["times_posted"] == 1
            assert item["provenance"]["original_at"].startswith("2026-04-19T03:30:00")
            assert item["created_at"].startswith("2026-12-04T04:29:59")
            assert item["file_name"] == "Instagram post"
            assert item["has_thumbnail"] and item["thumbnail_version"]
            assert item["library_code"] == workspaces.library_code(early)
            assert set(item) == {
                "id",
                "library_code",
                "source_id",
                "file_name",
                "media_kind",
                "mime_type",
                "file_size",
                "category",
                "link_url",
                "state",
                "times_posted",
                "marks",
                "created_at",
                "auto_approve",
                "has_thumbnail",
                "thumbnail_version",
                "provenance",
            }
            assert "900000000101" not in str(spring)
            assert (
                sum("WITH page_keys AS MATERIALIZED" in stmt for stmt in statements)
                == 1
            )
            assert sum("AS source_found" in stmt for stmt in statements) == 1
            assert all(
                stmt.lstrip().upper().startswith(("SELECT", "WITH"))
                for stmt in statements
            )

            added = await _get(
                client,
                chain,
                provider="instagram_past_posts",
                date="added",
                **{"from": "2026-12-03", "to": "2026-12-04"},
            )
            assert _items(added) == [early, deep]
            later = await _get(
                client,
                chain,
                provider="instagram_past_posts",
                date="original",
                **{"from": "2026-04-19"},
            )
            assert _items(later) == [deep]
            assert not _items(
                await _get(client, chain, provider="gdrive", date="original")
            )
            assert not _items(await _get(client, chain, category="travel"))
            used = await _get(client, chain, use="workspace_used")
            assert _items(used) == [early, deep]
            unused = await _get(client, chain, use="workspace_unused", limit=1)
            assert _items(unused) == ordered[:1] and unused["next"]
            assert "private-ref" not in str(unused) and "provider-preview" not in str(
                unused
            )
            assert "synthetic-caption" not in str(unused)
            assert not _items(await _get(client, chain, kind="video"))
    finally:
        event.remove(ingress.sync_engine, "before_cursor_execute", record)


async def test_paging_tied_keys_refresh_and_live_removal(ingress, archive, sync_conn):
    chain, _, source, early, _, ordered = archive
    async with preview.api(ingress, chain["user"], preview.unreachable()) as client:
        # Exact category matching takes place across sources, before LIMIT.
        category_page = await _get(client, chain, category="Travel")
        for _ in range(4):
            category_page = await _get(
                client, chain, category="Travel", cursor=category_page["next"]
            )
        assert early in _items(category_page)
        assert {row["source_id"] for row in category_page["items"]} == {
            str(chain["src"]),
            str(source["source_id"]),
        }
        first = await _get(client, chain)
        seen = _items(first)
        cursor = first["next"]
        for _ in range(4):
            page = await _get(client, chain, cursor=cursor)
            seen.extend(_items(page))
            cursor = page["next"]
        assert seen == ordered[:120] and early in seen

        tied = await _get(client, chain, category="Tie")
        seen = _items(tied)
        cursor = tied["next"]
        while cursor is not None:
            page = await _get(client, chain, category="Tie", cursor=cursor)
            seen.extend(_items(page))
            cursor = page["next"]
        assert seen == ordered[199:399]
        assert len(seen) == len(set(seen)) == 200

        with sync_conn, sync_conn.cursor() as cur:
            cur.execute("SELECT clock_timestamp()")
            new = _insert_drive(cur, chain, "fresh", cur.fetchone()[0])
            cur.execute(
                "UPDATE media_items SET state = 'removed' WHERE id IN (%s, %s)",
                (ordered[23], ordered[24]),
            )
        page = await _get(client, chain, cursor=first["next"])
        assert _items(page) == ordered[25:49]
        back = await _get(client, chain, cursor=first["first"])
        assert _items(back) == ordered[:23] + ordered[25:26]
        assert back["as_of"] == first["as_of"] and new not in _items(back)
        assert _items(await _get(client, chain))[0] == new


async def test_cursor_source_and_membership_refusals(ingress, archive, sync_conn):
    chain, other, _, _, _, _ = archive
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (%s, %s, 'member')",
            (chain["ws"], other["user"]),
        )
    async with preview.api(ingress, other["user"], preview.unreachable()) as client:
        page = await _get(client, chain, limit=1)
        for workspace, params in (
            (chain, {"cursor": page["next"], "limit": 2}),
            (chain, {"cursor": page["next"], "limit": 1, "kind": "video"}),
            (other, {"cursor": page["next"], "limit": 1}),
            (chain, {"cursor": "malformed", "limit": 1}),
        ):
            response = await client.get(_url(workspace), params=params)
            assert response.status_code == 422
            assert response.json()["reason"] == "invalid_library_cursor"
        for source in (other["src"], str(uuid4())):
            response = await client.get(_url(chain), params={"source": source})
            assert response.status_code == 404 and response.json() == {
                "detail": "not found"
            }
        with sync_conn, sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE workspaces SET tz = 'UTC' WHERE id = %s", (chain["ws"],)
            )
        assert (
            await client.get(_url(chain), params={"cursor": page["next"], "limit": 1})
        ).status_code == 422
        with sync_conn, sync_conn.cursor() as cur:
            cur.execute(
                "DELETE FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
                (chain["ws"], other["user"]),
            )
        refused = await client.get(
            _url(chain), params={"cursor": page["next"], "limit": 1}
        )
        missing = await client.get(_url({"ws": uuid4()}))
        assert refused.status_code == missing.status_code == 404
        assert refused.json() == missing.json() == {"detail": "not found"}


async def test_civil_dates_include_both_midnight_folds_and_exclude_skipped_day(
    ingress, origin, sync_conn
):
    source = await obs.enabled(ingress, origin)
    cases = (
        ("900000000001", "2026-11-01T04:30:00+00:00"),
        ("900000000002", "2026-11-01T05:30:00+00:00"),
        ("900000000003", "2011-12-30T09:30:00+00:00"),
        ("900000000004", "2011-12-30T10:30:00+00:00"),
    )
    ids = []
    for parent, stamp in cases:
        item = await _observe(ingress, origin, source, parent, stamp)
        ids.append(item)
        with sync_conn, sync_conn.cursor() as cur:
            cur.execute(
                "UPDATE media_items SET created_at = %s WHERE id = %s", (stamp, item)
            )

    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        for zone, start, end, expected in (
            ("America/Havana", "2026-11-01", "2026-11-02", [ids[1], ids[0]]),
            ("Pacific/Apia", "2011-12-29", "2011-12-30", [ids[2]]),
            ("Pacific/Apia", "2011-12-30", "2011-12-31", []),
            ("Pacific/Apia", "2011-12-31", "2012-01-01", [ids[3]]),
        ):
            with sync_conn, sync_conn.cursor() as cur:
                cur.execute(
                    "UPDATE workspaces SET tz = %s WHERE id = %s", (zone, origin["ws"])
                )
            for mode in ("original", "added"):
                page = await _get(
                    client,
                    origin,
                    date=mode,
                    provider="instagram_past_posts",
                    **{"from": start, "to": end},
                )
                assert _items(page) == expected


async def test_reobservation_changes_date_membership_and_thumbnail_version(
    ingress, origin
):
    source = await obs.enabled(ingress, origin)
    parent = "900000000005"
    item = await _observe(ingress, origin, source, parent, "2020-01-01T12:00:00+00:00")
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        original = await _get(client, origin, date="original")
        assert _items(original) == [item]
        version = original["items"][0]["thumbnail_version"]
        assert version and not _items(await _get(client, origin, date="unknown"))

        new_source = await foundation.ensure(
            ingress, origin, foundation.authorization()
        )
        assert new_source["generation_id"] != source["generation_id"]
        assert not _items(await _get(client, origin, date="original"))
        stale = await _get(client, origin, date="unknown")
        assert _items(stale) == [item]
        assert stale["items"][0]["provenance"]["original_at"] is None
        assert stale["items"][0]["thumbnail_version"] is None

        assert (
            await _observe(
                ingress, origin, new_source, parent, "2020-01-02T12:00:00+00:00"
            )
            == item
        )
        assert not _items(await _get(client, origin, date="unknown"))
        fresh = await _get(client, origin, date="original", **{"from": "2020-01-02"})
        assert _items(fresh) == [item]
        assert fresh["items"][0]["thumbnail_version"] != version


async def test_page_probe_only_reports_more_for_an_extra_match(
    ingress, origin, sync_conn
):
    with sync_conn, sync_conn.cursor() as cur:
        for count in (1, 24, 25):
            for n in range(count):
                _insert_drive(
                    cur, origin, f"size-{count}-{n}", "2020-01-01", category=str(count)
                )
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        for count in (0, 1, 24, 25):
            page = await _get(client, origin, category=str(count))
            assert len(page["items"]) == min(count, 24)
            assert (page["next"] is not None) == (count == 25)
            if page["next"]:
                last = await _get(
                    client, origin, category=str(count), cursor=page["next"]
                )
                assert len(last["items"]) == 1 and last["next"] is None


async def test_redacted_rows_do_not_reappear_under_unknown(ingress, origin):
    source = await obs.enabled(ingress, origin)
    item = await _observe(
        ingress, origin, source, "900000000006", "2020-01-01T12:00:00+00:00"
    )
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        assert _items(await _get(client, origin, date="original")) == [item]
        await obs.redact(ingress, origin, source)
        assert not _items(await _get(client, origin, provider="instagram_past_posts"))
        assert not _items(await _get(client, origin, date="unknown"))


async def test_exact_drive_category_round_trips_long_labels_without_truncation(
    ingress, origin, sync_conn, monkeypatch
):
    from src.api.routes import v1

    # This gate checks the exact label contract. The route timeout has its own
    # test, so give this fixture room when the test host is contended.
    monkeypatch.setattr(v1, "LIBRARY_READ_SECONDS", 5)
    labels = ("É" + "a" * 255 + "B", "É" + "a" * 4094 + "B")
    with sync_conn, sync_conn.cursor() as cur:
        ids = [
            _insert_drive(
                cur, origin, f"long-category-{n}", "2020-01-01", category=label
            )
            for n, label in enumerate(labels)
        ]
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        browsed = await _get(client, origin, provider="gdrive")
        assert {
            row["id"]: row["category"] for row in browsed["items"] if row["id"] in ids
        } == dict(zip(ids, labels, strict=True))
        for item, label in zip(ids, labels, strict=True):
            exact = await _get(client, origin, category=label)
            assert _items(exact) == [item]
            assert exact["items"][0]["category"] == label
            assert not _items(await _get(client, origin, category=label[:-1] + "b"))
        too_long = await client.get(_url(origin), params={"category": labels[-1] + "x"})
        assert too_long.status_code == 422


async def test_library_options_are_bounded_scoped_and_exclude_removed_sources(
    ingress, origin, sync_conn
):
    other = seed_workspace_chain(sync_conn, "library-options-other")
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            'UPDATE media_sources SET config = config || \'{"folder_name":"Visible folder",'
            '"folder_ref":"private-provider-ref"}\'::jsonb WHERE id = %s',
            (origin["src"],),
        )
        cur.execute(
            "INSERT INTO media_sources (workspace_id, provider, config)"
            " SELECT %s,'gdrive',jsonb_build_object('folder_name','Fixture folder ' || i)"
            " FROM generate_series(1, 103) AS i",
            (origin["ws"],),
        )
        cur.execute(
            "INSERT INTO media_sources (workspace_id, provider, config)"
            ' VALUES (%s,\'gdrive\',\'{"removed":true,"folder_name":"Removed folder"}\')',
            (origin["ws"],),
        )
        for n in range(103):
            _insert_drive(
                cur, origin, f"category-{n}", "2020-01-01", category=f"Choice {n:03}"
            )
        _insert_drive(
            cur, origin, "category-duplicate", "2020-01-01", category="Choice 001"
        )
        _insert_drive(cur, other, "foreign", "2020-01-01", category="Foreign choice")
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        response = await client.get(f"{_url(origin)}/options")
        assert response.status_code == 200, response.json()
        assert response.headers["Cache-Control"] == "private, no-store"
        body = response.json()
        assert body["sources_truncated"] and body["categories_truncated"]
        assert len(body["sources"]) == 100
        assert body["categories"] == [f"Choice {n:03}" for n in range(100)]
        assert body["sources"][0] == {
            "id": origin["src"],
            "provider": "gdrive",
            "label": "Visible folder",
            "status": "connected",
            "handle": None,
            "display_name": None,
            "coverage": "not_synced",
            "oldest_observed_at": None,
        }
        assert "private-provider-ref" not in response.text
        assert "Removed folder" not in response.text
        assert "Foreign choice" not in response.text
        assert (await client.get(f"{_url(other)}/options")).status_code == 404


async def _picker(client, chain):
    """The picker's sources by id, each with a coverage the page has words for,
    from an API that reads past posts."""
    client._transport.app.state.past_posts_capability = foundation.capability()
    response = await client.get(f"{_url(chain)}/options")
    assert response.status_code == 200, response.json()
    sources = {row["id"]: row for row in response.json()["sources"]}
    said = {row["coverage"] for row in sources.values()}
    assert said <= set(vocabulary.SOURCE_COVERAGE)
    return sources


async def test_the_picker_and_the_posting_mix_say_the_same_of_past_posts(
    ingress, origin, sync_conn
):
    """The picker's `coverage` in each state a scan can be in, beside the flags
    the posting mix shows for the same source (`instagram_sync.status`)."""
    source = await obs.enabled(ingress, origin)
    sid = source["source_id"]
    async with obs.uow(ingress, origin) as conn:
        await activate(conn, origin["ws"])
    done = {"complete": True, "checkpoint": {}}
    limit = {"complete": True, "checkpoint": {"ceiling_reached": True}}

    def save(**fields):
        readiness.owner_write(
            sync_conn,
            "UPDATE media_sources SET sync_checkpoint = %s WHERE id = %s",
            readiness.checkpoint(source["generation_id"], **fields),
            sid,
        )

    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:

        async def said():
            row = (await _picker(client, origin))[sid]
            flags = await readiness.source_status(ingress, origin, sid)
            mix = [
                flag
                for flag in ("needs_reconnect", "stalled", "indexing", "partial")
                if flags[flag]
            ]
            assert row["coverage"] == (mix or ["complete"])[0]
            assert row["oldest_observed_at"] == flags["coverage_from"]
            return row["coverage"], row["oldest_observed_at"]

        assert await said() == ("indexing", None)
        posted = "2020-03-03T12:00:00+00:00"
        await _observe(ingress, origin, source, "900000000101", posted)
        assert await said() == ("indexing", posted)
        readiness.age(sync_conn, sid)
        assert await said() == ("stalled", posted)
        save(recent=done, history=done, pending_helpers=["900000000101"])
        assert await said() == ("indexing", posted)
        save(recent=done, history=limit)
        assert await said() == ("partial", posted)
        save(recent=done, history=done)
        assert await said() == ("complete", posted)
        # Connected again, the account is read from the start.
        await foundation.ensure(ingress, origin, foundation.authorization())
        assert await said() == ("indexing", None)
        readiness.owner_write(
            sync_conn,
            "UPDATE oauth_credentials SET state = 'revoked' WHERE workspace_id = %s",
            origin["ws"],
        )
        assert await said() == ("needs_reconnect", None)
    # The access is judged alike on a connection that does not read past posts.
    async with obs.uow(ingress, origin) as conn:
        options = await workspaces.library_options(conn, workspace_id=str(origin["ws"]))
    assert [
        row["coverage"]
        for row in options["sources"]
        if row["provider"] == "instagram_past_posts"
    ] == ["needs_reconnect"]


async def test_the_picker_reads_an_unreadable_scan_as_stalled(
    ingress, origin, sync_conn
):
    """As the posting mix does, which says nothing else of it, not even that its
    access was refused. The other sources keep their own answer."""
    source = await obs.enabled(ingress, origin)
    async with obs.uow(ingress, origin) as conn:
        await activate(conn, origin["ws"])
    readiness.owner_write(
        sync_conn,
        "UPDATE media_sources SET sync_checkpoint = %s, state = 'error' WHERE id = %s",
        readiness.checkpoint(source["generation_id"], revision=-1),
        source["source_id"],
    )
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        picker = await _picker(client, origin)
    assert picker[source["source_id"]]["coverage"] == "stalled"
    assert picker[origin["src"]]["coverage"] == "not_synced"


async def test_past_posts_that_are_off_read_off_whatever_refuses_them(
    ingress, origin, sync_conn
):
    source = await obs.enabled(ingress, origin)
    sid = source["source_id"]
    async with obs.uow(ingress, origin) as conn:
        await activate(conn, origin["ws"])
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:

        async def coverage():
            return (await _picker(client, origin))[sid]["coverage"]

        # First a source in `error`, then an active one whose access ran out.
        state = "UPDATE media_sources SET state = %s WHERE id = %s"
        readiness.owner_write(sync_conn, state, "error", sid)
        assert await coverage() == "needs_reconnect"
        await preview.switch(ingress, origin, source, 0)
        assert await coverage() == "off"
        readiness.owner_write(sync_conn, state, "active", sid)
        readiness.owner_write(
            sync_conn,
            "UPDATE oauth_credentials SET expires_at = now() - interval '1 day'"
            " WHERE workspace_id = %s",
            origin["ws"],
        )
        assert await coverage() == "off"


async def test_the_picker_says_how_far_every_folder_is_synced_in_one_statement(
    ingress, origin, sync_conn
):
    await obs.enabled(ingress, origin)
    async with obs.uow(ingress, origin) as conn:
        await activate(conn, origin["ws"])
    whole = {"v": 2, "walk": "w", "whole": True}
    # A walk under way: the folder it is in, those it still has to list, those it has.
    under_way = {
        "v": 2,
        "walk": "w",
        "current": {"id": "1"},
        "queue": [{"id": "2"}],
        "visited": ["1"],
    }
    folders = {
        "Synced": ("active", whole),
        "Off": ("active", whole),
        "Syncing again": (
            "active",
            {**under_way, "last_whole_started_at": "2026-04-19T03:30:00+00:00"},
        ),
        "Too many folders": ("active", {"v": 2, "walk": "w", "truncated": True}),
        "Skipping": ("active", {**under_way, "partial": True}),
        "Picked again": ("active", None),
        "Stopped": ("error", {"v": 2}),
        "Paused": ("paused", whole),
    }
    with sync_conn, sync_conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO media_sources (workspace_id, provider, config, state, sync_checkpoint,"
            " last_sync_success_at) VALUES"
            " (%s, 'gdrive', jsonb_build_object('v', 1, 'folder_name', %s::text), %s, %s, now())",
            [
                (origin["ws"], name, state, json.dumps(walk) if walk else None)
                for name, (state, walk) in folders.items()
            ],
        )
        cur.execute(
            "INSERT INTO category_post_case_mix (workspace_id, source_id, category, ratio)"
            " SELECT workspace_id, id, 'synthetic', 0 FROM media_sources"
            " WHERE workspace_id = %s AND config->>'folder_name' = 'Off'",
            (origin["ws"],),
        )
    async with obs.uow(ingress, origin) as conn:
        recorded = RecordedExecutor(conn)
        options = await workspaces.library_options(
            recorded, workspace_id=str(origin["ws"])
        )
    assert {row["label"]: row["coverage"] for row in options["sources"]} == {
        # This connection does not read past posts, so nothing goes on indexing them.
        "Instagram past posts": "partial",
        "Drive folder": "not_synced",
        "Synced": "complete",
        # A folder goes on syncing while it is Off.
        "Off": "complete",
        # Neither a walk under way nor a fresh cursor says how the last walk ended.
        # When the last whole one began does not either: one since can have skipped.
        "Syncing again": None,
        "Picked again": None,
        "Too many folders": "partial",
        "Skipping": "partial",
        "Stopped": "error",
        "Paused": "paused",
    }
    # Every source in one statement, and the categories in another.
    assert len(recorded.calls) == 2


async def test_library_options_name_off_sources(ingress, origin, sync_conn):
    source = await obs.enabled(ingress, origin)
    await preview.switch(ingress, origin, source, 0)
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE media_sources SET config = config || '{\"removed\":true}'::jsonb"
            " WHERE id = %s",
            (origin["src"],),
        )
    async with preview.api(ingress, origin["user"], preview.unreachable()) as client:
        response = await client.get(f"{_url(origin)}/options")
        assert response.status_code == 200, response.json()
        assert response.json() == {
            "sources": [
                {
                    "id": source["source_id"],
                    "provider": "instagram_past_posts",
                    "label": "Instagram past posts",
                    "status": "off",
                    "handle": None,
                    "display_name": None,
                    "coverage": "off",
                    "oldest_observed_at": None,
                }
            ],
            "sources_truncated": False,
            "categories": [],
            "categories_truncated": False,
        }

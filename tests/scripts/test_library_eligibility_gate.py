"""Which Library items can be scheduled on one account, read as svc_ingress.

The answer has to be the schedule command's. Each case is asked of the read and
then put to the command itself, rolled back, so the two are compared on the same
facts and never on a copy of the rule.
"""

import asyncio
import contextlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from src.api.app import create_app
from src.api.principal import Principal, current_principal
from src.api.routes import v1
from src.services.target import command_executors, library_eligibility, workspaces
from src.services.target.commands import Command, CommandRefused
from src.services.target.unit_of_work import unit_of_work
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_instagram_sources_gate as foundation
from tests.scripts import test_past_posts_preview_gate as preview
from tests.scripts.conftest import seed_workspace_chain
from tests.scripts.test_destination_readiness_gate import locking
from tests.scripts.test_instagram_progress_gate import RecordedExecutor
from tests.scripts.test_library_page_gate import _get, _insert_drive, _items, _url
from tests.scripts.test_source_suitability_gate import activate

pytestmark = pytest.mark.integration
ingress = preview.ingress
origin = foundation.origin

YES = {"eligible": True, "reason": None, "in_the_way": [], "overridable": False}


def no(reason, *in_the_way, overridable=False):
    return {
        "eligible": False,
        "reason": reason,
        "in_the_way": list(in_the_way),
        "overridable": overridable,
    }


@pytest.fixture
async def web(ingress, origin):
    """The app as the workspace's owner uses it, with past posts on."""
    app = create_app(engine=ingress)
    app.state.email = None
    app.state.past_posts_capability = foundation.capability()
    app.dependency_overrides[current_principal] = lambda: Principal(
        session_id=str(uuid4()), user_id=str(origin["user"])
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://api.example.test"
    ) as client:
        yield client


@pytest.fixture
async def library(ingress, origin, sync_conn):
    """A converted workspace holding one item per answer, and a second account."""
    source = await obs.enabled(ingress, origin)

    async def post(parent, **observed):
        bundle = replace(
            obs.bundle(parent), **{"attribution": "not_detected", **observed}
        )
        item = await obs.observe(ingress, origin, source, bundle)
        return str(item.media_item_id)

    items = {
        "post": await post("900000000301"),
        "credited": await post("900000000302", attribution="credited"),
        "too_new": await post("900000000303", original_at=datetime.now(timezone.utc)),
    }
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ig_accounts (workspace_id, provider_account_ref)"
            " VALUES (%s, 'second-account') RETURNING id",
            (origin["ws"],),
        )
        second = str(cur.fetchone()[0])
        for name in (
            "fresh",
            "lapsed",
            "recent",
            "recent_elsewhere",
            "skipped",
            "rejected",
            "planned",
        ):
            items[name] = _insert_drive(cur, origin, name, "2026-01-01")
        for name, kind, account, days in (
            ("lapsed", "recent", origin["iga"], -1),
            ("recent", "recent", origin["iga"], 5),
            ("recent_elsewhere", "recent", second, 5),
            ("skipped", "skip", None, 5),
            ("rejected", "reject", None, None),
        ):
            cur.execute(
                "INSERT INTO post_locks (workspace_id, media_item_id, ig_account_id, kind, expires_at)"
                " VALUES (%s, %s, %s, %s, now() + %s * interval '1 day')",
                (origin["ws"], items[name], account, kind, days),
            )
        cur.execute(
            "INSERT INTO post_intents (workspace_id, ig_account_id, media_item_id,"
            " provider_account_ref, approval_mode, schedule_slot_at, origin)"
            " VALUES (%s, %s, %s, 'synthetic', 'manual', now() + interval '1 day', 'planned')",
            (origin["ws"], origin["iga"], items["planned"]),
        )
    async with obs.uow(ingress, origin) as conn:
        await activate(conn, origin["ws"])
    return source, second, items


async def _ask(client, workspace, account, items):
    return await client.get(
        f"/api/v1/workspaces/{workspace}/library/eligibility",
        params={"account": str(account), "item": [str(item) for item in items]},
    )


async def _answers(client, chain, account, items):
    """The read's answers by item name, in the order it gave them."""
    response = await _ask(client, chain["ws"], account, items.values())
    assert response.status_code == 200, response.json()
    assert response.headers["Cache-Control"] == "private, no-store"
    names = {item: name for name, item in items.items()}
    return {names[row.pop("id")]: row for row in response.json()["items"]}


async def _schedule(engine, chain, item, **args):
    """What the schedule command says to *item* on the first account, rolled back."""

    class Undo(Exception):
        pass

    command = Command(
        kind="schedule_item",
        workspace_id=str(chain["ws"]),
        actor_user_id=str(chain["user"]),
        channel="web",
        args={
            "media_item_id": item,
            "ig_account_id": str(chain["iga"]),
            "local_at": (datetime.now(timezone.utc) + timedelta(days=2)).strftime(
                "%Y-%m-%d %H:%M"
            ),
            **args,
        },
    )
    said = "executed", {}
    with contextlib.suppress(Undo):
        async with unit_of_work(
            engine,
            str(chain["ws"]),
            actor_kind="user",
            actor_user_id=str(chain["user"]),
            channel="web",
        ).begin() as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            try:
                await command_executors.schedule_item(conn, command)
            except CommandRefused as refused:
                said = refused.reason, refused.facts
            raise Undo
    return said


async def test_the_read_and_the_schedule_command_give_one_answer(
    ingress, origin, library, web
):
    _, _, items = library
    shown = await _answers(web, origin, origin["iga"], items)
    assert shown == {
        "post": YES,
        "credited": no("credited_excluded"),
        "too_new": no("too_recent"),
        "fresh": YES,
        "lapsed": YES,
        "recent": no("locked", "recent", overridable=True),
        "recent_elsewhere": YES,
        "skipped": no("locked", "skip", overridable=True),
        "rejected": no("locked", "reject"),
        "planned": no("live_intent"),
    }
    assert list(shown) == list(items)

    for name, answer in shown.items():
        said, facts = await _schedule(ingress, origin, items[name])
        forced, _ = await _schedule(ingress, origin, items[name], override_locks=True)
        if answer["reason"] == "locked":
            assert (said, facts) == (
                "locked",
                {key: answer[key] for key in ("in_the_way", "overridable")},
            ), name
        elif answer["reason"] == "live_intent":
            assert said == "illegal_transition", name
        elif answer["reason"] is not None:
            assert (said, facts["source_reason"]) == (
                "media_unsuitable",
                answer["reason"],
            ), name
        assert (said == "executed") is answer["eligible"], name
        assert (forced == "executed") is (answer["eligible"] or answer["overridable"])


async def test_each_account_has_its_own_history_plans_and_past_posts(
    origin, library, web
):
    _, second, items = library
    shown = await _answers(web, origin, second, items)
    assert shown["recent"] == shown["planned"] == YES
    assert shown["recent_elsewhere"] == no("locked", "recent", overridable=True)
    assert shown["skipped"] == no("locked", "skip", overridable=True)
    assert shown["post"] == no("destination_not_allowed")


async def test_a_source_that_changes_after_the_page_was_read_is_explained(
    ingress, origin, library, web, sync_conn
):
    source, _, items = library
    page = {name: items[name] for name in ("post", "fresh")}
    assert await _answers(web, origin, origin["iga"], page) == {
        "post": YES,
        "fresh": YES,
    }

    await preview.switch(ingress, origin, source, 0)
    shown = await _answers(web, origin, origin["iga"], page)
    assert shown == {"post": no("source_off"), "fresh": YES}

    await preview.switch(ingress, origin, source, 1)
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE oauth_credentials SET state = 'revoked' WHERE id = %s",
            (origin["credential"],),
        )
    shown = await _answers(web, origin, origin["iga"], page)
    assert shown == {"post": no("credential_unavailable"), "fresh": YES}


async def test_nothing_outside_the_workspace_and_its_live_accounts_is_answered(
    origin, library, web, sync_conn
):
    _, second, items = library
    other = seed_workspace_chain(sync_conn, "eligibility-other")
    strangers = {"foreign": str(other["media"]), "unknown": str(uuid4())}
    shown = await _answers(web, origin, origin["iga"], strangers)
    assert shown == {"foreign": no("not_found"), "unknown": no("not_found")}

    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE ig_accounts SET state = 'disabled' WHERE id = %s", (second,)
        )
    for workspace, account in (
        (origin["ws"], other["iga"]),
        (origin["ws"], uuid4()),
        (origin["ws"], second),
        (other["ws"], other["iga"]),
    ):
        response = await _ask(web, workspace, account, items.values())
        assert response.status_code == 404
        assert response.json() == {"detail": "not found"}


async def test_the_read_locks_sources_only_where_past_posts_are_live(ingress, origin):
    """The locks the worker's own writes wait on: every past-posts read takes
    them, and a workspace without past posts has nothing for them to protect."""

    async def statements():
        async with obs.uow(ingress, origin) as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            recorded = RecordedExecutor(conn)
            answers = await library_eligibility.for_account(
                recorded,
                workspace_id=str(origin["ws"]),
                ig_account_id=str(origin["iga"]),
                media_item_ids=[str(origin["media"])],
            )
            assert [row["reason"] for row in answers] == ["live_intent"]
            return [statement for statement, _ in recorded.calls]

    assert locking(await statements()) == []
    async with obs.uow(ingress, origin) as conn:
        await conn.execute(
            text(
                "INSERT INTO category_post_case_mix (workspace_id, source_id, category, ratio)"
                " VALUES (:ws, :sid, 'synthetic', 1)"
            ),
            {"ws": str(origin["ws"]), "sid": str(origin["src"])},
        )
        await activate(conn, origin["ws"])
    assert locking(await statements()) != []


async def test_the_filter_lists_what_the_schedule_command_takes_on_each_account(
    ingress, origin, library, web
):
    _, second, _ = library
    everything = _items(await _get(web, origin))
    for account in (str(origin["iga"]), second):
        taken = []
        for item in everything:
            said = [
                await _schedule(ingress, origin, item, ig_account_id=account, **force)
                for force in ({}, {"override_locks": True})
            ]
            if "executed" in dict(said):
                taken.append(item)
        assert 0 < len(taken) < len(everything)

        page = await _get(web, origin, usable_on=account)
        assert _items(page) == taken
        checked = await _ask(web, origin["ws"], account, taken)
        assert page["eligibility"] == checked.json()["items"]

        walked, cursor = [], {}
        for _ in taken:
            part = await _get(web, origin, usable_on=account, limit=1, **cursor)
            walked += _items(part)
            cursor = {"cursor": part["next"]}
        assert walked == taken and part["next"] is None


async def test_the_only_match_is_found_behind_a_library_of_others(
    origin, library, web, sync_conn
):
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO post_locks (workspace_id, media_item_id, kind)"
            " SELECT workspace_id, id, 'reject' FROM media_items m"
            "  WHERE workspace_id = %s AND NOT EXISTS (SELECT 1 FROM post_locks l"
            "   WHERE l.media_item_id = m.id AND l.kind = 'reject')",
            (origin["ws"],),
        )
        oldest = _insert_drive(cur, origin, "oldest", "2025-12-01")
    assert _items(await _get(web, origin))[-1] == oldest

    usable = {"usable_on": origin["iga"], "limit": 1}
    every_filter = {
        "provider": "gdrive",
        "source": origin["src"],
        "kind": "image",
        "category": "Travel",
        "date": "added",
        "from": "2025-12-01",
        "to": "2025-12-02",
        "use": "workspace_unused",
    }
    for filters in ({}, every_filter):
        page = await _get(web, origin, **usable, **filters)
        assert (_items(page), page["next"]) == ([oldest], None)
    page = await _get(web, origin, **usable, provider="instagram_past_posts")
    assert (page["items"], page["eligibility"], page["next"]) == ([], [], None)


async def test_items_that_stop_qualifying_between_pages_leave_no_gap_and_no_repeat(
    ingress, origin, library, web, sync_conn
):
    source, _, items = library
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE media_items SET created_at = '2025-12-01' WHERE id = %s",
            (items["post"],),
        )
    usable = {"usable_on": origin["iga"]}
    whole = _items(await _get(web, origin, **usable))
    first = await _get(web, origin, **usable, limit=2)
    assert _items(first) == whole[:2]
    assert len(whole) == 6 and whole[-1] == items["post"]

    # The page's own last item is rejected, and the source of the last one is Off.
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO post_locks (workspace_id, media_item_id, kind)"
            " VALUES (%s, %s, 'reject')",
            (origin["ws"], whole[1]),
        )
    await preview.switch(ingress, origin, source, 0)
    second = await _get(web, origin, **usable, limit=2, cursor=first["next"])
    third = await _get(web, origin, **usable, limit=2, cursor=second["next"])
    assert _items(second) + _items(third) == whole[2:5] and third["next"] is None


async def test_a_page_link_belongs_to_its_account_and_to_the_filter(
    origin, library, web, sync_conn
):
    _, second, _ = library
    usable = {"usable_on": str(origin["iga"]), "limit": 1}
    filtered = (await _get(web, origin, **usable))["next"]
    plain = (await _get(web, origin, limit=1))["next"]
    for params in (
        {**usable, "usable_on": second, "cursor": filtered},
        {"limit": 1, "cursor": filtered},
        {**usable, "cursor": plain},
    ):
        response = await web.get(_url(origin), params=params)
        assert response.status_code == 422
        assert response.json()["reason"] == "invalid_library_cursor"

    other = seed_workspace_chain(sync_conn, "usable-other")
    with sync_conn, sync_conn.cursor() as cur:
        cur.execute(
            "UPDATE ig_accounts SET state = 'disabled' WHERE id = %s", (second,)
        )
    for account in (other["iga"], uuid4(), second):
        response = await web.get(_url(origin), params={"usable_on": str(account)})
        assert response.status_code == 404
        assert response.json() == {"detail": "not found"}


async def test_the_filtered_page_refuses_before_it_locks_and_reads_once_after(
    ingress, origin, library
):
    asked = []

    async def page(**filters):
        async with obs.uow(ingress, origin) as conn:
            conn.info["past_posts_capability"] = foundation.capability()
            recorded = RecordedExecutor(conn)
            try:
                return await workspaces.library_page(
                    recorded, workspace_id=str(origin["ws"]), **filters
                )
            finally:
                asked[:] = [statement for statement, _ in recorded.calls]

    account = UUID(str(origin["iga"]))
    assert (await page(usable_on=account))["items"]
    last_lock = locking(asked)[-1]
    # The context the locks fix, and the page.
    assert len(asked[last_lock + 1 :]) == 2 and "page_keys" in asked[-1]

    assert await page(usable_on=uuid4()) is None
    assert locking(asked) == []
    assert await page(usable_on=account, source=uuid4()) is None
    assert locking(asked) == []
    with pytest.raises(workspaces.InvalidLibraryCursor):
        await page(usable_on=account, cursor="stale")
    assert locking(asked) == []


async def test_a_filtered_read_that_runs_out_of_time_lists_no_item(
    origin, library, web, sync_conn, monkeypatch
):
    """A write that keeps the workspace's row makes the read wait past its limit.
    The page is refused whole: no item is sent that was not checked."""
    usable = {"usable_on": str(origin["iga"])}
    with monkeypatch.context() as short, sync_conn, sync_conn.cursor() as cur:
        short.setattr(v1, "LIBRARY_READ_SECONDS", 0.5)
        cur.execute(
            "SELECT 1 FROM workspaces WHERE id = %s FOR UPDATE", (origin["ws"],)
        )
        async with asyncio.timeout(10):
            response = await web.get(_url(origin), params=usable)
    assert response.status_code == 503
    assert response.json().keys() == {"detail", "reason"}
    assert response.json()["reason"] == "library_read_timeout"
    assert _items(await _get(web, origin, **usable))

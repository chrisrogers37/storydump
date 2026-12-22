"""Which Library items can be scheduled on one account, read as svc_ingress.

The answer has to be the schedule command's. Each case is asked of the read and
then put to the command itself, rolled back, so the two are compared on the same
facts and never on a copy of the rule.
"""

import contextlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from src.api.app import create_app
from src.api.principal import Principal, current_principal
from src.services.target import command_executors, library_eligibility
from src.services.target.commands import Command, CommandRefused
from src.services.target.unit_of_work import unit_of_work
from tests.scripts import test_instagram_observations_gate as obs
from tests.scripts import test_instagram_sources_gate as foundation
from tests.scripts import test_past_posts_preview_gate as preview
from tests.scripts.conftest import seed_workspace_chain
from tests.scripts.test_destination_readiness_gate import locking
from tests.scripts.test_instagram_progress_gate import RecordedExecutor
from tests.scripts.test_library_page_gate import _insert_drive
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

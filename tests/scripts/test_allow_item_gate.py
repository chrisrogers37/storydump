"""A Reject taken back, EXECUTED: as `svc_ingress`, through the real port, on the
replayed target schema.

What only PostgreSQL can say, and so is pinned here rather than in
`tests/src/services/target/test_command_executors.py`:

- **The login may end a lock**, though it may not delete one (`09_grants.sql`).
- **The item is back where it stood**: the clock's draw, the schedule command and
  a planned story that waited take it again, and its place in line is the same.
- **Only the Reject goes.** Whatever else keeps an item out still does.
- **Only this workspace's item**, by the statement's own words and by the policy.
- **The Library says which items are rejected**, and lists them alone.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from src.services.target import (  # noqa: I001 (the port first: the registry cycle)
    commands,
    category_mix,
    intent_ledger,
    workspaces,
)
from src.services.target.commands import CommandRefused

from tests.scripts.conftest import in_tenant, ingress_world
from tests.scripts.test_schedule_verbs_gate import (
    _account,
    _cadence,
    _command,
    _item,
    _local,
    _lock,
    _member,
    _sql,
    _workspace,
    refusal,
    run,
    schedule,
    schedule_refused,
)
from tests.scripts.test_set_item_link_gate import _audits

pytestmark = [pytest.mark.integration, pytest.mark.slow]

#: The gates' shared world (`tests/scripts/conftest.py`), re-registered as this
#: module's own: a replayed schema, as its owner and as `svc_ingress`.
world = ingress_world


#: What the Library says of a rejected item: a mark with no end.
REJECTED = [{"kind": "reject", "until": None}]


def _reject(world, w, item):
    """A person rejects a waiting story of *item*."""
    run(
        world,
        w,
        "reject",
        intent_id=_cadence(world, w, item=item, hours=0, state="awaiting_approval"),
    )


def _read(world, w, read):
    return asyncio.run(in_tenant(world["ingress"], w["ws"], w["user"], read))


def _drawn_from(world, w):
    """The files the clock's draw can land on for the workspace's account."""

    async def read(session):
        rows = await session.execute(
            text(f"SELECT m.id::text FROM media_items m{category_mix.ELIGIBLE_SQL}"),
            {"ws": w["ws"], "acct": w["account"]},
        )
        return set(rows.scalars())

    return _read(world, w, read)


def _library(world, w, **filters):
    """The Library's items, each with what keeps it back (`marks`)."""

    async def read(session):
        return await workspaces.library_page(session, workspace_id=w["ws"], **filters)

    return {str(row["id"]): row["marks"] for row in _read(world, w, read)["items"]}


def _place(world, item):
    return _sql(
        world,
        "SELECT times_posted, last_posted_at, state FROM media_items WHERE id = %s",
        (item,),
    )


class TestAllowItem:
    def test_a_member_takes_a_reject_back_and_the_item_is_where_it_was(self, world):
        w = _workspace(world, "allow")
        item, other = _item(world, w), _item(world, w)
        _sql(
            world,
            "UPDATE media_items SET times_posted = 2,"
            " last_posted_at = now() - interval '90 days' WHERE id = %s",
            (item,),
        )
        place = _place(world, item)
        _reject(world, w, item)
        assert _drawn_from(world, w) == {other}
        refused = schedule_refused(world, w, item, _local())
        assert refused.facts["in_the_way"] == ["reject"]

        member = _member(world, w)
        result = run(world, w, "allow_item", user=member, media_item_id=item)

        assert result.outcome == "executed"
        assert result.data == {"media_item_id": item, "was_rejected": True}
        assert _drawn_from(world, w) == {item, other}
        assert _place(world, item) == place
        ((actor, by, channel, from_state, to_state, detail),) = _audits(world, item)
        assert (actor, by, channel) == ("user", member, "cli")
        assert from_state == to_state == "available"
        assert detail == {"v": 1, "event": "allowed_again"}
        assert schedule(world, w, item, _local()).outcome == "executed"

    def test_a_second_tap_is_no_error_and_writes_nothing(self, world):
        w = _workspace(world, "allow-twice")
        item = _item(world, w)
        _reject(world, w, item)
        run(world, w, "allow_item", media_item_id=item)

        again = run(world, w, "allow_item", media_item_id=item)

        assert again.outcome == "executed"
        assert again.data == {"media_item_id": item, "was_rejected": False}
        assert len(_audits(world, item)) == 1

    def test_of_two_at_once_the_one_that_began_first_can_come_second(self, world):
        """Its own `now()` is older than the end the other one wrote."""
        w = _workspace(world, "allow-at-once")
        item = _item(world, w)
        _reject(world, w, item)
        command = _command(w, "allow_item", w["user"], {"media_item_id": item})

        def allow(session):
            return commands.execute(session, command)

        async def began_first(session):
            began = (await session.execute(text("SELECT now()"))).scalar_one()
            other = await in_tenant(world["ingress"], w["ws"], w["user"], allow)
            ended = await session.execute(
                text("SELECT max(expires_at) FROM post_locks WHERE media_item_id = :m"),
                {"m": item},
            )
            assert ended.scalar_one() > began, "the order this test is about"
            return other, await allow(session)

        other, second = _read(world, w, began_first)

        assert other.data["was_rejected"] and not second.data["was_rejected"]
        assert len(_audits(world, item)) == 1

    def test_a_reject_that_meets_the_allowing_is_the_later_one(
        self, world, monkeypatch
    ):
        """Another story of the item is rejected while the item is being allowed:
        its Reject stands, so its cards are the next to be told."""
        w = _workspace(world, "allow-and-reject")
        item = _item(world, w)
        _reject(world, w, item)
        other = _cadence(world, w, item=item, hours=3, state="awaiting_approval")
        stories, rejecting = intent_ledger.rejected_until_now, []

        async def once_the_other_waits(session, **kw):
            command = _command(w, "reject", w["user"], {"intent_id": other})
            rejecting.append(
                asyncio.create_task(
                    in_tenant(
                        world["ingress"],
                        w["ws"],
                        w["user"],
                        lambda s: commands.execute(s, command),
                    )
                )
            )
            waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
            for _ in range(200):
                if (await session.execute(waiting)).scalar_one():
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("the Reject never met the allowing")
            return await stories(session, **kw)

        monkeypatch.setattr(intent_ledger, "rejected_until_now", once_the_other_waits)

        async def both(session):
            command = _command(w, "allow_item", w["user"], {"media_item_id": item})
            return await commands.execute(session, command)

        async def run_both():
            allowed = await in_tenant(world["ingress"], w["ws"], w["user"], both)
            return allowed, await rejecting[0]

        allowed, rejected = asyncio.run(run_both())

        assert allowed.data["was_rejected"] and rejected.data["state"] == "rejected"
        assert _library(world, w) == {item: REJECTED}
        left = _read(
            world, w, lambda s: stories(s, workspace_id=w["ws"], media_item_id=item)
        )
        assert left == [other]

    def test_the_next_reject_holds_again(self, world):
        w = _workspace(world, "allow-then-reject")
        item = _item(world, w)
        _reject(world, w, item)
        run(world, w, "allow_item", media_item_id=item)
        assert _drawn_from(world, w) == {item}

        _reject(world, w, item)

        assert _drawn_from(world, w) == set()
        assert _library(world, w) == {item: REJECTED}

    @pytest.mark.parametrize(
        "kind", ["skip", "recent", "unsupported", "hold", "seasonal"]
    )
    def test_another_lock_still_keeps_it_out(self, world, kind):
        w = _workspace(world, f"allow-{kind}")
        item = _item(world, w)
        # The rest after a post is one account's, every other lock the workspace's.
        _lock(world, w, item, kind, account=w["account"] if kind == "recent" else None)
        _reject(world, w, item)

        run(world, w, "allow_item", media_item_id=item)

        assert _drawn_from(world, w) == set()
        assert schedule_refused(world, w, item, _local()).facts["in_the_way"] == [kind]

    @pytest.mark.parametrize("state", ["missing", "unsupported"])
    def test_an_item_that_is_gone_or_cannot_be_posted_stays_out(self, world, state):
        """Its file left the folder, or Instagram can't take it."""
        w = _workspace(world, f"allow-{state}")
        item = _item(world, w)
        _reject(world, w, item)
        _sql(world, "UPDATE media_items SET state = %s WHERE id = %s", (state, item))

        run(world, w, "allow_item", media_item_id=item)

        assert _drawn_from(world, w) == set()
        assert _library(world, w) == {}
        ((_, _, now_state),) = _place(world, item)
        assert now_state == state

    def test_a_removed_item_is_refused_and_stays_rejected(self, world):
        w = _workspace(world, "allow-removed")
        item = _item(world, w)
        _reject(world, w, item)
        _sql(world, "UPDATE media_items SET state = 'removed' WHERE id = %s", (item,))

        err = refusal(world, w, "allow_item", media_item_id=item)

        assert err.reason == "locked"
        assert err.facts == {"in_the_way": ["item_removed"], "overridable": False}
        assert _audits(world, item) == []
        _sql(world, "UPDATE media_items SET state = 'available' WHERE id = %s", (item,))
        assert _library(world, w) == {item: REJECTED}

    @pytest.mark.parametrize("login", ["ingress", "owner"])
    def test_another_workspaces_item_is_not_found_and_stays_rejected(
        self, world, login
    ):
        """The tables' owner reads past the policies, so there the statement's own
        workspace is the only fence."""
        mine = _workspace(world, f"allow-mine-{login}")
        theirs = _workspace(world, f"allow-theirs-{login}")
        item = _item(world, theirs)
        _reject(world, theirs, item)
        command = _command(mine, "allow_item", mine["user"], {"media_item_id": item})
        ((owner,),) = _sql(world, "SELECT current_user")

        with pytest.raises(CommandRefused) as err:
            asyncio.run(
                in_tenant(
                    world[login],
                    mine["ws"],
                    mine["user"],
                    lambda session: commands.execute(session, command),
                    channel="cli",
                    expect_user=owner if login == "owner" else "svc_ingress",
                )
            )

        assert err.value.reason == "not_found"
        assert err.value.facts == {"missing": "item"}
        assert _library(world, theirs) == {item: REJECTED}

    def test_a_planned_story_that_waited_goes_out_after_all(self, world):
        """The item was planned on a second account when the first one's story was
        rejected. At its time that plan would end, saying the item is locked."""
        w = _workspace(world, "allow-planned")
        item, second = _item(world, w), _account(world, w)
        planned = schedule(world, w, item, _local(), account=second).data["intent_id"]
        _reject(world, w, item)
        _sql(
            world,
            "UPDATE post_intents SET schedule_slot_at = now() - interval '1 minute'"
            " WHERE id = %s",
            (planned,),
        )
        missed = (
            "SELECT o_reason FROM fn_planned_misses(1000, interval '1 hour')"
            " WHERE o_id = %s"
        )
        due = "SELECT o_id::text FROM fn_prompts_due(1000, interval '1 hour') WHERE o_id = %s"
        assert _sql(world, missed, (planned,)) == [("item_locked",)]
        assert _sql(world, due, (planned,)) == []

        run(world, w, "allow_item", media_item_id=item)

        assert _sql(world, missed, (planned,)) == []
        assert _sql(world, due, (planned,)) == [(planned,)]


def test_the_library_says_which_items_are_rejected_and_lists_them_alone(world):
    w = _workspace(world, "allow-library")
    rejected, skipped, free = (_item(world, w) for _ in range(3))
    _reject(world, w, rejected)
    _lock(world, w, skipped, "skip")

    assert _library(world, w) == {rejected: REJECTED, skipped: [], free: []}
    assert _library(world, w, use="workspace_rejected") == {rejected: REJECTED}

    run(world, w, "allow_item", media_item_id=rejected)

    assert _library(world, w) == {rejected: [], skipped: [], free: []}
    assert _library(world, w, use="workspace_rejected") == {}

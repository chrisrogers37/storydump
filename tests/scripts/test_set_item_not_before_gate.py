"""An item's Not before date, EXECUTED as `svc_ingress`, through the real
port, on the replayed target schema.

What only PostgreSQL can say, and so is pinned here rather than in
`tests/src/services/target/test_set_item_not_before.py`:

- **The login may set and end it.** `svc_ingress` inserts and updates
  `post_locks` and may not delete from it (`09_grants.sql`).
- **The day begins at midnight in the workspace's zone.**
- **Planning by hand goes by the story's own day**, and what it lets through is
  served then: the serve door's own rule finds nothing in the way.
- **A story from before the day is in the way**, on any account.
- **Only this workspace's item.**
"""

from __future__ import annotations

import pytest

from src.services.target import vocabulary
from src.utils.datetime_utils import parse_iso_timestamp

from tests.scripts.conftest import ingress_world
from tests.scripts.test_allow_item_gate import _drawn_from, _library
from tests.scripts.test_schedule_verbs_gate import (
    _account,
    _cadence,
    _instant,
    _item,
    _local,
    _lock,
    _member,
    _row,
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


def _day(days, tz="UTC") -> str:
    return _local(days=days, tz=tz).split()[0]


def _set(world, w, item, day, **who):
    return run(
        world, w, "set_item_not_before", media_item_id=item, not_before=day, **who
    )


def _refused(world, w, item, day):
    return refusal(world, w, "set_item_not_before", media_item_id=item, not_before=day)


def _locks(world, item):
    """The item's locks: the kind, the account, the end, and whether it is over."""
    return _sql(
        world,
        "SELECT kind, ig_account_id, expires_at, expires_at <= now()"
        " FROM post_locks WHERE media_item_id = %s",
        (item,),
    )


class TestTheDate:
    @pytest.mark.parametrize("tz", ["UTC", "America/New_York", "Asia/Tokyo"])
    def test_a_member_sets_it_from_midnight_in_the_workspaces_zone(self, world, tz):
        w = _workspace(world, f"date-{tz}", tz=tz)
        item, day = _item(world, w), _day(40, tz)
        member = _member(world, w)

        result = _set(world, w, item, day, user=member)

        assert result.data == {"media_item_id": item, "not_before": day}
        ((kind, account, until, over),) = _locks(world, item)
        assert (kind, account, over) == ("seasonal", None, False)
        assert until == _instant(f"{day} 00:00", tz)
        ((actor, by, channel, from_state, to_state, detail),) = _audits(world, item)
        assert (actor, by, channel) == ("user", member, "cli")
        assert from_state == to_state == "available"
        assert detail == {"v": 1, "event": "not_before", "date": day}

    def test_until_then_the_planner_leaves_it_out_and_the_library_names_it(self, world):
        w = _workspace(world, "date-out")
        item, other = _item(world, w), _item(world, w)
        assert _drawn_from(world, w) == {item, other}
        assert _library(world, w)[item] == []

        _set(world, w, item, _day(40))

        assert _drawn_from(world, w) == {other}
        (mark,) = _library(world, w)[item]
        assert mark["kind"] == "seasonal"
        assert parse_iso_timestamp(mark["until"]) == _instant(
            f"{_day(40)} 00:00", "UTC"
        )
        assert _library(world, w)[other] == []

        _set(world, w, item, None)
        assert _drawn_from(world, w) == {item, other}
        assert _library(world, w)[item] == []

    def test_another_date_moves_it_and_null_takes_it_away(self, world):
        w = _workspace(world, "date-moves")
        item = _item(world, w)
        _set(world, w, item, _day(40))
        _set(world, w, item, _day(20))
        ((_, _, until, _),) = _locks(world, item)
        assert until == _instant(f"{_day(20)} 00:00", "UTC")

        for _ in range(2):
            assert _set(world, w, item, None).data["not_before"] is None
        ((_, _, _, over),) = _locks(world, item)
        assert over is True
        dates = [detail["date"] for *_, detail in _audits(world, item)]
        assert dates == [_day(40), _day(20), None], "the second tap writes nothing"
        assert _drawn_from(world, w) == {item}

        _set(world, w, item, _day(30))
        ((_, _, _, over),) = _locks(world, item)
        assert over is False

    def test_today_is_refused_by_the_workspaces_own_calendar(self, world):
        """Ends of the world: somewhere it is already tomorrow."""
        for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
            w = _workspace(world, f"date-today-{tz}", tz=tz)
            item = _item(world, w)
            for days in (0, -1):
                assert _refused(world, w, item, _day(days, tz)).facts == {
                    "at_rule": "past"
                }
            assert _locks(world, item) == []
            assert _set(world, w, item, _day(1, tz)).outcome == "executed"

    def test_no_further_ahead_than_a_story_can_be_planned(self, world):
        w = _workspace(world, "date-far")
        item = _item(world, w)
        horizon = vocabulary.PLAN_HORIZON_DAYS
        assert _refused(world, w, item, _day(horizon + 1)).facts == {
            "at_rule": "horizon"
        }
        assert _set(world, w, item, _day(horizon)).outcome == "executed"

    def test_only_on_the_workspaces_own_item(self, world):
        mine, theirs = _workspace(world, "date-mine"), _workspace(world, "date-theirs")
        item = _item(world, theirs)
        _set(world, theirs, item, _day(40))
        for day in (_day(20), None):
            err = _refused(world, mine, item, day)
            assert (err.reason, err.facts) == ("not_found", {"missing": "item"})
        ((_, _, until, _),) = _locks(world, item)
        assert until == _instant(f"{_day(40)} 00:00", "UTC")

    def test_not_on_a_removed_item(self, world):
        w = _workspace(world, "date-removed")
        item = _item(world, w, state="removed")
        err = _refused(world, w, item, _day(40))
        assert err.facts == {"in_the_way": ["item_removed"], "overridable": False}
        assert _locks(world, item) == [] and _audits(world, item) == []


class TestAStoryFromBeforeTheDayIsInTheWay:
    def test_planned_on_any_account_and_only_before_the_day(self, world):
        w = _workspace(world, "waits")
        item = _item(world, w)
        other = _account(world, w)
        story = schedule(
            world, w, item, _local(days=10, hour=23, minute=59), account=other
        ).data

        err = _refused(world, w, item, _day(11))

        assert err.reason == "illegal_transition"
        existing = err.facts["existing"]
        assert (existing["intent_id"], existing["state"], existing["origin"]) == (
            story["intent_id"],
            "scheduled",
            "planned",
        )
        assert _locks(world, item) == [] and _audits(world, item) == []
        # The story's own day is no day before it.
        assert _set(world, w, item, _day(10)).outcome == "executed"

    def test_waiting_in_the_queue(self, world):
        w = _workspace(world, "waits-now")
        item = _item(world, w)
        _cadence(world, w, item=item, hours=-1, state="awaiting_approval")
        err = _refused(world, w, item, _day(20))
        assert err.facts["existing"]["state"] == "awaiting_approval"

    def test_not_once_it_has_ended(self, world):
        w = _workspace(world, "waits-no-more")
        item = _item(world, w)
        _cadence(world, w, item=item, hours=-1, state="skipped")
        assert _set(world, w, item, _day(20)).outcome == "executed"


class TestPlanningByHandGoesByTheStorysOwnDay:
    """The relation judges an item's locks now, and a story runs at its time."""

    @pytest.mark.parametrize("tz", ["UTC", "America/New_York"])
    def test_from_the_first_minute_of_the_day_on(self, world, tz):
        w = _workspace(world, f"plan-{tz}", tz=tz)
        item, day = _item(world, w), _day(20, tz)
        _set(world, w, item, day)

        for override in (False, True):
            err = schedule_refused(
                world,
                w,
                item,
                _local(days=19, hour=23, minute=59, tz=tz),
                override_locks=override,
            )
            assert err.reason == "locked"
            assert err.facts == {
                "in_the_way": ["seasonal"],
                "overridable": False,
                "not_before": day,
            }
        out = schedule(world, w, item, f"{day} 00:00")
        assert out.outcome == "executed" and out.data["overridden"] == []

    def test_the_accounts_clock_plans_and_the_workspaces_day_judges(self, world):
        """An account east of the workspace: its morning of the day comes
        before the workspace's day begins."""
        w = _workspace(world, "plan-zones", tz="America/New_York")
        item, day = _item(world, w), _day(20, "America/New_York")
        tokyo = _account(world, w, tz="Asia/Tokyo")
        _set(world, w, item, day)
        err = schedule_refused(world, w, item, f"{day} 09:00", account=tokyo)
        assert err.facts["not_before"] == day
        assert (
            schedule(world, w, item, f"{day} 20:00", account=tokyo).outcome
            == "executed"
        )

    def test_what_is_planned_so_is_served_when_its_time_comes(self, world):
        """The serve door's own rule, asked at the story's time."""
        w = _workspace(world, "plan-served")
        item, day = _item(world, w), _day(20)
        _set(world, w, item, day)
        story = schedule(world, w, item, f"{day} 00:00").data["intent_id"]
        ((in_the_way,),) = _sql(
            world,
            "SELECT count(*) FROM post_locks l JOIN post_intents i"
            " ON i.media_item_id = l.media_item_id WHERE i.id = %s"
            " AND (l.expires_at IS NULL OR l.expires_at > i.schedule_slot_at)",
            (story,),
        )
        assert in_the_way == 0

    def test_another_lock_stays_what_it_was(self, world):
        w = _workspace(world, "plan-both")
        item, day = _item(world, w), _day(20)
        _set(world, w, item, day)
        _lock(world, w, item, "skip")
        err = schedule_refused(world, w, item, f"{day} 09:00")
        assert err.facts == {"in_the_way": ["skip"], "overridable": True}
        early = schedule_refused(world, w, item, _local(days=2), override_locks=True)
        assert early.facts["in_the_way"] == ["seasonal", "skip"]
        _lock(world, w, item, "reject")
        err = schedule_refused(world, w, item, f"{day} 09:00", override_locks=True)
        assert err.facts["overridable"] is False
        assert "reject" in err.facts["in_the_way"]

    def test_a_season_without_an_end_refuses_every_day(self, world):
        w = _workspace(world, "plan-endless")
        item = _item(world, w)
        _lock(world, w, item, "seasonal")
        err = schedule_refused(world, w, item, _local(days=300))
        assert err.facts == {"in_the_way": ["seasonal"], "overridable": False}


class TestMovingAPlannedStoryGoesByItsNewDay:
    def _planned(self, world, name):
        w = _workspace(world, name)
        item, day = _item(world, w), _day(20)
        _set(world, w, item, day)
        story = schedule(world, w, item, _local(days=25)).data["intent_id"]
        return w, item, day, story

    def test_to_the_day_and_not_before_it(self, world):
        w, _, day, story = self._planned(world, "move-date")
        before = _row(world, story)["schedule_slot_at"]
        err = refusal(
            world,
            w,
            "reschedule_item",
            intent_id=story,
            local_at=_local(days=19, hour=23, minute=59),
        )
        assert (err.reason, err.facts["not_before"]) == ("locked", day)
        assert _row(world, story)["schedule_slot_at"] == before

        run(world, w, "reschedule_item", intent_id=story, local_at=f"{day} 00:00")
        moved = parse_iso_timestamp(_row(world, story)["schedule_slot_at"])
        assert moved == _instant(f"{day} 00:00", "UTC")

    def test_a_repeat_can_be_set_on_it(self, world):
        w, _, _, story = self._planned(world, "move-repeat")
        out = run(
            world,
            w,
            "reschedule_item",
            intent_id=story,
            repeat={"unit": "day", "every": 7},
        )
        assert out.data["repeat"]["unit"] == "day"

    def test_a_skip_it_was_planned_past_does_not_stop_it_either(self, world):
        """As without a date: a planned story's warnings were answered."""
        w, item, day, story = self._planned(world, "move-skip")
        _lock(world, w, item, "skip")
        out = run(world, w, "reschedule_item", intent_id=story, local_at=f"{day} 09:00")
        assert out.outcome == "executed"

    def test_a_rejected_item_still_stops_it(self, world):
        w, item, day, story = self._planned(world, "move-reject")
        _lock(world, w, item, "reject")
        err = refusal(
            world, w, "reschedule_item", intent_id=story, local_at=f"{day} 09:00"
        )
        assert err.reason == "media_unsuitable"

"""An item's Not before date, at the SQL seam: the lock
`set_item_not_before` writes and ends and its audit rows, the refusals it
decides in Python, and how planning by hand judges the date by the story's own
time.

What only PostgreSQL can say (when a day begins in a zone, the login's grant,
the draw and the serve door) is the gate's:
`tests/scripts/test_set_item_not_before_gate.py`.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from src.services.target.commands import Command, CommandRefused  # noqa: I001 (the port first: the registry cycle)
from src.services.target import command_executors, source_policy, vocabulary
from tests.src.services.target.test_provisioning import _ScriptedExecutor

WS = "7a1c3d5e-0000-4000-8000-000000000001"
USER = "7a1c3d5e-0000-4000-8000-000000000002"
ACCOUNT = "7a1c3d5e-0000-4000-8000-00000000000a"
ITEM = "7a1c3d5e-0000-4000-8000-00000000000b"
STORY = "7a1c3d5e-0000-4000-8000-00000000000c"
TODAY = date(2027, 7, 14)
#: December 1 begins in New York.
FIRST = datetime(2027, 12, 1, 5, 0, tzinfo=timezone.utc)


def _command(kind="set_item_not_before", **args) -> Command:
    return Command(
        kind=kind,
        workspace_id=WS,
        actor_user_id=USER,
        channel="web",
        args={"media_item_id": ITEM, **args},
    )


ITEM_ROW = (1, {"state": "available"})
FIRST_DAY = (1, {"today": TODAY, "at": FIRST})
NOTHING_WAITS = (0, None)
WRITTEN = (1, None)


@pytest.fixture(autouse=True)
def the_planners_locks(monkeypatch):
    """The prefix the planner takes too; what it locks is the gate's to show."""
    prefix = AsyncMock(return_value=None)
    monkeypatch.setattr(source_policy, "suitability_context", prefix)
    return prefix


class TestTheDateIsSet:
    async def test_as_a_lock_that_ends_when_the_day_begins(self, the_planners_locks):
        ex = _ScriptedExecutor(ITEM_ROW, FIRST_DAY, NOTHING_WAITS, WRITTEN, WRITTEN)
        result = await command_executors.set_item_not_before(
            ex, _command(not_before="2027-12-01")
        )
        assert result.outcome == "executed"
        assert result.data == {"media_item_id": ITEM, "not_before": "2027-12-01"}
        item, _, waits, lock, audit = ex.statements
        assert "FOR UPDATE" in item[0], "a story planned meanwhile waits its turn"
        assert "schedule_slot_at < :at" in waits[0]
        assert "INSERT INTO post_locks" in lock[0] and "'seasonal'" in lock[0]
        assert "DO UPDATE SET expires_at = EXCLUDED.expires_at" in lock[0]
        assert lock[1] == {"ws": WS, "media": ITEM, "at": FIRST, "u": USER}
        assert audit[1]["from_state"] == audit[1]["to_state"] == "available"
        assert json.loads(audit[1]["detail"]) == {
            "v": 1,
            "event": "not_before",
            "date": "2027-12-01",
        }
        the_planners_locks.assert_awaited_once()

    async def test_null_ends_it_now_and_reads_no_date(self):
        ended = (1, {"id": "7a1c3d5e-0000-4000-8000-00000000000d"})
        ex = _ScriptedExecutor(ITEM_ROW, ended, WRITTEN)
        result = await command_executors.set_item_not_before(
            ex, _command(not_before=None)
        )
        assert result.data == {"media_item_id": ITEM, "not_before": None}
        sql, params = ex.statements[1]
        assert "UPDATE post_locks l SET expires_at = now()" in sql
        assert "kind = 'seasonal'" in sql
        assert params == {"ws": WS, "media": ITEM}
        assert json.loads(ex.statements[2][1]["detail"])["date"] is None

    async def test_null_on_an_item_without_one_writes_nothing(self):
        ex = _ScriptedExecutor(ITEM_ROW, (0, None))
        result = await command_executors.set_item_not_before(
            ex, _command(not_before=None)
        )
        assert result.data == {"media_item_id": ITEM, "not_before": None}
        assert len(ex.statements) == 2, "no audit row"


class TestTheDateIsRefused:
    @pytest.mark.parametrize(
        "given", ["Dec 1", "2027-12-1", "2027-12-01 00:00", 20271201]
    )
    async def test_when_it_is_no_date(self, given):
        ex = _ScriptedExecutor()
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(ex, _command(not_before=given))
        assert refused.value.reason == "invalid_args" and ex.statements == []

    async def test_when_the_calendar_has_no_such_day(self):
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(
                _ScriptedExecutor(), _command(not_before="2027-02-30")
            )
        assert refused.value.facts == {"at_rule": "not_a_date"}

    async def test_when_it_is_left_out(self):
        """A missing key is a mistake, never a date taken away."""
        ex = _ScriptedExecutor()
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(ex, _command())
        assert refused.value.reason == "invalid_args" and ex.statements == []

    @pytest.mark.parametrize(
        "day, rule",
        [
            (TODAY - timedelta(days=1), "past"),
            (TODAY, "past"),
            (TODAY + timedelta(days=vocabulary.PLAN_HORIZON_DAYS + 1), "horizon"),
        ],
    )
    async def test_when_it_would_do_nothing_or_is_too_far(self, day, rule):
        """From today on is every photo's rule already."""
        ex = _ScriptedExecutor(ITEM_ROW, FIRST_DAY)
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(
                ex, _command(not_before=day.isoformat())
            )
        assert refused.value.reason == "invalid_args"
        assert refused.value.facts == {"at_rule": rule}
        assert len(ex.statements) == 2, "nothing is written"

    @pytest.mark.parametrize("days", [1, vocabulary.PLAN_HORIZON_DAYS])
    async def test_but_not_at_either_end(self, days):
        day = TODAY + timedelta(days=days)
        ex = _ScriptedExecutor(ITEM_ROW, FIRST_DAY, NOTHING_WAITS, WRITTEN, WRITTEN)
        result = await command_executors.set_item_not_before(
            ex, _command(not_before=day.isoformat())
        )
        assert result.data["not_before"] == day.isoformat()

    async def test_while_a_story_from_before_that_day_waits(self):
        slot = datetime(2027, 7, 14, 18, 0, tzinfo=timezone.utc)
        waiting = {
            "id": STORY,
            "state": "awaiting_approval",
            "origin": "cadence",
            "cancel_requested": False,
            "schedule_slot_at": slot,
        }
        ex = _ScriptedExecutor(ITEM_ROW, FIRST_DAY, (1, waiting))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(
                ex, _command(not_before="2027-12-01")
            )
        assert refused.value.reason == "illegal_transition"
        assert refused.value.facts == {
            "existing": {
                "intent_id": STORY,
                "state": "awaiting_approval",
                "origin": "cadence",
                "cancel_requested": False,
                "schedule_slot_at": slot.isoformat(),
            }
        }
        assert len(ex.statements) == 3, "nothing is written"

    @pytest.mark.parametrize("day", ["2027-12-01", None])
    async def test_on_a_removed_item(self, day):
        ex = _ScriptedExecutor((1, {"state": "removed"}))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(ex, _command(not_before=day))
        assert refused.value.reason == "locked"
        assert refused.value.facts["in_the_way"] == ["item_removed"]
        assert len(ex.statements) == 1

    async def test_on_an_item_that_is_not_the_workspaces(self):
        ex = _ScriptedExecutor((0, None))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.set_item_not_before(
                ex, _command(not_before="2027-12-01")
            )
        assert (refused.value.reason, refused.value.facts) == (
            "not_found",
            {"missing": "item"},
        )


def _verdict(*blocking, warning=(), base=True):
    return dict(
        provider="gdrive",
        suitable=not blocking and not warning and base,
        base_suitable=base,
        reason="locked" if blocking or warning else None,
        live_intent_conflict=False,
        blocking_locks=list(blocking),
        warning_locks=list(warning),
    )


def _date(over: bool):
    return (1, {"over": over, "day": "2027-12-01"})


INSTANT = (
    1,
    {
        "at": FIRST + timedelta(days=9),
        "now": datetime(2027, 7, 14, 12, 0, tzinfo=timezone.utc),
        "horizon": datetime(2028, 7, 13, 12, 0, tzinfo=timezone.utc),
    },
)


class TestPlanningByHandGoesByTheStorysOwnDay:
    """The relation judges an item's locks now. A planned story runs later."""

    def _schedule(self, **args):
        return _command(
            "schedule_item",
            ig_account_id=ACCOUNT,
            local_at="2027-12-10 09:00",
            **args,
        )

    def _found(self, *more):
        account = (1, {"provider_account_ref": "ref-1", "eff_tz": "America/New_York"})
        return _ScriptedExecutor(account, ITEM_ROW, INSTANT, *more)

    async def test_from_the_date_on_it_goes_through(self, monkeypatch):
        verdict = AsyncMock(return_value=[_verdict("seasonal")])
        monkeypatch.setattr(source_policy, "suitability", verdict)
        born = (1, {"id": STORY, "workspace_id": WS, "repeat": None})
        ex = self._found(_date(True), born, WRITTEN, (1, []))
        result = await command_executors.schedule_item(ex, self._schedule())
        assert result.outcome == "executed" and result.data["overridden"] == []
        sql, params = ex.statements[3]
        assert "kind = 'seasonal'" in sql and "expires_at <= :at" in sql
        assert params["at"] == INSTANT[1]["at"], "the planned time, not now"

    @pytest.mark.parametrize("override", [False, True])
    async def test_before_it_the_refusal_names_the_day(self, monkeypatch, override):
        verdict = AsyncMock(return_value=[_verdict("seasonal")])
        monkeypatch.setattr(source_policy, "suitability", verdict)
        ex = self._found(_date(False))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.schedule_item(
                ex, self._schedule(override_locks=override)
            )
        assert refused.value.reason == "locked"
        assert refused.value.facts == {
            "in_the_way": ["seasonal"],
            "overridable": False,
            "not_before": "2027-12-01",
        }
        assert len(ex.statements) == 4, "nothing is written"

    async def test_what_else_is_in_the_way_still_is(self, monkeypatch):
        """A date that is over by then leaves the other locks as they are."""
        verdict = AsyncMock(return_value=[_verdict("seasonal", warning=["skip"])])
        monkeypatch.setattr(source_policy, "suitability", verdict)
        ex = self._found(_date(True))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.schedule_item(ex, self._schedule())
        assert refused.value.facts == {"in_the_way": ["skip"], "overridable": True}


class TestMovingAPlannedStoryGoesByItsNewDay:
    STORY_ROW = (
        1,
        {
            "id": STORY,
            "workspace_id": WS,
            "media_item_id": ITEM,
            "state": "scheduled",
            "origin": "planned",
            "cancel_requested": False,
            "eff_tz": "America/New_York",
            "schedule_slot_at": FIRST + timedelta(days=3),
        },
    )

    def _move(self, local_at="2027-12-10 09:00"):
        return _command("reschedule_item", intent_id=STORY, local_at=local_at)

    @pytest.fixture(autouse=True)
    def a_dated_item(self, monkeypatch):
        monkeypatch.setattr(source_policy, "intent_context", AsyncMock())
        monkeypatch.setattr(
            source_policy,
            "intent_suitability",
            AsyncMock(return_value=_verdict("seasonal")),
        )

    async def test_from_the_date_on_it_moves(self):
        ex = _ScriptedExecutor(
            self.STORY_ROW, INSTANT, _date(True), (1, {"repeat": None}), WRITTEN
        )
        result = await command_executors.reschedule_item(ex, self._move())
        assert result.outcome == "executed"
        assert ex.statements[2][1]["at"] == INSTANT[1]["at"]

    async def test_before_it_the_story_stays_and_the_refusal_names_the_day(self):
        ex = _ScriptedExecutor(self.STORY_ROW, INSTANT, _date(False))
        with pytest.raises(CommandRefused) as refused:
            await command_executors.reschedule_item(ex, self._move())
        assert refused.value.reason == "locked"
        assert refused.value.facts["not_before"] == "2027-12-01"
        assert len(ex.statements) == 3, "nothing is written"

    async def test_a_lock_without_a_date_stops_it_as_before(self, monkeypatch):
        monkeypatch.setattr(
            source_policy,
            "intent_suitability",
            AsyncMock(return_value=_verdict("reject")),
        )
        ex = _ScriptedExecutor(self.STORY_ROW, INSTANT)
        with pytest.raises(CommandRefused) as refused:
            await command_executors.reschedule_item(ex, self._move())
        assert refused.value.reason == "media_unsuitable"
        assert refused.value.facts == {
            "source_reason": "locked",
            "in_the_way": ["reject"],
        }, "which lock it is, as scheduling names it"

    @pytest.mark.parametrize(
        "origin, in_the_way",
        [("planned", ["reject"]), ("cadence", ["reject", "recent"])],
    )
    async def test_a_refusal_names_only_the_locks_that_stop_the_story(
        self, monkeypatch, origin, in_the_way
    ):
        """A planned story's warnings were answered when it was planned, so they
        are not in its way."""
        monkeypatch.setattr(
            source_policy,
            "intent_suitability",
            AsyncMock(return_value=_verdict("reject", warning=["recent"])),
        )
        intent = {"id": STORY, "origin": origin, "_suitability_context": None}
        with pytest.raises(CommandRefused) as refused:
            await command_executors._admit_media(
                None, self._move(), intent, require_validation=True
            )
        assert refused.value.facts == {
            "source_reason": "locked",
            "in_the_way": in_the_way,
        }

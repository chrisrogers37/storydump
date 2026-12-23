"""The publish pipeline's notices, at the unit. The review card's one
sentence when a float is spent names the minutes since the float began when
the row carries that start, and falls back to "several tries" for any start
it cannot read — including a naive/aware mix, which raises `TypeError`, not
`ValueError` (#1306). After the run the operators hear what it gave up
(`given_up`)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.services.target.publish_pipeline import (
    _note_drift,
    _poison_notice,
    _tell_ops,
)


class _Ctx:
    def __init__(self, counters):
        self._counters = counters

    def counters(self):
        return self._counters


NOW = datetime(2026, 9, 14, 15, 0, tzinfo=timezone.utc)


class TestThePoisonNotice:
    def test_names_the_minutes_since_the_float_began(self):
        ctx = _Ctx({"float_since": (NOW - timedelta(minutes=34)).isoformat()})
        assert "after 34 minutes of trying" in _poison_notice(ctx, NOW)

    def test_a_float_younger_than_a_minute_says_one(self):
        ctx = _Ctx({"float_since": (NOW - timedelta(seconds=20)).isoformat()})
        assert "after 1 minutes of trying" in _poison_notice(ctx, NOW)

    def test_no_start_on_the_row_says_several_tries(self):
        assert "after several tries" in _poison_notice(_Ctx({}), NOW)

    def test_a_start_it_cannot_parse_says_several_tries(self):
        assert "after several tries" in _poison_notice(
            _Ctx({"float_since": "yesterday"}), NOW
        )

    def test_a_naive_clock_against_an_aware_start_says_several_tries(self):
        """`aware - naive` is a TypeError; the notice must not crash the
        poison transaction over the wording of its own sentence."""
        ctx = _Ctx({"float_since": (NOW - timedelta(minutes=5)).isoformat()})
        naive_now = NOW.replace(tzinfo=None)
        assert "after several tries" in _poison_notice(ctx, naive_now)


class _Told:
    """The operators' notice, recording the key of each it is handed."""

    def __init__(self):
        self.keys = []

    async def __call__(self, notice):
        self.keys.append(notice.key)


class TestWhatTheOperatorsHearAfterTheRun:
    async def test_a_story_given_up_is_told(self):
        ctx = SimpleNamespace(intent_id="intent-1", gave_up_on={"type": "TransitError"})
        told = _Told()
        await _tell_ops(ctx, told)
        assert told.keys == ["storage"]

    async def test_a_run_that_gave_nothing_up_tells_nothing(self):
        told = _Told()
        await _tell_ops(SimpleNamespace(intent_id="intent-1", gave_up_on=None), told)
        assert told.keys == []


def test_a_drift_is_logged_with_what_our_checks_read_of_the_file(caplog):
    ctx = SimpleNamespace(
        intent_id="intent-1", probe={"length": 137673}, intent={"media_kind": "image"}
    )
    with caplog.at_level(logging.WARNING):
        drift = _note_drift(ctx, {"code": 36003})
    assert drift["ours"]["length"] == 137673
    (line,) = caplog.messages
    assert "a file our checks passed" in line and str(drift["ours"]) in line

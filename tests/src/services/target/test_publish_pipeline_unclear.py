"""A publish call Instagram answers without a yes or a no, at the unit.

The answer is recorded as unclear, and the next run reads the story's container
before it sends anything: a published one confirms the story, a ready one frees
the next call, and one that cannot be read leaves the question to the story's
people. The same path on the real ledger is
`tests/scripts/test_l5_pipeline_gate.py`'s."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date

import pytest

from src.services.target import publish_pipeline
from src.services.target.meta_adapter import (
    MetaRetryableError,
    StubMetaAdapter,
)
from src.services.target.publish_pipeline import (
    CANCELLED,
    PARKED_MANUAL,
    PARKED_REMOVED,
    PARKED_STALE,
    POISONED,
    POSTED,
    RETRY_SCHEDULED,
    _Ctx,
)

JOB = {"id": "job-1", "lease_token": "tok", "workspace_id": "ws", "max_attempts": 5}


class _Meta(StubMetaAdapter):
    """The stub, whose scripted status can also be a read that fails."""

    async def container_status(self, container_id, **kw):
        status = await super().container_status(container_id, **kw)
        if isinstance(status, Exception):
            raise status
        return status


class _Rows:
    def __init__(self, rowcount=1):
        self.rowcount = rowcount

    def fetchone(self):
        return ("i1",)


class _Story:
    """A story whose container is ready, and what its runs leave in the ledger:
    each publish call with its record, the step, the counters, and the reason
    and the notice of a story that is given up."""

    def __init__(self):
        self.meta = _Meta()
        self.calls: list[dict] = []
        self.step = "container_ready"
        self.counters = {"v": 1}
        self.reason = self.notice = None
        self.refunds = 0

    @property
    def records(self):
        return [call["state"] for call in self.calls]

    async def run(self, attempts=1, ttl=None, **intent):
        """One run of the publish job, the story back in its slot."""
        self.ctx = _Ctx(
            {**JOB, "attempts": attempts},
            {
                "id": "i1",
                "state": "publishing",
                "publish_step": self.step,
                "ig_container_id": "c1",
                "provider_account_ref": "acct",
                "ig_account_id": "a1",
                "media_item_id": "m1",
                "media_kind": "image",
                "repost_ttl_days": None,
                "cancel_requested": False,
                "has_link": False,
                "attempts_by_step": self.counters,
                **intent,
            },
            [dict(call) for call in self.calls],
        )
        outcome = await publish_pipeline.run_publish_pipeline(
            {**JOB, "payload": {}},
            engine=None,
            meta=self.meta,
            transit=None,
            media_fetch=None,
            approved_ttl_seconds=ttl,
            sleep=_no_wait,
        )
        self.counters = self.ctx.counters()
        return outcome

    @asynccontextmanager
    async def begin(self):
        yield self

    async def scalar(self, statement, params=None):
        return False

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "UPDATE provider_operations" in sql:
            call = next(c for c in self.calls if c["id"] == params["op"])
            if call["state"] != params["from_state"]:
                return _Rows(0)
            call["state"] = params["to_state"]
            call["response_ref"] = json.loads(params["ref"])
        elif "last_error = CAST(:e" in sql:
            self.reason = json.loads(params["e"])["error"]
        elif "SET publish_step = :step" in sql:
            self.step = params["step"]
        return _Rows()


async def _no_wait(_seconds):
    return None


@pytest.fixture
def story(monkeypatch):
    story = _Story()

    async def nothing(*a, **kw):
        return None

    async def load(uow, job):
        return story.ctx

    async def permit(engine, ctx, *, op_kind, generation):
        assert op_kind == "publish", "no new container is asked for"
        story.step = "publish_called"
        story.calls.append(
            {
                "id": f"op-{generation}",
                "op_kind": op_kind,
                "state": "permitted",
                "generation": generation,
                "response_ref": None,
            }
        )
        return story.calls[-1]

    async def tell_review(session, *, notice, **kw):
        story.notice = notice

    async def refund_cap(session, **kw):
        story.refunds += 1

    for owner, name, stand_in in (
        (publish_pipeline, "unit_of_work", lambda *a, **kw: story),
        (publish_pipeline, "_load", load),
        (publish_pipeline, "_permit", permit),
        (publish_pipeline, "assert_lease", nothing),
        (publish_pipeline, "reschedule_job", nothing),
        (publish_pipeline, "finalize_job", nothing),
        (publish_pipeline, "tell_review", tell_review),
        (publish_pipeline.publish_cap, "refund_cap", refund_cap),
        (publish_pipeline.intent_ledger, "posted_effects", nothing),
        (publish_pipeline.outbox, "restate_everywhere", nothing),
    ):
        monkeypatch.setattr(owner, name, stand_in)
    return story


async def test_a_published_container_confirms_the_story(story):
    story.meta = _Meta(publish_outcomes=["unclear"], status_script=["PUBLISHED"])
    assert await story.run(1) == RETRY_SCHEDULED
    assert await story.run(2) == POSTED
    assert len(story.meta.publish_calls) == 1, "the story goes out once"
    assert story.records == ["succeeded"]


async def test_a_ready_container_frees_the_next_call(story):
    story.meta = _Meta(publish_outcomes=["unclear"], status_script=["FINISHED"])
    assert await story.run(1) == RETRY_SCHEDULED
    assert story.records == ["ambiguous"], "until its container has told"
    assert await story.run(2) == POSTED
    assert story.records == ["failed", "succeeded"]
    first = story.calls[0]["response_ref"]
    assert (first["error"], first["status_code"]) == (-1, "FINISHED")


@pytest.mark.parametrize(
    "unreadable",
    [
        MetaRetryableError(code=100, message="Unsupported get request"),
        "IN_PROGRESS",
    ],
    ids=["unknown-container", "no-verdict"],
)
async def test_a_container_that_does_not_tell_ends_in_a_question(story, unreadable):
    """It is read again on the waits every retry has. Once the tries are spent
    the story's people are asked, with the call still open: their answer ends
    it."""
    reads = 4 * (publish_pipeline.POLL_BUDGET if unreadable == "IN_PROGRESS" else 1)
    story.meta = _Meta(publish_outcomes=["unclear"], status_script=[unreadable] * reads)
    outcomes = [await story.run(n) for n in range(1, 6)]
    assert outcomes == [RETRY_SCHEDULED] * 4 + [POISONED]
    assert len(story.meta.publish_calls) == 1
    assert story.records == ["ambiguous"]
    assert story.reason["refusal"]["kind"] == "publish_unclear"
    assert story.notice == publish_pipeline.UNCLEAR_NOTICE


async def test_a_dead_container_ends_the_call_and_makes_way_for_a_new_one(story):
    story.meta = _Meta(publish_outcomes=["unclear"], status_script=["EXPIRED"])
    assert await story.run(1) == RETRY_SCHEDULED
    assert await story.run(2) == RETRY_SCHEDULED
    assert story.records == ["failed"]
    assert story.calls[0]["response_ref"]["status_code"] == "EXPIRED"
    assert story.step == "transit_uploaded"


@pytest.mark.parametrize(
    "answers,records,step",
    [
        (["container_gone"], ["failed"], "transit_uploaded"),
        (["unclear", "container_gone"], ["failed", "ambiguous"], "publish_called"),
    ],
    ids=["the-first-call", "after-an-unclear-one"],
)
async def test_a_container_instagram_cannot_find(story, answers, records, step):
    """To a first call "the requested resource does not exist" is a no. After
    an unclear one the container may be gone because that call posted the
    story, so no new one is made."""
    story.meta = _Meta(publish_outcomes=answers, status_script=["FINISHED"])
    for n in range(len(answers)):
        assert await story.run(n + 1) == RETRY_SCHEDULED
    assert story.records == records
    assert story.step == step


async def test_a_cancel_meanwhile_keeps_the_day_s_debit(story):
    """The story may be out, so its slot is not given to another one."""
    story.meta = _Meta(publish_outcomes=["unclear"])
    assert await story.run(1) == RETRY_SCHEDULED
    outcome = await story.run(
        2, state="approved", cancel_requested=True, cap_consumed_on=date(2026, 3, 1)
    )
    assert outcome == CANCELLED
    assert story.refunds == 0
    assert story.records == ["failed"]
    assert story.calls[0]["response_ref"]["verdict"] == "cancelled"


@pytest.mark.parametrize(
    "meanwhile",
    [
        {"api_publishing_enabled": False},
        {"api_publishing_enabled": True, "has_link": True},
    ],
    ids=["switched-off", "a-link-to-add"],
)
async def test_what_leaves_it_to_a_person_meanwhile_asks_as_well(story, meanwhile):
    """A story that only the switch stopped is offered no "It posted", and one
    that got a link is told as not posted. This one may be out, so it parks
    with the question, not with their words."""
    story.meta = _Meta(publish_outcomes=["unclear"])
    assert await story.run(1) == RETRY_SCHEDULED
    outcome = await story.run(2, state="approved", **meanwhile)
    assert outcome == PARKED_MANUAL
    assert story.records == ["ambiguous"]
    assert story.reason["refusal"]["kind"] == "publish_unclear"
    assert story.notice == publish_pipeline.UNCLEAR_NOTICE


async def test_an_item_removed_meanwhile_asks_as_well(story, monkeypatch):
    """Of an item that left the library its chats hear that it wasn't posted. Of
    this one nobody knows."""
    story.meta = _Meta(publish_outcomes=["unclear"])
    assert await story.run(1) == RETRY_SCHEDULED

    async def removed(statement, params=None):
        return "media" in (params or {})

    monkeypatch.setattr(story, "scalar", removed)
    outcome = await story.run(2, state="approved", api_publishing_enabled=True)
    assert outcome == PARKED_REMOVED
    assert story.records == ["ambiguous"]
    assert story.reason["refusal"]["kind"] == "publish_unclear"
    assert story.notice == publish_pipeline.UNCLEAR_NOTICE


async def test_an_approval_a_long_pause_outlived_asks_as_well(story, monkeypatch):
    """Of an old approval its chats hear that it hasn't gone out yet. Of this
    one nobody knows, so they are asked."""
    story.meta = _Meta(publish_outcomes=["unclear"])
    assert await story.run(1) == RETRY_SCHEDULED

    async def still_posting(session, sql, **params):
        return {"api_publishing_enabled": True, "has_link": False}

    async def past_the_ttl(statement, params=None):
        return "ttl" in (params or {})

    monkeypatch.setattr(publish_pipeline.readers, "row", still_posting)
    monkeypatch.setattr(story, "scalar", past_the_ttl)
    outcome = await story.run(
        2, ttl=72 * 3600, state="approved", api_publishing_enabled=True
    )
    assert outcome == PARKED_STALE
    assert story.records == ["ambiguous"]
    assert story.reason["refusal"]["kind"] == "publish_unclear"
    assert story.notice == publish_pipeline.UNCLEAR_NOTICE

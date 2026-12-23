"""What an operator hears of (`given_up`): which ends are told and which are the
workspace's own to mend, the words of each message, and the one door both
callers tell through.

A Story's reason is built as the publish pipeline records it (`_error_of`,
`_review_error`), so a class renamed there fails here."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from src.services.target import given_up
from src.services.target.egress import EgressRefused
from src.services.target.email_sender import EmailRefused
from src.services.target.given_up import SoFar
from src.services.target.media_adapters import (
    MediaCredentialDead,
    MediaLostResponse,
    MediaRetryableError,
    MediaSourceGone,
    MediaTerminalError,
)
from src.services.target.media_validation import UnsupportedMedia
from src.services.target.meta_adapter import (
    MetaCapDeferral,
    MetaRetryableError,
    MetaTerminalError,
)
from src.services.target.publish_pipeline import (
    TransitNotReady,
    _error_of,
    _review_error,
)
from src.services.target.transit import TransitError

NOW = datetime(2026, 9, 14, 15, 0, tzinfo=timezone.utc)
FIRST = SoFar(1, None)


def _raised(exc) -> dict:
    """The reason a Story ends on *exc*, as its record holds it."""
    return _error_of(exc)["error"]


def _reviewed(error_type, kind) -> dict:
    """The reason of a route no provider error explains, as recorded."""
    return _review_error(error_type, "a message", kind, tries=5)["error"]


def _dead_container(status_code, status=None) -> dict:
    return {
        "type": "ContainerDead",
        "code": None,
        "status_code": status_code,
        "status": status,
    }


def _past_post(reason) -> dict:
    return {"type": "PastPostsEffectRefused", "reason": reason, "message": reason}


def _refusal(code, subcode=None, message="the answer") -> dict:
    return _raised(MetaRetryableError(code=code, subcode=subcode, message=message))


class TestWhichStoriesAreTold:
    @pytest.mark.parametrize(
        "error",
        [
            _raised(TransitError("transit upload failed: Error: over the plan")),
            _raised(TransitNotReady("story frame not serving within budget")),
            _past_post("past_posts_upload_uncertain"),
        ],
        ids=["upload-refused", "not-served", "past-post-upload"],
    )
    def test_a_story_the_media_storage_did_not_carry(self, error):
        assert given_up.of_story(error).key == "storage"

    @pytest.mark.parametrize(
        "code,subcode,key",
        [
            (36003, 2207009, "instagram:36003/2207009"),
            (25, 2207050, "instagram:25/2207050"),
            (368, None, "instagram:368"),
            (341, None, "instagram:341"),
            (4, None, "instagram:4"),
            (3, None, "instagram:3"),
        ],
    )
    def test_a_refusal_of_instagrams_by_its_code(self, code, subcode, key):
        assert given_up.of_story(_refusal(code, subcode)).key == key

    def test_a_refused_fetch_and_a_dead_container_are_refusals_too(self):
        fetch = _raised(MetaTerminalError(code=9004, subcode=2207052, message="m"))
        assert given_up.of_story(fetch).key == "instagram:9004/2207052"
        dead = _dead_container("ERROR", "Error: could not be processed")
        assert given_up.of_story(dead).key == "instagram:ERROR"

    @pytest.mark.parametrize(
        "error,key",
        [
            (_reviewed("MetaLostResponse", "answer_lost"), "no_answer:Instagram"),
            (
                _reviewed("ContainerNotReady", "container_pending"),
                "no_answer:Instagram",
            ),
            (_dead_container("EXPIRED"), "no_answer:Instagram"),
            (_raised(MediaLostResponse("drive died")), "no_answer:Google Drive"),
            (_raised(MediaRetryableError("drive 503")), "no_answer:Google Drive"),
        ],
        ids=["lost", "never-ready", "expired", "drive-lost", "drive-down"],
    )
    def test_no_answer_by_who_gave_none(self, error, key):
        assert given_up.of_story(error).key == key

    @pytest.mark.parametrize(
        "error",
        [
            _refusal(190),
            _refusal(102),
            _refusal(10),
            _refusal(200),
            _refusal(299),
            _raised(MetaCapDeferral(code=9, message="the day's limit")),
            _raised(MediaCredentialDead("reconnect")),
            _raised(MediaSourceGone("no longer shared")),
            _raised(MediaTerminalError("too large")),
            _raised(UnsupportedMedia("duration")),
            _past_post("past_posts_content_changed"),
            _past_post("past_posts_content_unavailable"),
            _past_post("past_posts_revalidation_required"),
        ],
        ids=[
            "dead-token",
            "session-ended",
            "permission",
            "permission-first",
            "permission-last",
            "day-limit",
            "drive-access-gone",
            "folder-not-shared",
            "file-too-large",
            "file-outside-the-limits",
            "post-changed",
            "post-gone",
            "source-changed",
        ],
    )
    def test_what_the_workspace_mends_itself_is_not_told(self, error):
        assert given_up.of_story(error) is None

    @pytest.mark.parametrize(
        "exc",
        [
            MetaRetryableError(code=0, message="no call made"),
            EgressRefused("host not allowed"),
            httpx.ConnectError("down"),
        ],
        ids=["no-call-made", "floor-refused", "transport"],
    )
    def test_any_other_reason_is_told_by_its_name(self, exc):
        assert given_up.of_story(_raised(exc)).key == f"error:{type(exc).__name__}"

    @pytest.mark.parametrize(
        "reason",
        ["past_posts_pipeline_not_configured", "past_posts_operation_unresolved"],
    )
    def test_a_past_post_no_workspace_can_mend_is_told_by_its_reason(self, reason):
        assert given_up.of_story(_past_post(reason)).key == f"error:{reason}"


def _job(kind, **payload) -> dict:
    return {"id": "j-1", "kind": kind, "attempts": 5, "payload": {"v": 1, **payload}}


class TestWhichJobsAreTold:
    @pytest.mark.parametrize(
        "exc",
        [
            EmailRefused("provider_rejected", "http_403"),
            httpx.ConnectTimeout("no answer"),
            RuntimeError("the link was not stored"),
        ],
        ids=["refused", "no-answer", "fault"],
    )
    def test_a_sign_up_mail_whatever_ended_it(self, exc):
        told = given_up.of_job(_job("send_email", template="admission"), exc)
        assert told.key == "signup_mail"

    def test_a_reminder_the_mail_service_refused_is_not(self):
        job = _job("send_email", template="activation_nudge")
        assert given_up.of_job(job, EmailRefused("provider_rejected")) is None

    @pytest.mark.parametrize(
        "kind", ["send_email", "sync_media_source", "plan_slot", "retention_sweep"]
    )
    def test_an_error_nobody_expected_by_its_name(self, kind):
        assert given_up.of_job(_job(kind), KeyError("x")).key == "error:KeyError"

    @pytest.mark.parametrize(
        "exc",
        [
            MediaRetryableError("drive 503"),
            MediaLostResponse("drive died"),
            MediaCredentialDead("reconnect"),
            httpx.ReadTimeout("slow"),
        ],
        ids=["drive-down", "drive-lost", "access-gone", "transport"],
    )
    def test_a_failure_a_scan_has_a_case_for_is_not(self, exc):
        assert given_up.of_job(_job("sync_media_source"), exc) is None

    @pytest.mark.parametrize("kind", ["publish_pipeline", "prepare_past_post"])
    @pytest.mark.parametrize(
        "exc,key",
        [
            (MediaCredentialDead("reconnect"), None),
            (MediaSourceGone("no longer there"), None),
            (MediaRetryableError("instagram 503"), "no_answer:Instagram"),
            (MediaLostResponse("instagram died"), "no_answer:Instagram"),
            (TransitError("over the plan"), "storage"),
            (EgressRefused("host not allowed"), "error:EgressRefused"),
            (KeyError("x"), "error:KeyError"),
        ],
        ids=[
            "access-gone",
            "post-gone",
            "instagram-down",
            "instagram-lost",
            "upload-refused",
            "floor-refused",
            "fault",
        ],
    )
    def test_what_escapes_a_storys_job_is_read_as_its_end(self, kind, exc, key):
        """A past post's file read and its upload leave these jobs as errors."""
        told = given_up.of_job(_job(kind), exc)
        assert (told and told.key) == key
        if key and key.startswith("error:"):
            assert f"in {kind}." in told.text(FIRST)

    @pytest.mark.parametrize("payload", [None, "text", ["list"]])
    def test_a_payload_that_is_no_object_is_read_without_a_fault(self, payload):
        job = {"id": "j-1", "kind": "send_email", "payload": payload}
        assert given_up.of_job(job, KeyError("x")).key == "error:KeyError"


#: One of every message there is.
EVERY = {
    "storage": given_up.of_story(_raised(TransitError("full"))),
    "refused": given_up.of_story(_refusal(25, 2207050, "The account is restricted.")),
    "dead container": given_up.of_story(_dead_container("ERROR", "Error: 2207026")),
    "no answer": given_up.of_story(_reviewed("MetaLostResponse", "answer_lost")),
    "drive": given_up.of_story(_raised(MediaLostResponse("drive died"))),
    "error": given_up.of_story(_raised(EgressRefused("host not allowed"))),
    "mail": given_up.of_job(_job("send_email", template="admission"), KeyError("x")),
    "job": given_up.of_job(_job("plan_slot"), KeyError("x")),
}


class TestTheMessage:
    def test_the_first_says_so(self):
        text = EVERY["mail"].text(FIRST)
        opening = "Storydump gave up on a sign-up mail, the first like this in days."
        assert text.startswith(opening)

    @pytest.mark.parametrize(
        "name,times,what",
        [
            ("mail", 1, "1 more sign-up mail"),
            ("mail", 10, "10 more sign-up mails"),
            ("storage", 10, "10 more Stories"),
            ("job", 1200, "1,200 more jobs"),
        ],
    )
    def test_a_later_one_says_how_many_and_since_when(self, name, times, what):
        last = datetime(2026, 9, 12, 14, 2, 41, tzinfo=timezone.utc)
        opening = f"Storydump gave up on {what} like this since 12 Sep, 14:02 UTC."
        assert EVERY[name].text(SoFar(times, last)).startswith(opening)

    def test_the_time_is_said_in_utc(self):
        there = timezone(timedelta(hours=-4))
        last = datetime(2026, 9, 12, 22, 5, tzinfo=there)
        assert "since 13 Sep, 02:05 UTC." in EVERY["mail"].text(SoFar(2, last))

    @pytest.mark.parametrize("name", sorted(EVERY))
    def test_each_says_what_to_do_and_stays_short_and_plain(self, name):
        text = EVERY[name].text(SoFar(10, NOW))
        what, why, todo = text.split("\n\n")
        assert todo.startswith("What you can do: ")
        assert len(text) <= 480, f"{len(text)} characters are too many for a phone"
        assert "\u2014" not in text, "no em dash"
        assert "storydump story" not in text, "it reads only one's own workspaces"

    def test_instagrams_words_are_quoted_with_their_number(self):
        assert "“The account is restricted” (25/2207050)" in EVERY["refused"].text(
            FIRST
        )
        assert "“Error: 2207026” (ERROR)" in EVERY["dead container"].text(FIRST)
        assert "answer: 25." in given_up.of_story(_refusal(25, message="")).text(FIRST)

    def test_nobody_is_named_in_instagrams_words(self):
        """The record keeps Instagram's words; the message masks an object's
        id, a handle and an address in them."""
        said = "Object 12345678901234567 of @some.body, some@body.example"
        text = given_up.of_story(_refusal(100, 33, said)).text(FIRST)
        assert "Object <id> of <name>, <name>" in text
        assert "12345678901234567" not in text and "body" not in text

    def test_long_words_are_cut(self):
        text = given_up.of_story(_refusal(100, message="x" * 500)).text(FIRST)
        assert "x" * 200 + "…" in text and "x" * 201 not in text


class _Told:
    """The operators' notice, recording what it is handed."""

    def __init__(self, fails=None):
        self.keys = []
        self._fails = fails

    async def __call__(self, notice):
        self.keys.append(notice.key)
        if self._fails is not None:
            raise self._fails


class TestTheOneDoorToTell:
    STORAGE = _raised(TransitError("full"))

    async def test_it_logs_one_line_and_hands_the_notice_over(self, caplog):
        told = _Told()
        with caplog.at_level(logging.WARNING):
            await given_up.tell(told, "story 1", given_up.of_story, self.STORAGE)
        assert told.keys == ["storage"]
        (line,) = caplog.messages
        assert line == "story 1: given up (storage); telling the operators"

    async def test_a_worker_without_the_notice_logs_it_instead(self, caplog):
        with caplog.at_level(logging.WARNING):
            await given_up.tell(None, "story 1", given_up.of_story, self.STORAGE)
        (line,) = caplog.messages
        assert line == "story 1: given up (storage); no ops notice on this worker"

    async def test_what_is_not_told_is_not_logged(self, caplog):
        told = _Told()
        with caplog.at_level(logging.DEBUG):
            await given_up.tell(told, "story 1", given_up.of_story, _refusal(190))
        assert told.keys == [] and caplog.messages == []

    @pytest.mark.parametrize("broken", ["the reading", "the notice"])
    async def test_a_fault_is_logged_and_never_raised(self, broken, caplog):
        def unreadable(error):
            raise RuntimeError("unreadable")

        told = _Told(fails=RuntimeError("down") if broken == "the notice" else None)
        read = unreadable if broken == "the reading" else given_up.of_story
        with caplog.at_level(logging.ERROR):
            await given_up.tell(told, "story 1", read, self.STORAGE)
        assert "story 1: given up, NO OPERATOR WAS TOLD" in caplog.messages

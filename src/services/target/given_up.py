"""What Storydump gives up that an operator hears of, and in which words.

The publish pipeline asks this module about a Story it has ended
(:func:`of_story`), the work loop about a job whose budget is spent
(:func:`of_job`). The answer is one notice per cause, which :func:`tell` hands
to the operators' notice (`WorkerDeps.ops_notice`): it goes out at most once
per cause and window, with how often the cause has come since the last one.

Not told: what the workspace's own people mend. That is their lost access to
Instagram or Google Drive, a folder no longer shared, a file no Story can use,
a post that is gone.

A message names no person, address, account, workspace or file, and no command
that reads a workspace: an operator may belong to none of them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, NamedTuple, Optional

import httpx

from src.exceptions.base import StorydumpError
from src.services.target import (
    past_posts_preparation_job,
    refusal_evidence,
    signup_admissions,
)
from src.services.target.media_adapters import (
    MediaError,
    MediaLostResponse,
    MediaRetryableError,
)
from src.services.target.meta_adapter import CAP_ERROR_CODE, OAUTH_ERROR_CODE

logger = logging.getLogger(__name__)


class SoFar(NamedTuple):
    """How often a cause has come since its last notice, this time included,
    and when that notice went out: None when the counters remember none."""

    times: int
    since: Optional[datetime]


#: What can be given up, one and many.
_THINGS = {"Story": "Stories", "sign-up mail": "sign-up mails", "job": "jobs"}


@dataclass(frozen=True)
class GivenUp:
    """One cause (*key*, the notice's latch): what was given up, why, and the
    one thing an operator can do about it."""

    key: str
    thing: str
    why: str
    todo: str

    def text(self, so_far: SoFar) -> str:
        """The message, for a chat on a phone."""
        times, since = so_far
        if since is None:
            what = f"a {self.thing}, the first like this in days."
        else:
            things = self.thing if times == 1 else _THINGS[self.thing]
            at = since.astimezone(timezone.utc)
            what = (
                f"{times:,} more {things} like this since {at.day} {at:%b, %H:%M} UTC."
            )
        return (
            f"Storydump gave up on {what}\n\n{self.why}\n\nWhat you can do: {self.todo}"
        )


# -- the reasons a Story ends on, as `last_error` records them ----------------

#: The media storage: an upload it refused, a frame it never served.
_STORAGE = frozenset({"TransitError", "TransitNotReady"})
#: The same for a past post, whose refusals carry a reason.
_STORAGE_REASON = "past_posts_upload_uncertain"
#: A past post's other refusals that no workspace can mend: this worker cannot
#: read past posts, or a call of an earlier run was never settled.
_OUR_REASONS = frozenset(
    {"past_posts_pipeline_not_configured", "past_posts_operation_unresolved"}
)
#: Who sent nothing usable in time. A failed file read that the pipeline records
#: is one from Google Drive; a past post's leaves the job as an error (`of_job`).
_NO_ANSWER = {
    "MetaLostResponse": "Instagram",
    "ContainerNotReady": "Instagram",
    "MediaRetryableError": "Google Drive",
    "MediaLostResponse": "Google Drive",
}
_REFUSED = frozenset({"MetaRetryableError", "MetaTerminalError", "MetaCapDeferral"})
#: Instagram's answers the account's own people mend, by connecting again: a
#: dead token (190), a session that ended (102), a permission that is gone (10,
#: 200-299). And the day's posting limit (9), which passes by itself.
THE_ACCOUNTS_OWN = frozenset(
    {OAUTH_ERROR_CODE, 102, 10, *range(200, 300), CAP_ERROR_CODE}
)
#: Access, folders and files, which the workspace mends.
_THE_WORKSPACES_OWN = frozenset(
    {
        "MediaCredentialDead",
        "MediaSourceGone",
        "MediaTerminalError",
        "UnsupportedMedia",
        "PastPostsEffectRefused",
    }
)


def of_story(error: Mapping, job: str = "publish_pipeline") -> Optional[GivenUp]:
    """The notice for a Story that ended on *error*, the reason its record
    holds (`last_error -> 'error'`), or None when its workspace mends it. A
    reason with no rule here is told by its name and the *job* it ended."""
    name, reason = str(error.get("type")), error.get("reason")
    if name in _STORAGE or reason == _STORAGE_REASON:
        return GivenUp(
            "storage",
            "Story",
            "The media storage, Cloudinary, did not take a Story's file or did not"
            " serve it.",
            "look at the Cloudinary account. If its plan is used up or its key no"
            " longer works, every Story stops until that is put right.",
        )
    if reason in _OUR_REASONS:
        return _unexpected(reason, job)
    if name in _THE_WORKSPACES_OWN:
        return None
    if name == "ContainerDead":
        # An EXPIRED container only waited too long.
        if error.get("status_code") == "EXPIRED":
            return _no_answer("Instagram")
        return _refused(str(error.get("status_code")), error.get("status"))
    if name in _NO_ANSWER:
        return _no_answer(_NO_ANSWER[name])
    code = error.get("code")
    if name in _REFUSED and code:
        if code in THE_ACCOUNTS_OWN:
            return None
        subcode = error.get("subcode")
        number = f"{code}" if subcode is None else f"{code}/{subcode}"
        # The record writes the number ahead of Instagram's words.
        words = str(error.get("message") or "")
        return _refused(number, words.removeprefix(f"meta error {number}").lstrip(": "))
    return _unexpected(name, job)


#: The jobs that carry a Story and end it themselves for each reason they have
#: a rule for (`publish_pipeline`, `past_posts_preparation_job`).
_STORY_JOBS = frozenset({"publish_pipeline", past_posts_preparation_job.KIND})
#: The failures the code has a case for in any other job.
_WITH_A_CASE = (StorydumpError, MediaError, MediaLostResponse, httpx.HTTPError)


def of_job(job: Mapping, exc: BaseException) -> Optional[GivenUp]:
    """The notice for a *job* whose budget *exc* spent, or None: a sign-up
    mail, whatever ended it, a Story by the rules above, and an error nobody
    expected. Any other failure is the workspace's to read
    (`work_loop.FAILURE_NOTICES`)."""
    kind, payload = str(job.get("kind")), job.get("payload")
    if (
        kind == "send_email"
        and isinstance(payload, Mapping)
        and payload.get("template") == signup_admissions.TEMPLATE
    ):
        return GivenUp(
            "signup_mail",
            "sign-up mail",
            "Someone you let in may not know it yet.",
            "look at Resend, the mail service, which may show why. Then press “Send"
            " again” on the waitlist page for everyone marked “Admitted”.",
        )
    if kind in _STORY_JOBS:
        # A file read that escapes one is a past post's, and Instagram's.
        if isinstance(exc, (MediaRetryableError, MediaLostResponse)):
            return _no_answer("Instagram")
        return of_story({"type": type(exc).__name__}, kind)
    if isinstance(exc, _WITH_A_CASE):
        return None
    return _unexpected(type(exc).__name__, kind)


#: What an operator can do about a Story another service did not take.
_WAIT_AND_SEE = (
    "nothing right now. The workspace's own people can see it too. If the number"
    " grows, pass this message on to whoever looks after the code."
)


def _refused(number: str, words) -> GivenUp:
    said = f"“{_masked(words)}” ({number})" if words else number
    return GivenUp(
        f"instagram:{number}", "Story", f"Instagram's answer: {said}.", _WAIT_AND_SEE
    )


def _no_answer(service: str) -> GivenUp:
    return GivenUp(
        f"no_answer:{service}",
        "Story",
        f"Nothing usable came back from {service} in time.",
        _WAIT_AND_SEE,
    )


def _unexpected(name: str, kind: str) -> GivenUp:
    return GivenUp(
        f"error:{name}",
        "job",
        f"The error: {name}, in {kind}.",
        "pass this message on to whoever looks after the code. The worker's log on"
        f" Railway has the details: search it for {name}.",
    )


#: The most of Instagram's words a message repeats.
_WORDS = 200
#: A handle or an address, whoever's it is.
_NAMED = re.compile(r"[\w.+-]*@[\w.-]*\w")


def _masked(words) -> str:
    """Instagram's own words without whom they name: an object's id, a handle
    or an address."""
    said = _NAMED.sub("<name>", refusal_evidence.chat_words(words)).rstrip(" .")
    return said if len(said) <= _WORDS else f"{said[:_WORDS]}…"


async def tell(ops_notice, who: str, read: Callable, *what) -> None:
    """Tell the operators what *who* gave up: *read* (:func:`of_story` or
    :func:`of_job`) makes the notice of *what*. One log line for each that is
    told, whether or not this worker has the notice. Never raises: what was
    given up has already ended, and nothing here may change that."""
    try:
        notice = read(*what)
        if notice is None:
            return
        logger.warning(
            "%s: given up (%s); %s",
            who,
            notice.key,
            "telling the operators" if ops_notice else "no ops notice on this worker",
        )
        if ops_notice is not None:
            await ops_notice(notice)
    except Exception:  # noqa: BLE001 (the job or Story has already ended)
        logger.exception("%s: given up, NO OPERATOR WAS TOLD", who)

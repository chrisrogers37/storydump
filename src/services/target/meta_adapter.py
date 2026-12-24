"""The Meta adapter seam: typed errors + the stub/sandbox
implementation (#915).

**This module owns the SEAM and the taxonomy, not the wire.** The executor
consumes a duck-typed adapter (``create_container`` / ``container_status`` /
``publish`` / ``usage``); :class:`StubMetaAdapter` is one implementation of
it, and it is what the gate and the unit tests inject, so every pipeline
proof runs with no network in it.

The real one is :class:`~src.services.target.instagram_graph.InstagramGraphAdapter`
(`instagram_graph.py`, #1220) — egress-floor-backed httpx against
``graph.instagram.com``, mapping every answer onto the taxonomy below. **It is
what the worker's composition root wires** (`worker.py::_meta_from_env`),
which is exactly what the seam was built for: the pipeline routes on these
error types and never learns which adapter produced them.

It also holds the one reading of Meta's error object (:func:`error_object`),
which every adapter reads an answer through: the real adapter routes on its
code and keeps the rest for the ledger, the past-posts read
(`instagram_past_posts_adapter`) keeps it as a refusal's evidence, and a
refused Instagram Login call's log line names four of its fields
(:func:`error_fields`), for the connect leg (`ig_login_oauth`) and the refresh
(`credential_lifecycle`), whose routing reads the code the same way
(:func:`error_code`).

## The taxonomy IS the routing table

The pipeline never parses provider error dicts. The adapter raises typed
errors and the executor routes on type — each class selects one behavior:

- :class:`MetaCapDeferral` — **error 9**, Meta's publish cap: a cap,
  not a fault. Defer to the account's next slot, no quarantine, debit stands.
- :class:`MetaRetryableError` — Meta ANSWERED and the effect definitively did
  not happen; retry may help. This is the DEFAULT for every code outside the
  two closed sets (the known rate limits 4/17 and transient 2 land here by
  that default — a separate retryable set would be dead code, since nothing
  falls past it). Retries ride the job ladder's backoff; attempts
  exhausted → poison. "Definitively" has one exception: a publish call
  answered with a code that leaves its effect open (:func:`says_no`). The
  executor reads the container before it calls again.
- :class:`MetaTerminalError` — Meta's definitive answer to THIS call (9004:
  "the media could not be fetched"). Definitive for the call, not for the
  file: the pipeline rides its own short ladder on it.
- :class:`MetaLostResponse` — the transport died (timeout, connection loss,
  5xx), or the answer is a redirect the egress floor does not follow: the call
  may or may not have landed and NO USABLE ANSWER came back, which is
  why it is deliberately NOT a MetaError subclass. The executor catches
  exactly this type: on a publish it parks ``publishing_ambiguous`` with zero
  retries; on a container create it resolves the permit
  failed/lost_response and retries on the ladder (recoverable).
  **A real adapter that forgets to wrap a transport error does not corrupt
  anything**: the unwrapped exception propagates, the run crashes, the lease
  expires, and the resume protocol reaches the SAME parked/repermitted state
  from the unresolved permit — eager typing is an optimization, the resume is
  the guarantee.

**An unknown-but-definitive code defaults to RETRYABLE, not terminal**: the
poison ladder bounds a persistent unknown at a human (`review_required`),
while a terminal default would refund + permanently fail intents on any new
error code Meta mints. Codes move between sets by editing the closed sets
below — on evidence from Meta's primary docs, not from a single incident.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any, Optional

from src.exceptions.base import StorydumpError
from src.services.target import refusal_evidence

#: Meta's publish-cap error code (verified against primary docs).
CAP_ERROR_CODE = 9

#: Definitive for the call: 9004 = Meta could not fetch the media this time.
TERMINAL_CODES = frozenset({9004})
#: Codes whose text does not say whether the call took effect: a server error
#: (-1), the Graph API's general "temporary issue" (1, 2) and an application's
#: limit (4).
UNCLEAR_CODES = frozenset({-1, 1, 2, 4})
#: Meta's OAuth error code. The real adapter reports a dead or absent token as
#: a retryable error with this code, and the pipeline hands it straight to a
#: human (`review_required`): a retry cannot mint a credential.
OAUTH_ERROR_CODE = 190


class MetaLostResponse(StorydumpError):
    """No usable answer came back: the effect is UNKNOWN.
    Deliberately not a MetaError — those are definitive ANSWERS."""


class MetaError(StorydumpError):
    """A DEFINITIVE, typed answer from Meta. Everything outside this
    hierarchy is a lost response and must be handled as ambiguous."""

    def __init__(
        self,
        *,
        code: int,
        subcode: Optional[int] = None,
        message: str = "",
        detail: Optional[dict] = None,
    ):
        self.code = code
        self.subcode = subcode
        #: Meta's whole answer, for the ledger: `error_subcode`,
        #: `error_user_title`, `error_user_msg`, `fbtrace_id`, `http_status`,
        #: every text field already scrubbed of the token by the adapter. A
        #: refused fetch keeps all of it on its permit, not just `{"error": 9004}`.
        self.detail: dict = dict(detail or {})
        super().__init__(
            f"meta error {code}"
            + (f"/{subcode}" if subcode is not None else "")
            + (f": {message}" if message else "")
        )


class MetaCapDeferral(MetaError):
    """Error 9 — the publish cap. Defer, never quarantine."""


class MetaRetryableError(MetaError):
    """Definitive non-effect that may succeed later; the job ladder retries.
    On a publish call :func:`says_no` decides whether it is definitive."""


class MetaTerminalError(MetaError):
    """Definitive and permanent; the intent fails and the cap refunds."""


def classify_error(code: int) -> type:
    """The closed routing table, code-only. Unknown → retryable (module
    docstring). A subcode-discriminated rule gets the parameter when one
    exists — until then a subcode arg would imply routing that does not
    happen."""
    if code == CAP_ERROR_CODE:
        return MetaCapDeferral
    if code in TERMINAL_CODES:
        return MetaTerminalError
    return MetaRetryableError


def says_no(exc: MetaError) -> bool:
    """Whether an error Meta answered a publish call with says that the story
    was not published. Not with a code in `UNCLEAR_CODES`, nor with one that
    could not be read. That is a 0 with an HTTP status; a call that was never
    made is a 0 without one."""
    if exc.code == 0:
        return exc.detail.get("http_status") is None
    return exc.code not in UNCLEAR_CODES


#: The most digits a number in Meta's answer may have: more than any code or
#: subcode Meta answers with, and few enough to keep a record or a log line
#: short.
NUMBER_DIGITS = 18
_DIGITS = re.compile(f"[0-9]{{1,{NUMBER_DIGITS}}}")


def number_of(value: Any) -> Optional[int]:
    """A number in Meta's answer, as an int: an int, or a string of decimal
    digits (Meta sometimes writes a subcode so), of at most `NUMBER_DIGITS`
    digits. None for anything else: a bool, a float (an infinite one
    included), a longer number, any other value."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if abs(value) < 10**NUMBER_DIGITS else None
    if isinstance(value, str):
        digits = value.strip()
        return int(digits) if _DIGITS.fullmatch(digits) else None
    return None


#: What `json_body` answers for a body that cannot be read.
UNREADABLE = object()


def json_body(response) -> Any:
    """A Meta answer's JSON body, or `UNREADABLE`: a body that is not JSON, or
    that nests deeper than the parser follows."""
    try:
        return response.json()
    except (ValueError, RecursionError):
        return UNREADABLE


@dataclass(frozen=True)
class ErrorObject:
    """Meta's `error` object as `error_object` reads it; a field it could not
    read is None."""

    code: Optional[int] = None
    subcode: Optional[int] = None
    type: Optional[str] = None
    message: Optional[str] = None
    fbtrace_id: Optional[str] = None
    user_title: Optional[str] = None
    user_msg: Optional[str] = None
    is_transient: bool = False


def error_object(body, *, secrets=()) -> Optional[ErrorObject]:
    """The `error` object of an answer's JSON body, read the one way every
    adapter reads it: its code and subcode by `number_of`; each text field,
    when it is a string, through `refusal_evidence.scrub_text` with *secrets*
    (what the request carried), so it carries no control character, and a
    type and a trace id bounded as short fields; `is_transient` only when
    Meta says true. None when the body holds no `error` object."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None

    def text(field: str, limit: int) -> Optional[str]:
        value = error.get(field)
        if not isinstance(value, str):
            return None
        return refusal_evidence.scrub_text(value, secrets=secrets)[:limit] or None

    return ErrorObject(
        code=number_of(error.get("code")),
        subcode=number_of(error.get("error_subcode")),
        type=text("type", refusal_evidence.FIELD_LIMIT),
        message=text("message", refusal_evidence.TEXT_LIMIT),
        fbtrace_id=text("fbtrace_id", refusal_evidence.FIELD_LIMIT),
        user_title=text("error_user_title", refusal_evidence.TEXT_LIMIT),
        user_msg=text("error_user_msg", refusal_evidence.TEXT_LIMIT),
        is_transient=error.get("is_transient") is True,
    )


#: What `error_fields` says of an answer whose four fields could not be read.
ERROR_FIELDS_UNREAD = "Meta's error fields could not be read"


def error_code(response) -> int:
    """Meta's error code from a refused answer (`error_object`): 0 when the
    answer holds no readable code."""
    error = error_object(json_body(response)) or ErrorObject()
    return error.code or 0


def error_fields(response, *, secrets=()) -> str:
    """Meta's error code, subcode, type and trace id from a refused answer,
    as text for a log line, read by `error_object` with *secrets* (what the
    request carried). Nothing else in the body is read, so its message, a
    token, a code or anything a person entered never reaches the line. A body
    that cannot be read, or whose `error` object holds none of the four in a
    form `error_object` reads, gets `ERROR_FIELDS_UNREAD`. It never raises."""
    error = error_object(json_body(response), secrets=secrets) or ErrorObject()
    fields = (error.code, error.subcode, error.type, error.fbtrace_id)
    if all(field is None for field in fields):
        return ERROR_FIELDS_UNREAD
    return (
        f"Meta error code={error.code} subcode={error.subcode}"
        f" type={error.type} fbtrace_id={error.fbtrace_id}"
    )


class StubMetaAdapter:
    """The sandbox Meta target the gate and the unit tests inject, and the
    gate's counting instrument.

    Every method records its call (a stub that counts, so
    at-most-once is COUNTED, not argued). Outcome scripts arm failure shapes
    per call, in order; an exhausted script means success.

    Script vocabulary (``publish_outcomes`` / ``create_outcomes`` /
    ``usage_outcomes``): ``"ok"`` · ``"error_9"`` · ``"retryable"`` ·
    ``"unclear"`` · ``"terminal"`` · ``"transport"``.
    ``status_script`` overrides the readiness ladder with literal
    ``status_code`` values, consumed per call. The ``transport`` outcome
    raises :class:`MetaLostResponse` — typed, but deliberately NOT a
    MetaError, because it models a lost response rather than an answer.
    """

    def __init__(
        self,
        *,
        ready_after_polls: int = 0,
        publish_outcomes: Optional[list] = None,
        create_outcomes: Optional[list] = None,
        usage_outcomes: Optional[list] = None,
        status_script: Optional[list] = None,
        quota_usage: int = 0,
        quota_total: int = 100,
    ):
        self._ready_after_polls = ready_after_polls
        self._publish_outcomes = list(publish_outcomes or [])
        self._create_outcomes = list(create_outcomes or [])
        self._usage_outcomes = list(usage_outcomes or [])
        self._status_script = list(status_script or [])
        self.quota_usage = quota_usage
        self.quota_total = quota_total
        self._ids = itertools.count(1)
        self._status_polls: dict[str, int] = {}
        self.create_calls: list[dict] = []
        self.status_calls: list[str] = []
        self.publish_calls: list[dict] = []
        self.usage_calls: list[str] = []
        self.usage_workspaces: list[Optional[str]] = []

    def _raise_scripted(self, script: list) -> None:
        if not script:
            return
        outcome = script.pop(0)
        if outcome == "ok":
            return
        if outcome == "error_9":
            raise MetaCapDeferral(code=9, message="Application request limit reached")
        if outcome == "retryable":
            raise MetaRetryableError(code=17, message="stubbed rate limit")
        if outcome == "unclear":
            # "Instagram server error. Try again.": an answer that does not say
            # whether the call took effect (`says_no`).
            raise MetaRetryableError(
                code=-1,
                subcode=2207001,
                message="stubbed: Instagram server error",
                detail={"error_subcode": 2207001, "http_status": 400},
            )
        if outcome == "terminal":
            # The shape of Meta's answer: 9004/2207052 with a user
            # message and a trace id — the gate proves they reach the ledger.
            raise MetaTerminalError(
                code=9004,
                subcode=2207052,
                message="stubbed unparseable media",
                detail={
                    "error_subcode": 2207052,
                    "error_user_title": "Media fetch failed",
                    "error_user_msg": "Only photo or video can be accepted as media type.",
                    "fbtrace_id": "stub-fbtrace",
                    "http_status": 400,
                },
            )
        if outcome == "container_gone":
            # Meta can answer a publish call about a container it has just
            # reported ready with "The requested resource does not exist"
            # (24/2207006). Retryable — and the float recreates the container
            # rather than re-publishing the id.
            raise MetaRetryableError(
                code=24,
                subcode=2207006,
                message="stubbed: The requested resource does not exist",
                detail={"error_subcode": 2207006, "http_status": 400},
            )
        if outcome == "transport":
            raise MetaLostResponse("stub transport lost")
        raise ValueError(f"unknown stub outcome: {outcome!r}")

    async def create_container(
        self,
        provider_account_ref: str,
        *,
        media_url: str,
        media_kind: str,
        caption: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> str:
        self.create_calls.append(
            {
                "ref": provider_account_ref,
                "media_url": media_url,
                "media_kind": media_kind,
                "caption": caption,
            }
        )
        self._raise_scripted(self._create_outcomes)
        container_id = f"ctr-{next(self._ids)}"
        self._status_polls[container_id] = 0
        return container_id

    async def container_status(
        self,
        container_id: str,
        *,
        provider_account_ref: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> str:
        # The real adapter needs the account to find its token (a resumed run
        # has no memory of the create); the stub keeps counting by container.
        self.status_calls.append(container_id)
        if self._status_script:
            return self._status_script.pop(0)
        polls = self._status_polls.get(container_id, 0)
        self._status_polls[container_id] = polls + 1
        return "FINISHED" if polls >= self._ready_after_polls else "IN_PROGRESS"

    async def publish(
        self,
        provider_account_ref: str,
        container_id: str,
        *,
        workspace_id: Optional[str] = None,
    ) -> str:
        self.publish_calls.append(
            {"ref": provider_account_ref, "container_id": container_id}
        )
        self._raise_scripted(self._publish_outcomes)
        return f"media-{next(self._ids)}"

    async def usage(
        self, provider_account_ref: str, *, workspace_id: Optional[str] = None
    ) -> dict:
        # `workspace_id` is recorded, not ignored (#1369): it names whose
        # credential pays for the read, and a stub that dropped it would let
        # an unscoped caller look scoped in every test.
        self.usage_calls.append(provider_account_ref)
        self.usage_workspaces.append(workspace_id)
        self._raise_scripted(self._usage_outcomes)
        return {"quota_usage": self.quota_usage, "quota_total": self.quota_total}

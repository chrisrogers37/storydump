"""The ingress dispatcher — the `/start` door, the group join path
and a group's move to a supergroup.

Three things are served, and the bound is still worth stating:

- **`/start <payload>`** — `link-` (identity: the `/start` only asks, and the
  prompt's Confirm tap — a `callback_query` served beside the cards' taps —
  links) and `bind-` (a group joins a workspace); `build_router` registers
  those two lanes and no other. The `inv-` lane (an invitation) is designed
  in `start_router.py` and not registered — an invitation is accepted on the
  web. The payload carries its own resolution, so these need no
  resolver.
- **A message in a group** — the Telegram join path: the person who wrote it
  becomes a member of the workspace the group is bound to, through the
  `fn_group_member_seen` door, which reads the group's binding as a definer,
  as the resolver door does.
- **A group's migration notice** — Telegram retired the group's chat id for a
  supergroup's; the binding follows it (`chat_migration`), before anything
  from the new id has to resolve through it.

**Not served: chat-inbound COMMANDS.** An "approve" typed in a group is not
dispatched here; the resolver door exists (`fn_resolve_binding`), so that
is a dispatch question, not a resolution one.

## Why an unservable update is a NAMED outcome and never a silent drop

A dispatcher that silently ignores what it cannot handle is
**indistinguishable from one that had nothing to do.** Both produce no error,
no log line worth reading, and no signal. So every update this cannot serve
leaves a named `outcome` and a log line. Silence here is a defect, not
tidiness — and a raise is worse: the delivery is admitted by the time this
runs, so an exception would roll the admission back and make Telegram
redeliver the same update forever.
"""

from __future__ import annotations

import logging
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import dataclass, replace
from typing import Any, Callable, NamedTuple, Optional

from sqlalchemy.exc import SQLAlchemyError

from src.exceptions.tenancy import TenantResolutionError
from src.config.settings import settings
from src.services.target import (
    auto_approval,
    rate_counters,
    callback_tokens,
    channel_bind,
    chat_migration,
    commands,
    identity,
    identity_link,
    membership_sync,
    outbox,
    prompts,
    enrollment,
    signup_admissions,
    tenant_resolution,
    unit_of_work,
)
from src.services.target.commands import Command, CommandRefused, CommandResult
from src.services.target.start_router import StartResult, StartRouter

#: How long a tap waits on another tap's row lock.
TAP_LOCK_TIMEOUT = "2s"

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# The tap
# ---------------------------------------------------------------------------

#: `rate_counters` scope for tap admission (`machinery.py` `ck_rate_scope`); the
#: window is a minute.
ADMISSION_SCOPE = "ws_admission"
ADMISSION_WINDOW_SECONDS = 60


class _AdmissionExhausted(Exception):
    """The window filled between the read and the debit (two taps raced)."""


#: A button's action → the command it runs.
ACTION_TO_COMMAND = {
    "post": "approve",
    "posted": "mark_posted",
    "skip": "skip",
    # "Yes, reject". A tap on Reject itself runs nothing (`ASKING`).
    "rejyes": "reject",
    # The review card: one command, the resolution in `args`.
    "itposted": "resolve_review",
    "notposted": "resolve_review",
    "again": "resolve_review",
    "giveup": "resolve_review",
    # On a rejected story's card, for its item (`TelegramDispatcher._allow`).
    "allow": "allow_item",
}
RESOLUTION_OF = {
    "itposted": "posted",
    "notposted": "retry",
    "again": "retry",
    "giveup": "cancel",
}
#: The verdict a review button's label carries: "🔁 Not there — post again"
#: is the member saying the story is not on Instagram, which `resolve_review`
#: requires before it re-approves an intent whose publish answer was lost.
#: "🔁 Post again" carries none: nothing was posted, so nobody was asked.
VERDICT_OF = {"notposted": "not_posted"}

#: The two taps that only ask, each with the command it asks about: 🚫 Reject and
#: the way back from its question (`TelegramDispatcher._ask`). Apart from
#: `ACTION_TO_COMMAND`, so that neither can ever run it.
ASKING = {"reject": "reject", "rejno": "reject"}

#: The outcomes a tap can end in that are not a command refusal reason or a
#: resolver refusal reason. Every one has an entry in ANSWERS.
TAP_OUTCOMES = (
    "executed",
    "answered",
    "menu",
    "asked",
    "older_card",
    "other_buttons",
    "no_message",
    "unlinked",
    "tap_failed",
)

_WEB = "open the queue on the web"
FALLBACK_ANSWER = (f"Couldn't do that — {_WEB}.", True)

#: outcome / refusal reason → (what the tapper reads, whether as an alert).
#: `show_alert` is for what the tapper must ACT on; a toast otherwise.
ANSWERS: dict[str, tuple[str, bool]] = {
    # tap outcomes
    "executed": ("Done.", False),  # replaced per action by `answer_for`
    "answered": ("Already decided.", False),  # replaced by the card's state
    "menu": ("", False),  # navigation answers with no toast
    "asked": ("", False),  # the card says it, to everybody in the chat
    "older_card": (
        f"This button is from an older card — {_WEB} for the current one.",
        True,
    ),
    # A menu tap whose button is not on the message it came from, which someone
    # else's tap may just have changed.
    "other_buttons": (
        f"This card's buttons have changed: use the current ones, or {_WEB}.",
        True,
    ),
    "no_message": (f"This card can't be acted on from here — {_WEB}.", True),
    "unlinked": (
        "Link your Telegram account first: sign in on the web and open"
        " Settings › Connections → Link Telegram.",
        True,
    ),
    "tap_failed": (
        f"Something went wrong on our side — try again in a moment, or {_WEB}.",
        True,
    ),
    # resolver refusals
    "unknown_binding": (
        "This chat isn't connected to a workspace — add it from Settings › Connections on the web.",
        True,
    ),
    "revoked_binding": ("This chat is no longer connected to a workspace.", True),
    "unknown_channel": FALLBACK_ANSWER,
    # Writing in the group is what joins (`membership_sync`), and a reply to the
    # bot's own message reaches it in privacy mode too. The last sentence is for a
    # person an admin removed, whom writing does not bring back.
    "not_a_member": (
        "You're not in this workspace yet. Reply to this card, then tap again."
        " Still not in? Ask a workspace admin.",
        True,
    ),
    "insufficient_role": ("Your role in this workspace can't do that.", True),
    # command refusals (`commands.REASONS`)
    "manual_mode": (
        "Direct publishing is off. Nothing was posted. An owner or admin can turn on"
        " “Post to Instagram for me” in Settings › Publishing. Or post in Instagram,"
        " then tap ✅ Posted myself.",
        True,
    ),
    "not_connected": (
        "Instagram isn't connected for this account yet — connect it in Settings ›"
        " Connections, or post by hand and tap ✅ Posted myself.",
        True,
    ),
    # Post now is on no card drawn since its item got a link, so the card the tap
    # came from does not show the link either.
    "has_link": (
        "This Story has a link to add, and Storydump can't add links. Post it in"
        " Instagram with the link, which is in the Queue, then tap ✅ Posted myself.",
        True,
    ),
    "may_have_posted": (
        "Instagram may have posted this one. Check your story: tap ✅ It posted"
        " if it's there, or 🔁 Not there — post again if it isn't.",
        True,
    ),
    "too_many": ("Too many actions at once — try again in a minute.", True),
    "not_found": ("That post is gone.", True),
    # A Configure tap on a card that cannot post again: a rejected story's or
    # a removed item's (the menu heals it), or an item removed between the
    # menu's read and the flag's write (`set_item_auto_approve` refuses it as
    # `locked`).
    "locked": ("This item can't post again.", False),
    # A Configure tap on a rejected story's card, whose one button is Allow again.
    "rejected": ("This Story was rejected.", False),
    # The past-posts source's selected media is not authorized or ready now.
    "media_unsuitable": (f"This post's media isn't ready to use — {_WEB}.", True),
    "cancelling": ("This card is being cancelled.", False),
    "illegal_transition": ("That card can't take this action any more.", False),
    "invalid_args": (f"Couldn't read that button — {_WEB}.", True),
    "unknown_command": FALLBACK_ANSWER,
    "not_built": FALLBACK_ANSWER,
    "workspace_required": FALLBACK_ANSWER,
}


def _executed_text(action: Optional[str], result: CommandResult) -> str:
    data = result.data or {}
    if action == "post":
        if data.get("dry_run") and data.get("paused"):
            return "✅ Approved — dry run, held while posting is paused"
        if data.get("dry_run"):
            return "✅ Approved — dry run, nothing will be published"
        if data.get("paused"):
            return "✅ Approved — posting is paused; it posts when you resume (within 3 days)"
        return "✅ Approved — posting shortly"
    if action == "posted" or action == "itposted":
        return "✅ Marked posted"
    if action in ("notposted", "again"):
        if data.get("dry_run"):
            return "🔁 Posting again — dry run, nothing will be published"
        if data.get("paused"):
            return "🔁 Posting again when you resume — posting is paused"
        return "🔁 Posting again shortly"
    if action == "giveup":
        return "🚫 Cancelled"
    if action == "skip":
        if data.get("repeats"):
            return "⏭️ Skipped this one"
        lasts = data.get("lock_days")
        return f"⏭️ Skipped for {prompts.days(lasts)}" if lasts else "⏭️ Skipped"
    if action == "rejyes":
        return "🚫 Rejected"
    if action == "allow":
        # An item nobody has rejected any more is answered alike, on any surface.
        allowed = data.get("was_rejected")
        return "↩️ Allowed again" if allowed else "Already allowed again."
    return "Done."


def _answered_text(result: CommandResult) -> str:
    """A tap on a card already decided answers with the card's own line, the
    `outcome_text` `command_executors._settle` writes, so the toast and the
    card never disagree — the rule that approved it included. What stands under
    the line stays on the card: Telegram takes 200 characters in an answer."""
    data = result.data or {}
    if data.get("outcome_text"):
        return f"Already: {data['outcome_text'].splitlines()[0]}"
    state = data.get("state")
    word = (
        prompts.outcome_word(state, data.get("published_via")) if state else "decided"
    )
    who = f" by {data['settled_by']}" if data.get("settled_by") else ""
    when = f" · {data['settled_at']}" if data.get("settled_at") else ""
    return f"Already: {word}{who}{when}"


def answer_for(
    key: str,
    *,
    result: Optional[CommandResult] = None,
    action: Optional[str] = None,
) -> tuple[str, bool]:
    """The answer a tap gets for an outcome or a refusal reason: (text, alert).
    Every reason the executors and the resolver can raise has an entry; an
    unknown one falls back to the web."""
    if key == "executed" and result is not None:
        return _executed_text(action, result), False
    if key == "answered" and result is not None:
        return _answered_text(result), False
    if key == "illegal_transition" and action in RESOLUTION_OF:
        # A button of an earlier review, or one that names none: its card has no
        # current buttons to point at.
        return ANSWERS["older_card"]
    if key == "has_link" and action == "again":
        return (
            "This Story has a link to add, and Storydump can't add links. Post it in"
            " Instagram with the link, which is in the Queue, then tap ✅ I posted it"
            " myself.",
            True,
        )
    if key == "has_link" and action in RESOLUTION_OF:
        # Whether it posted is still open, so its card records no post by hand.
        return (
            "This Story has a link to add, and Storydump can't add links. Check"
            " Instagram first. If it isn't there, choose Give up, then post it"
            " yourself with the link.",
            True,
        )
    if key in ("manual_mode", "not_connected") and action in RESOLUTION_OF:
        # Only an approval card can offer Posted myself.
        cause = (
            "Direct publishing is off."
            if key == "manual_mode"
            else "Reconnect Instagram in Settings › Connections."
        )
        if action == "again":
            # Never posted, so its card has a button for a post by hand.
            return (
                f"{cause} Or post it in Instagram yourself, then tap"
                " ✅ I posted it myself.",
                True,
            )
        return (
            f"{cause} Check Instagram first. Open Queue to retry or choose Give up."
            " Wait for cancellation confirmation before posting yourself.",
            True,
        )
    return ANSWERS.get(key, FALLBACK_ANSWER)


def _chat_channel(message: dict) -> str:
    """The binding channel a Telegram chat resolves under: a private chat is
    `telegram_dm`; a group, supergroup or channel is `telegram_group` —
    `channel_bindings.channel`'s vocabulary (`tenant_resolution.CHAT_CHANNELS`)."""
    chat_type = ((message.get("chat") or {}).get("type") or "").lower()
    return "telegram_dm" if chat_type == "private" else "telegram_group"


def _command_for(
    tap: callback_tokens.Tap,
    tenant: tenant_resolution.ResolvedTenant,
    *,
    user_id: str,
    actor_label: Optional[str],
    message: dict,
) -> Command:
    """The `Command` a parsed tap runs, built from the button's action and the
    resolved chat — the middle step of `_tap`, kept out of its body so the
    tap's sequence reads in one sitting.
    Nothing here reads the database or decides anything: every gate is the
    executors' own."""
    args: dict[str, Any] = {"intent_id": tap.intent_id}
    if tap.action in RESOLUTION_OF:
        args["resolution"] = RESOLUTION_OF[tap.action]
        if tap.episode is not None:
            args["episode"] = tap.episode
    if tap.action in VERDICT_OF:
        args["verdict"] = VERDICT_OF[tap.action]
    question = callback_tokens.token("rejyes", tap.intent_id)
    return Command(
        kind=ASKING.get(tap.action) or ACTION_TO_COMMAND[tap.action],
        workspace_id=tenant.workspace_id,
        actor_user_id=user_id,
        channel="telegram",
        args=args,
        # The tapper's name rides with the command — on its own
        # field, never in `args` — so the outcome line needs no
        # second identity read.
        actor_label=actor_label,
        # The card this tap came from: a settled story's answer edits it —
        # adopting a message the ledger never learned, or repainting a known
        # card whose newest edit did not land — so no card keeps dead buttons.
        binding_id=tenant.channel_binding_id,
        card_ref=str(message["message_id"]),
        # Its own buttons are the question's, or the message shows them.
        card_asks=tap.action in ("rejyes", "rejno") or _has_button(message, question),
    )


#: The command a card menu's toggle runs; its floor is the menu's gate,
#: which navigation passes too.
MENU_COMMAND = "set_item_auto_approve"


class _CardEdit(NamedTuple):
    """The tapped card rewritten by the route's one edit: its words, its
    buttons and how its message stands (`TapResult.edit_card`)."""

    text: str
    markup: dict
    stands_as: str


def _stands_as(message: dict, record: outbox.CardRecord) -> str:
    """Whether the tapped message is a photo or video, whose words are its
    caption, or a text. The message says so itself; one Telegram no longer shows
    is as the ledger recorded it."""
    if message.get("photo") or message.get("video") or message.get("caption"):
        return "media"
    if message.get("text"):
        return "text"
    return "media" if record.sent_as == "media" else "text"


def _has_button(message: dict, data: Any) -> bool:
    """Whether *data* is a button of *message*, as Telegram sends it with the tap."""
    rows = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    return any(button.get("callback_data") == data for row in rows for button in row)


#: An edit that clears a message's buttons.
_NO_KEYBOARD: dict = {"inline_keyboard": []}

#: What still holds a flagged item back, by `auto_approval.decide`'s block.
_HELD_BACK = {
    "api_off": " (once Post to Instagram for me is on)",
    "no_login": " (once Instagram is connected for this account)",
    "link": " (items with a link to add still ask)",
}


async def _flag_answer(conn, workspace_id: str, intent_id: str, on: bool) -> str:
    """What the toggle answers: the flag, and what still holds it back as the
    serve step would decide it now (`auto_approval.decide`, read after the
    flag's write) — the first block it names, as a waiting card's note does —
    so the answer never promises what the sweep would not do."""
    if not on:
        return "Auto-approve off"
    found = await auto_approval.facts(
        conn, workspace_id=workspace_id, intent_id=intent_id
    )
    # The next serve is another story: this one's pending cancel is no
    # business of its, and `decide` names no block at all for a cancel.
    held = (
        auto_approval.decide(found._replace(cancel_requested=False)).blocked_by
        if found is not None
        else None
    )
    return (
        "🔁 Auto-approve on: next time this item is served, it posts without a tap"
        + _HELD_BACK.get(held, "")
    )


@dataclass(frozen=True)
class TapResult:
    """What a served `callback_query` leaves for the route: the outcome (for
    the log and the counters), the query to answer and the card it came from
    (`chat_ref`/`message_ref` — the no-message gate reads them, and so does
    the route's one edit, `edit_text`, `edit_markup` or both). The route answers
    AFTER the commit, best effort; the transaction is the ack. `reply`
    exists so `_acknowledge`'s `/start` branch reads False."""

    outcome: str
    handled: bool
    callback_query_id: Optional[str]
    chat_ref: Optional[str]
    message_ref: Optional[str]
    answer_text: str
    show_alert: bool = False
    reply: Optional[str] = None
    #: Text that replaces the tapped message, its buttons removed — the
    #: identity link's confirmation prompt, or a waitlist ping its Admit
    #: settled — edited by the route after the commit, best effort. A
    #: card's outcome edit is the outbox's, never this.
    edit_text: Optional[str] = None
    #: The keyboard the tapped card's Configure menu leaves: the
    #: menu, Back to the card's keyboard, or none. One edit by the route after
    #: the commit, best effort; never through the outbox or the ledger.
    edit_markup: Optional[dict] = None
    #: How the tapped card's message stands, `media` or `text`, when its words
    #: are rewritten with its buttons: the question before a Reject, or the
    #: card's own words back. None for a message that is no story's card.
    edit_card: Optional[str] = None
    #: The closed suitability reason of a `media_unsuitable` refusal
    #: (`CommandRefused.facts["source_reason"]`, read by `_source_reason`), for
    #: the log lines alone: the dispatcher's and the route's `tap answered`.
    #: The tapper reads `answer_text`, never this.
    source_reason: Optional[str] = None


# ---------------------------------------------------------------------------
# The waitlist ping's ✅ Admit: user-plane, for the operators
# ---------------------------------------------------------------------------

#: An Admit tap by anyone but a linked user in `OPS_USER_IDS`.
NOT_OPERATOR = "not_operator"

#: An Admit tap's outcome → (what the operator reads, whether as an alert):
#: `signup_admissions.admit`'s answers (it is never asked to resend), and the
#: tap's own.
ADMIT_ANSWERS: dict[str, tuple[str, bool]] = {
    "admitted": ("✅ Admitted — the email is queued", False),
    "admitted_before": ("Already admitted. Send again is on the waitlist page.", False),
    "signed_up": ("Already signed up", False),
    "invalid_email": ("This address can't be admitted", True),
    "not_configured": ("Can't admit: WEB_APP_URL isn't set on the API", True),
    "enrollment_paused": ("New admissions are paused", True),
    "enrollment_full": ("The intake wave is full or closed", True),
    "enrollment_stale": ("Confirm the current wave from the owner waitlist page", True),
    "enrollment_forbidden": (
        "Only the designated owner may issue managed admissions",
        True,
    ),
    "enrollment_unavailable": (
        "Enrollment couldn't be confirmed. Try again later.",
        True,
    ),
    "not_found": ("This signup is no longer on the waitlist", True),
    NOT_OPERATOR: ("Only the site's operators can admit", True),
    "tap_failed": ("Something went wrong on our side — try again in a moment", True),
}

#: The line a settled ping gains under its own text, its button gone. One whose
#: address was admitted or had signed up before gains the tap's answer instead.
ADMITTED_BY = "✅ Admitted by {}"


async def _admit(conn, from_id, ref: str) -> tuple[str, Optional[str]]:
    """An Admit tap's gates, in order, as (outcome, the line its ping gains).

    1. The tapper is a linked user in `OPS_USER_IDS`, asked as `require_ops`
       asks it (`Settings.is_ops`), whose account is active (the read that
       picks the ping's recipients); anyone else is `not_operator`, and
       nothing is written.
    2. The ref finds its entry (`fn_waitlist`); one removed by hand is
       `not_found`.
    3. `signup_admissions.admit` on this connection, so the admission and its
       email's job commit with the delivery; with no web origin for the claim
       link it answers `not_configured`.
    """
    tapper = (
        None
        if from_id is None
        else await identity.tapper_for_identity(
            conn, provider=identity.PROVIDER_TELEGRAM, external_id=str(from_id)
        )
    )
    if tapper is None or not settings.is_ops(tapper[0]):
        return NOT_OPERATOR, None
    # Active, as the ping's recipients are: a disabled account still named in
    # `OPS_USER_IDS` cannot admit from an older ping.
    if str(from_id) not in await identity.telegram_ids_for(conn, [tapper[0]]):
        return NOT_OPERATOR, None
    found = await signup_admissions.waitlist(conn, ref=ref)
    if not found:
        return "not_found", None
    # One savepoint for the admission and its email's job, so nothing past the
    # door can leave the delivery committing an admission without its email.
    async with conn.begin_nested():
        outcome = await signup_admissions.admit(
            conn,
            email=found[0]["email"],
            claim_base=signup_admissions.claim_base(settings.web_app_origin),
            # A waitlist card carries no policy revision. Even an owner must
            # confirm the current wave on the web or CLI to take a managed spot.
            managed_issuer=enrollment.authority(tapper[0]) == "owner",
        )
    if outcome == "admitted":
        user_id, label = tapper
        # A tapper's name, else the long way, as a card tap's outcome line.
        name = label or await identity.display_name_for(conn, user_id=user_id)
        return outcome, ADMITTED_BY.format(name)
    if outcome in ("admitted_before", "signed_up"):
        return outcome, ADMIT_ANSWERS[outcome][0]
    return outcome, None


#: Neither a `/start` nor a group message — a DM that is not a command, an
#: edit, a callback query, a channel post. Served by nothing here, and SAID
#: rather than dropped.
NOT_A_START = "not_a_start"
#: The join path raised (a database error, a missing door): named, logged
#: with the traceback, and the delivery stays admitted so Telegram does not
#: redeliver it forever.
MEMBERSHIP_SYNC_FAILED = "membership_sync_failed"


def build_router() -> StartRouter:
    """The one `/start` door, with every lane registered into it.

    Registration is how a lane joins the door; a second door would break
    the lanes' disjointness. The `inv-` lane is not registered: nothing
    below serves it, and the docstring at the top says so.
    """
    router = StartRouter()
    identity_link.register(router)
    channel_bind.register(router)
    return router


#: The key every past-posts reader asks its executor for
#: (`source_policy._read_context`, `category_mix.destination_projection`,
#: `versioned_mix.resource` and `preview`, `command_executors.sync_now`, each
#: spelling it inline; `TestTheKeyIsTheReadersOwn` pins this to them). The
#: web's unit of work sets it on its session (`principal.open_tenant`).
PAST_POSTS_CAPABILITY_KEY = "past_posts_capability"
_ABSENT = object()


@contextmanager
def _carrying_capability(conn, capability):
    """*conn* carries *capability* for the block, then what it carried before.

    A delivery runs on a pooled connection, and `AsyncConnection.info` is the
    pooled DBAPI connection's own dict (SQLAlchemy's `_ConnectionRecord.info`):
    it outlives the checkout and is cleared only when the pool reconnects. So
    the value is set for one dispatch, and the prior one is put back (or the
    key removed) however the dispatch ends, as `unit_of_work.apply_gucs` makes
    a tenant die with its transaction. The dict is read once, because an
    invalidated connection's `info` raises. Writing to that dict after a hard
    invalidation is still safe: the invalidation has already checked the
    record back into the pool, nothing between it and the `finally` waits on
    the database or lets another delivery run (an invalidated connection
    refuses every later statement of its transaction at once), and the pool
    clears `info` before it hands that record out again. A connection with no
    `info` dict (a test's double, or None) is dispatched as it is."""
    info = getattr(conn, "info", None)
    if not isinstance(info, dict):
        yield
        return
    prior = info.get(PAST_POSTS_CAPABILITY_KEY, _ABSENT)
    info[PAST_POSTS_CAPABILITY_KEY] = capability
    try:
        yield
    finally:
        if prior is _ABSENT:
            info.pop(PAST_POSTS_CAPABILITY_KEY, None)
        else:
            info[PAST_POSTS_CAPABILITY_KEY] = prior


#: A suitability reason is a snake_case code: the literals of
#: `fn_source_asset_suitability`'s CASE (`ddl/04_functions.sql`) and
#: `command_executors._admit_media`'s `not_found`. The guard admits a value
#: shaped like one (lowercase letters and underscores, 64 at most), which does
#: not prove it is one of those codes. Anything else is logged as `unlisted`,
#: so a value holding a space, a digit, a dot or a slash never reaches a log
#: line.
_REASON_CODE = re.compile(r"[a-z][a-z_]{0,63}")
UNLISTED_REASON = "unlisted"


def _source_reason(exc: Exception) -> Optional[str]:
    """The suitability reason a refusal carries, for the log lines: the value
    when it is shaped like a code (`_REASON_CODE`), `unlisted` when it is not,
    and None for a refusal that carries none (every refusal but
    `media_unsuitable`, and every resolver refusal)."""
    reason = (getattr(exc, "facts", None) or {}).get("source_reason")
    if reason is None:
        return None
    if isinstance(reason, str) and _REASON_CODE.fullmatch(reason):
        return reason
    return UNLISTED_REASON


class TelegramDispatcher:
    """`IngressRuntime.dispatch` for the `/start` door.

    Constructed once at the composition root and closed over for the app's
    lifetime — the `IngressRuntime` docstring's rule, since it holds the
    router and a reader of the app's past-posts capability rather than
    per-request state. Each delivery reads the capability as it runs and is
    dispatched with it on its connection, as the web reads `request.app.state`
    on every request (`principal.open_tenant`).
    """

    def __init__(
        self,
        router: Optional[StartRouter] = None,
        *,
        capability: Optional[Callable[[], Any]] = None,
    ) -> None:
        if capability is not None and not callable(capability):
            # A value would be read once, here: a reader keeps `app.state`
            # the one source, as it is for the web.
            raise TypeError("capability is a zero-argument reader, not a value")
        self.router = router if router is not None else build_router()
        #: Reads the app's past-posts capability (`app.state`) when a delivery
        #: runs; None, or a reader that answers None, carries none.
        self._capability = capability

    @property
    def past_posts_capability(self):
        """The capability a delivery dispatched now would carry."""
        return self._capability() if self._capability is not None else None

    async def __call__(self, conn, payload: dict):
        """Dispatch one admitted delivery, with the app's past-posts capability,
        read now, on *conn* for this dispatch alone. Never raises for an
        unservable update — the delivery is already admitted, so raising would
        strand it.
        """
        with _carrying_capability(conn, self.past_posts_capability):
            return await self._dispatch(conn, payload)

    async def _dispatch(self, conn, payload: dict):
        """The delivery, by kind: a tap, a group's migration notice, a group
        message, a `/start`."""
        if isinstance(payload.get("callback_query"), dict):
            return await self._tap(conn, payload)
        moved = chat_migration.migration_of(payload)
        if moved is not None:
            old_ref, new_ref = moved
            return await chat_migration.follow(conn, old_ref=old_ref, new_ref=new_ref)
        start_payload = StartRouter.payload_of(payload)
        writer = membership_sync.group_message_of(payload)
        if writer and (start_payload is None or start_payload == ""):
            # The Telegram join path. A BARE `/start` in a group
            # is speech, not a greeting request: the greeting is the DM's, and
            # in a group it would be a lever anyone could pull to make the bot
            # talk. Named outcomes, no reply, and never a raise.
            return await self._observe(conn, *writer)
        if start_payload is None:
            logger.info(
                "ingress: update is neither a /start command nor a group message;"
                " not served here; chat-inbound commands are not dispatched (#854)"
            )
            return StartResult(outcome=NOT_A_START, handled=False)
        result = await self.router.dispatch(conn, payload)
        logger.info("ingress: /start dispatched, outcome=%s", result.outcome)
        return result

    async def _tap(self, conn, payload: dict) -> TapResult:
        """A button tap on a card: parse → resolve the chat →
        resolve the tapper → the command port, as the tapping member, on this
        connection with the actor GUCs set. Every refusal is an ANSWER; only a
        database error escapes (the route maps it). Nothing here speaks to
        Telegram — the route answers after the commit. A card command's edit
        is the outbox's; a menu tap (`_menu`) leaves its keyboard for the
        route's one edit (`TapResult.edit_markup`). The identity link's
        prompt and the waitlist ping are no card: their taps go first, to the
        user-plane `_link_tap` and `_admit_tap`."""
        started = time.monotonic()
        cq: dict[str, Any] = payload["callback_query"]
        qid = cq.get("id")
        qid = None if qid is None else str(qid)
        message = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        chat_ref = None if chat_id is None else str(chat_id)
        message_ref = None if message_id is None else str(message_id)
        action: Optional[str] = None
        workspace: Optional[str] = None

        def done(
            outcome: str,
            *,
            result: Optional[CommandResult] = None,
            answer_key: Optional[str] = None,
            answer: Optional[tuple[str, bool]] = None,
            edit_markup: Optional[dict] = None,
            card: Optional[_CardEdit] = None,
            source_reason: Optional[str] = None,
        ) -> TapResult:
            text, alert = answer or answer_for(
                answer_key or outcome, result=result, action=action
            )
            logger.info(
                "tap update_id=%s workspace=%s action=%s outcome=%s dispatch_ms=%d"
                " source_reason=%s",
                payload.get("update_id"),
                workspace,
                action,
                outcome,
                int((time.monotonic() - started) * 1000),
                source_reason,
            )
            return TapResult(
                outcome=outcome,
                handled=True,
                callback_query_id=qid,
                chat_ref=chat_ref,
                message_ref=message_ref,
                answer_text=text,
                show_alert=alert,
                edit_text=card.text if card else None,
                edit_markup=card.markup if card else edit_markup,
                edit_card=card.stands_as if card else None,
                source_reason=source_reason,
            )

        link_tap = callback_tokens.parse_link(cq.get("data"))
        if link_tap is not None:
            return await self._link_tap(conn, payload, link_tap, started)
        admit_tap = callback_tokens.parse_admit(cq.get("data"))
        if admit_tap is not None:
            return await self._admit_tap(conn, payload, admit_tap, started)

        try:
            tap = callback_tokens.parse(cq.get("data"))
            if tap is None:
                return done("older_card")
            action = tap.action
            if chat_ref is None or message_ref is None:
                # Inline mode, or a message Telegram no longer shows us: there
                # is no card to act on.
                return done("no_message")
            try:
                tenant = await tenant_resolution.resolve_chat(
                    conn, _chat_channel(message), chat_ref
                )
            except TenantResolutionError as exc:
                return done(exc.reason)
            workspace = tenant.workspace_id
            from_id = (cq.get("from") or {}).get("id")
            tapper = (
                None
                if from_id is None
                else await identity.tapper_for_identity(
                    conn, provider="telegram", external_id=str(from_id)
                )
            )
            if tapper is None:
                return done("unlinked")
            user_id, actor_label = tapper
            # One statement for the tenant and actor GUCs AND the lock
            # timeout: a tap waits on another tap's row lock for at most 2 s;
            # past it the database refuses, the route answers 5xx and Telegram
            # redelivers — read-then-decide makes the retry safe, and no
            # convoy can hold the ingress pool hostage.
            await unit_of_work.apply_gucs(
                conn,
                tenant_id=tenant.workspace_id,
                actor_kind="user",
                actor_user_id=str(user_id),
                channel="telegram",
                lock_timeout=TAP_LOCK_TIMEOUT,
            )
            limit = int(settings.TARGET_TAP_ADMISSION_PER_MINUTE)
            window = rate_counters.window_start(
                datetime.now(timezone.utc), ADMISSION_WINDOW_SECONDS
            )
            try:
                if tap.action in prompts.MENU_ACTIONS:
                    # The menu replaces the buttons of the message it was tapped
                    # on, so that message has to be the one it belongs to.
                    if not _has_button(message, cq.get("data")):
                        return done("other_buttons")
                    outcome, answer, markup = await self._menu(
                        conn, tap, tenant, str(user_id), actor_label, window, limit
                    )
                    return done(outcome, answer=answer, edit_markup=markup)
                command = _command_for(
                    tap,
                    tenant,
                    user_id=str(user_id),
                    actor_label=actor_label,
                    message=message,
                )
                if tap.action in ASKING:
                    return done(
                        **await self._ask(
                            conn, tap, command, tenant, message, window, limit
                        )
                    )
                if tap.action == "allow":
                    return done(
                        **await self._allow(conn, tap, command, tenant, window, limit)
                    )
                # Tap admission: the workspace's window is DEBITED inside
                # `_execute_with_debit`'s savepoint, only for a flip that ran —
                # the increment's own `WHERE count < limit` is the check,
                # atomic under the row lock, so at the limit the flip rolls
                # back with the savepoint and the tapper is told; nothing is
                # spent, the delivery is consumed (a repeat is a fresh update).
                # No read runs before the flip: a repeat tap on a settled card
                # is answered with its state even at the cap, because
                # `_settle` answers before any write.
                result = await self._execute_with_debit(
                    conn, command, tenant, window, limit
                )
            except (TenantResolutionError, CommandRefused) as exc:
                # The refusal's closed suitability reason rides to the log
                # lines (`TapResult.source_reason`); the answer is the reason's.
                return done(exc.reason, source_reason=_source_reason(exc))
            except _AdmissionExhausted:
                return done("too_many")
            outcome = "answered" if result.outcome == "answered" else "executed"
            return done(outcome, result=result)
        except SQLAlchemyError:
            raise  # the route's business: a database fault is not a tap outcome
        except Exception:  # noqa: BLE001 — a poisoned update must be a NAMED outcome
            logger.exception(
                "tap failed (update_id=%s) — answered as tap_failed, delivery kept",
                payload.get("update_id"),
            )
            return done("tap_failed")

    async def _link_tap(
        self, conn, payload: dict, link_tap: callback_tokens.LinkTap, started: float
    ) -> TapResult:
        """Confirm or Cancel on the identity link's prompt — the `link-`
        lane's second step, user-plane like its first: no chat resolution, no
        tenant, no command port and no admission debit (no workspace exists to
        charge). Every gate is :func:`identity_link.handle_tap`'s; this only
        reads the update. A database error escapes to the route as a card
        tap's does; anything else is a named `tap_failed`."""
        cq: dict[str, Any] = payload["callback_query"]
        qid = None if cq.get("id") is None else str(cq.get("id"))
        message = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat = message.get("chat") or {}
        sender = cq.get("from") or {}
        chat_ref = None if chat.get("id") is None else str(chat.get("id"))
        message_id = message.get("message_id")
        message_ref = None if message_id is None else str(message_id)
        try:
            outcome = await identity_link.handle_tap(
                conn,
                link_tap,
                from_user_id=None if sender.get("id") is None else str(sender["id"]),
                chat_ref=chat_ref,
                chat_type=chat.get("type"),
                display_name=sender.get("username") or sender.get("first_name"),
            )
        except SQLAlchemyError:
            raise
        except Exception:  # noqa: BLE001 — a poisoned update must be a NAMED outcome
            logger.exception(
                "link tap failed (update_id=%s) — answered as tap_failed, delivery kept",
                payload.get("update_id"),
            )
            text, alert = answer_for("tap_failed")
            outcome = identity_link.LinkTapOutcome("tap_failed", text, alert)
        logger.info(
            "link tap update_id=%s action=%s outcome=%s dispatch_ms=%d",
            payload.get("update_id"),
            link_tap.action,
            outcome.outcome,
            int((time.monotonic() - started) * 1000),
        )
        return TapResult(
            outcome=outcome.outcome,
            handled=True,
            callback_query_id=qid,
            chat_ref=chat_ref,
            message_ref=message_ref,
            answer_text=outcome.answer_text,
            show_alert=outcome.show_alert,
            edit_text=outcome.edit_text,
        )

    async def _admit_tap(
        self, conn, payload: dict, admit_tap: callback_tokens.AdmitTap, started: float
    ) -> TapResult:
        """✅ Admit on a waitlist ping, user-plane like `_link_tap`: no
        chat resolution, no tenant, no command port and no admission debit
        (no workspace exists to charge). The gates are `_admit`'s, and every
        outcome is an answer from `ADMIT_ANSWERS`. Once the entry is admitted,
        by this tap or before it, the ping is edited: its own text and one
        line, its button gone. A database error escapes to the route as a card
        tap's does; anything else is a named `tap_failed`. The log names the
        outcome and the update, never the address, the ref or a chat id."""
        cq: dict[str, Any] = payload["callback_query"]
        qid = None if cq.get("id") is None else str(cq.get("id"))
        message = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        try:
            outcome, line = await _admit(
                conn, (cq.get("from") or {}).get("id"), admit_tap.ref
            )
        except SQLAlchemyError:
            raise
        except Exception:  # noqa: BLE001 — a poisoned update must be a NAMED outcome
            logger.exception(
                "admit tap failed (update_id=%s) — answered as tap_failed, delivery kept",
                payload.get("update_id"),
            )
            outcome, line = "tap_failed", None
        logger.info(
            "admit tap update_id=%s outcome=%s dispatch_ms=%d",
            payload.get("update_id"),
            outcome,
            int((time.monotonic() - started) * 1000),
        )
        text, alert = ADMIT_ANSWERS.get(outcome, ADMIT_ANSWERS["tap_failed"])
        ping = message.get("text")
        return TapResult(
            outcome=outcome,
            handled=True,
            callback_query_id=qid,
            chat_ref=None if chat_id is None else str(chat_id),
            message_ref=None if message_id is None else str(message_id),
            answer_text=text,
            show_alert=alert,
            # The ping's own words and the line; no text from Telegram (a
            # message it no longer shows us) leaves the ping alone.
            edit_text=f"{ping}\n{line}" if line and ping else None,
        )

    async def _menu(
        self, conn, tap, tenant, user_id: str, actor_label, window, limit: int
    ) -> tuple[str, tuple[str, bool], dict]:
        """A Configure tap: open the menu, go Back, or turn the item's
        Auto-approve flag. Behind the gate the flag's command applies, and the
        tap's admission is spent, so one workspace's burst of menu taps is
        capped (`TARGET_TAP_ADMISSION_PER_MINUTE`), like its other taps that
        write. The answer is (outcome, (text, alert), the keyboard the edit
        leaves). The toggle decides nothing about the card it was tapped on:
        the flag acts the next time the item is served. A card that cannot
        post again — a rejected story's, a removed item's — heals on touch to
        its story's own keyboard (`keyboard_of`)."""
        await commands.authorize(
            conn, MENU_COMMAND, workspace_id=tenant.workspace_id, actor_user_id=user_id
        )
        row = await prompts.card_facts(
            conn, workspace_id=tenant.workspace_id, intent_id=tap.intent_id
        )
        if row is None:
            raise CommandRefused("not_found", f"intent {tap.intent_id}")
        card = prompts.keyboard_of(tap.intent_id, row)
        if card is None or row["item_state"] == "removed":
            await self._spend(conn, tenant.workspace_id, window, limit)
            return "menu", ANSWERS["locked"], card or _NO_KEYBOARD
        if row["state"] == "rejected":
            await self._spend(conn, tenant.workspace_id, window, limit)
            return "menu", ANSWERS["rejected"], card
        if tap.action in ("aa1", "aa0"):
            on = tap.action == "aa1"
            command = Command(
                kind=MENU_COMMAND,
                workspace_id=tenant.workspace_id,
                actor_user_id=user_id,
                channel="telegram",
                args={"media_item_id": str(row["media_item_id"]), "auto_approve": on},
                actor_label=actor_label,
            )
            await self._execute_with_debit(conn, command, tenant, window, limit)
            answer = await _flag_answer(conn, tenant.workspace_id, tap.intent_id, on)
            menu = prompts.menu_keyboard(
                tap.intent_id, on=on, settings_url=prompts.settings_url()
            )
            return "executed", (answer, False), menu
        await self._spend(conn, tenant.workspace_id, window, limit)
        if tap.action == "cfg":
            menu = prompts.menu_keyboard(
                tap.intent_id,
                on=bool(row["auto_approve"]),
                settings_url=prompts.settings_url(),
            )
            return "menu", ANSWERS["menu"], menu
        return "menu", ANSWERS["menu"], card

    async def _ask(
        self, conn, tap, command: Command, tenant, message: dict, window, limit: int
    ) -> dict[str, Any]:
        """A tap on 🚫 Reject, or on the way back from its question: what `_tap`
        is done with, as `done`'s arguments. *command* is what "Yes, reject"
        would run.

        **Reject decides nothing here.** The card asks, in its own words and
        with three buttons (`prompts.reject_question`), and "Yes, reject" is a
        command tap like any other. It is asked in the card because several
        people share one: a popup is seen by the person who tapped, and the next
        one would stand before the buttons without a word.

        The question is an edit of the tapped message alone, by the route, as
        Configure's menu is, and spends one admission as a menu tap does. The
        ledger never has it, so the story waits as before, on the web too, and
        whatever the outbox next writes on the card writes over it. A story that
        no longer waits is answered as any late tap is, and its card's line
        comes from the outbox (`Command.card_asks`).

        The message has to be one of the story's cards, as the ledger knows it,
        or a copy that shows the button: Telegram does not bind a button to its
        message."""
        found = await self._execute_with_debit(
            conn, command, tenant, window, limit, run=commands.before_reject
        )
        if found.outcome == "answered":
            return {"outcome": "answered", "result": found}
        record = await outbox.card_at(
            conn,
            workspace_id=tenant.workspace_id,
            binding_id=tenant.channel_binding_id,
            intent_id=tap.intent_id,
            ref=str(message["message_id"]),
        )
        shown = callback_tokens.token(tap.action, tap.intent_id)
        if record is None or not (record.known or _has_button(message, shown)):
            return {"outcome": "other_buttons"}
        facts = await prompts.card_facts(
            conn, workspace_id=tenant.workspace_id, intent_id=tap.intent_id
        )
        await self._spend(conn, tenant.workspace_id, window, limit)
        stands_as = _stands_as(message, record)
        words = record.words(stands_as)
        removed = facts["item_state"] == "removed"
        if tap.action == "rejno" or removed:
            # The card as it was: its words, and its buttons, or none for an
            # item that left the library.
            own = prompts.keyboard_of(tap.intent_id, facts) or _NO_KEYBOARD
            return {
                "outcome": "menu",
                "answer": ANSWERS["locked" if removed else "menu"],
                "card": _CardEdit(words, own, stands_as),
            }
        story = {k: found.data[k] for k in ("skip_days", "repeats")}
        question = prompts.reject_question(media_kind=facts["media_kind"], **story)
        buttons = prompts.reject_keyboard(tap.intent_id, **story)
        return {
            "outcome": "asked",
            "card": _CardEdit(f"{words}\n\n{question}", buttons, stands_as),
        }

    async def _allow(
        self, conn, tap, command: Command, tenant, window, limit: int
    ) -> dict[str, Any]:
        """↩️ Allow again on a rejected story's card: the Library's command for
        its item, whose own edits tell every card, this one included. When
        somebody was first, only a card that missed their edit still shows the
        button, so this one is written again. An item that left the library cannot
        be allowed, and the cards stop saying that it can."""
        ws = tenant.workspace_id
        await commands.authorize(
            conn, command.kind, workspace_id=ws, actor_user_id=command.actor_user_id
        )
        facts = await prompts.card_facts(conn, workspace_id=ws, intent_id=tap.intent_id)
        if facts is None:
            raise CommandRefused("not_found", f"intent {tap.intent_id}")
        story = {"workspace_id": ws, "intent_id": tap.intent_id}
        rejected = facts["state"] == "rejected"
        if rejected and facts["item_state"] == "removed":
            await self._spend(conn, ws, window, limit)
            line = await prompts.rejected_line(conn, **story)
            await outbox.restate_everywhere(conn, **story, outcome_text=line)
            return {"outcome": "locked"}
        item = {"media_item_id": str(facts["media_item_id"])}
        result = await self._execute_with_debit(
            conn, replace(command, args=item), tenant, window, limit
        )
        if rejected and not result.data["was_rejected"]:
            await outbox.adopt_card(
                conn,
                **story,
                binding_id=command.binding_id,
                ref=command.card_ref,
                outcome_text=await prompts.rejected_line(conn, **story),
                again=True,
            )
        return {"outcome": "executed", "result": result}

    async def _execute_with_debit(
        self, conn, command: Command, tenant, window, limit: int, *, run=None
    ) -> CommandResult:
        """Run the command (through the port, or by *run*) and spend the
        workspace's admission for it, both inside ONE savepoint. Every refusal
        leaves through the caller's `except` arms: the savepoint unwinds here, in
        this frame, before the exception reaches them.

        A savepoint: a refusal the database raised mid-executor (the guard's
        last line; `publish_cap`'s manual-post flip) must not leave the
        admission's transaction aborted — the route's COMMIT would silently
        become a ROLLBACK and the delivery would be lost with a 200.
        """
        run = run or commands.execute
        begin_nested = getattr(conn, "begin_nested", None)
        if callable(begin_nested):
            async with begin_nested():
                result = await run(conn, command)
                await self._debit(conn, tenant.workspace_id, window, limit, result)
        else:
            result = await run(conn, command)
            await self._debit(conn, tenant.workspace_id, window, limit, result)
        return result

    @staticmethod
    async def _debit(conn, workspace_id: str, window, limit: int, result) -> None:
        """Spend one unit of the workspace's tap admission for a flip that RAN
                (`executed`, or `enqueued` — a `post` that minted its job), and for an
                `answered` tap that ADOPTED a card, which writes a row and a paced edit.
        An `answered` no-op and a refusal spend nothing. Raises
                :class:`_AdmissionExhausted` when the window is full — inside the
                caller's savepoint, so the flip rolls back with it."""
        outcome = getattr(result, "outcome", None)
        wrote = outcome in ("executed", "enqueued") or (
            outcome == "answered"
            and bool((getattr(result, "data", None) or {}).get("adopted"))
        )
        if not wrote:
            return
        await TelegramDispatcher._spend(conn, workspace_id, window, limit)

    @staticmethod
    async def _spend(conn, workspace_id: str, window, limit: int) -> None:
        """One unit of the workspace's tap admission, or
        :class:`_AdmissionExhausted` when the window is full."""
        n = await rate_counters.increment(
            conn,
            scope=ADMISSION_SCOPE,
            key=workspace_id,
            window_start=window,
            limit=limit,
        )
        if n is None:
            raise _AdmissionExhausted()

    async def _observe(
        self, conn, chat_type: str, external_ref: str, telegram_user_id: str
    ) -> StartResult:
        """The person who wrote a group message. Steady-state outcomes log at
        DEBUG — a chatty group would otherwise fill the log with
        `already_member`. A failure is a result: `membership_sync_failed`.

        Observed in a savepoint, for the reason :meth:`_execute_with_debit`
        gives: the error is swallowed here, so it must not leave the
        admission's transaction aborted."""
        try:
            async with conn.begin_nested():
                seen = await membership_sync.observe(
                    conn,
                    chat_type=chat_type,
                    external_ref=external_ref,
                    telegram_user_id=telegram_user_id,
                )
        except Exception:  # noqa: BLE001 — a poisoned update must not loop
            logger.exception(
                "ingress: membership sync failed; the delivery stays admitted"
            )
            return StartResult(outcome=MEMBERSHIP_SYNC_FAILED, handled=False)
        logger.log(
            logging.INFO if seen.handled else logging.DEBUG,
            "ingress: group message observed, outcome=%s",
            seen.outcome,
        )
        return seen

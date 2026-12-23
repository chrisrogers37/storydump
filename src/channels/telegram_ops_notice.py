"""The operators' Telegram message for what only an operator can act on.

A direct message from the worker's bot to each person in `OPS_USER_IDS` who
has linked Telegram, as the API's waitlist ping is (`telegram_waitlist_ping`,
which says why neither is an outbox row). `compose` hands it the read of whom
it writes to and the latch, so it needs no database. What it says, and which
causes there are, is `given_up`'s.

A cause goes out at most once per window: the latch is a `rate_counters` row
in its own scope (:data:`SCOPE`), claimed and committed before any send. The
row counts on for the rest of the window, so the next notice says how many
more came since this one, and when this one went. Nothing is claimed while no
operator has linked Telegram, so the first notice after someone links still
goes. A send that fails is one log line, and that window's notice is lost. It
never raises, it takes at most :data:`NOTICE_SECONDS`, and nothing here logs a
chat id.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from src.channels.telegram_transport import TelegramSendError
from src.services.target.given_up import GivenUp, SoFar

logger = logging.getLogger(__name__)

#: The `rate_counters` scope of the latch (`machinery.py`, `ck_rate_scope`).
SCOPE = "ops_notice"

#: The most one notice may take, its reads and its sends together: the lane
#: whose job was given up waits for it.
NOTICE_SECONDS = 10.0

#: The transport's `send_text(chat_id, text, *, reply_markup=None)`.
SendText = Callable[..., Awaitable[str]]
#: The Telegram ids of the operators who have linked Telegram.
Recipients = Callable[[], Awaitable[list[str]]]
#: Claims a key's latch for the current window: how often the key has come
#: since its last notice for the first claim, None for every later one.
Claim = Callable[[str], Awaitable[Optional[SoFar]]]


class OpsNotice:
    """One send function, the read of whom it writes to, and the latch
    (`WorkerDeps.ops_notice`)."""

    def __init__(self, send_text: SendText, recipients: Recipients, claim: Claim):
        self._send_text = send_text
        self._recipients = recipients
        self._claim = claim

    async def __call__(self, notice: GivenUp) -> None:
        """Tell each linked operator what *notice* says, unless its cause went
        out this window. Never raises."""
        try:
            await asyncio.wait_for(self._tell(notice), NOTICE_SECONDS)
        except asyncio.TimeoutError:
            logger.error("ops notice %s: NOT SENT in %s s", notice.key, NOTICE_SECONDS)

    async def _tell(self, notice: GivenUp) -> None:
        key = notice.key
        try:
            chats = await self._recipients()
            if not chats:
                logger.warning(
                    "ops notice %s: not sent, no one in OPS_USER_IDS has linked"
                    " Telegram",
                    key,
                )
                return
            so_far = await self._claim(key)
            if so_far is None:
                logger.info("ops notice %s: already sent this window", key)
                return
            text = notice.text(so_far)
        except Exception:  # noqa: BLE001 — a notice has no caller to raise to
            logger.exception(
                "ops notice %s: NOT SENT, the operators or the latch could not be read",
                key,
            )
            return
        for chat in chats:
            try:
                await self._send_text(chat, text)
            except TelegramSendError as exc:
                # Telegram's words say what to fix (`chat not found`, `bot was
                # blocked by the user`); a lost answer was retried below us.
                logger.error("ops notice %s: not sent to one operator: %s", key, exc)
            except Exception:  # noqa: BLE001 — the next operator still gets theirs
                logger.exception(
                    "ops notice %s: failed, NO MESSAGE WAS SENT to one operator", key
                )

"""The Telegram join path: a message in a BOUND group from a
Telegram user whose identity is linked makes that user a workspace member.

Message-driven, because the Bot API has no "list the members" for a group:
the door sees people as they write. Under Telegram's default privacy mode the
bot gets no more of that than commands, replies to its own messages and
mentions, so the runbook names the precondition (privacy mode off, or the bot a
group admin). It gets every service notice in either mode, and those join
nobody. The write is the
`fn_group_member_seen` door — `svc_ingress` has no grant on
`workspace_members` and needs none; the door sets the actor GUCs and never
downgrades. Leaving a group removes nothing: an admin removes membership
explicitly.

Every outcome is named and none is answered in the chat: this is not a
`/start`, and a bot that greeted every first message would be noise.
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import text

from src.services.target import bindings, identity, readers
from src.services.target.start_router import StartResult, sent_as_a_chat

logger = logging.getLogger(__name__)

PROVIDER = identity.PROVIDER_TELEGRAM
GROUP_CHAT_TYPES = bindings.GROUP_CHAT_TYPES


#: The Bot API's `Message` fields that carry something a person sent. A message
#: with none of them is a service notice (somebody was added, a pin, a new title),
#: which Telegram sends from whoever caused it and nobody wrote. Named by what
#: counts, so a kind of notice Telegram adds makes nobody a member.
CONTENT_FIELDS = frozenset(
    {
        "text",
        "rich_message",
        "animation",
        "audio",
        "document",
        "live_photo",
        "paid_media",
        "photo",
        "sticker",
        "story",
        "video",
        "video_note",
        "voice",
        "widget",
        "checklist",
        "contact",
        "dice",
        "game",
        "poll",
        "venue",
        "location",
    }
)


def group_message_of(update: dict) -> Optional[tuple[str, str, str]]:
    """`(chat_type, external_ref, telegram_user_id)` of the person who wrote a
    group message, or None: for a DM, a channel post, an edit, a service notice
    (none of :data:`CONTENT_FIELDS`), a message with no sender, one whose sender
    is a stand-in (`sent_as_a_chat`: an anonymous admin's, a channel's, an
    automatic forward's), and a bot's, which cannot link an identity."""
    message = update.get("message")
    if not isinstance(message, dict) or sent_as_a_chat(message):
        return None
    if CONTENT_FIELDS.isdisjoint(message):
        return None
    chat = message.get("chat") or {}
    person = message.get("from") or {}
    if chat.get("type") not in GROUP_CHAT_TYPES or chat.get("id") is None:
        return None
    if person.get("id") is None or person.get("is_bot"):
        return None
    return str(chat["type"]), str(chat["id"]), str(person["id"])


async def observe(
    conn, *, chat_type: str, external_ref: str, telegram_user_id: str
) -> StartResult:
    """One person seen writing in one group. Idempotent."""
    user_id = await identity.user_for_identity(
        conn, provider=PROVIDER, external_id=telegram_user_id
    )
    if user_id is None:
        return StartResult(outcome="unknown_identity", handled=False)
    # A disabled account keeps its memberships (`identity_and_tenancy.py`) but is minted no new
    # ones. `users` is user-plane and readable here; the door holds no grant
    # on it, so this is the caller's refusal.
    state = await readers.row(conn, "SELECT state FROM users WHERE id = :u", u=user_id)
    if state is None or state["state"] != "active":
        return StartResult(outcome="user_inactive", handled=False)
    try:
        channel = bindings.channel_for_chat_type(chat_type)
    except bindings.BindingRefused as exc:
        return StartResult(outcome=exc.reason, handled=False)
    row = (
        await conn.execute(
            text(
                "SELECT o_workspace_id, o_outcome"
                "  FROM fn_group_member_seen(:ch, :ref, CAST(:u AS uuid))"
            ),
            {"ch": channel, "ref": external_ref, "u": user_id},
        )
    ).first()
    outcome = row[1] if row is not None else "unbound_chat"
    if outcome == "joined":
        logger.info(
            "membership sync: user %s joined workspace %s via chat %s",
            user_id,
            row[0],
            external_ref,
        )
    return StartResult(outcome=outcome, handled=outcome == "joined")

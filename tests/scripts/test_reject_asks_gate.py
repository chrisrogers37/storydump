"""Reject on a card asks first, and can be taken back there: the whole path a
person sees, on the real schema.

A tap goes through the dispatcher as `svc_ingress` and the route's answer; the
cards' edits go through the outbox's own sender as `svc_worker`; both speak
through the real transport to `Chat`, a Telegram that keeps its messages. So a
test taps the buttons that are on a message and reads the words that are on it
afterwards, in both of the workspace's groups.

What is pinned here: a tap on Reject writes nothing, on a card that was out
before the question existed too; the question says what is true of this story
and this workspace; every way a question can end is one clear end, and none
rejects by accident; and Allow again does what the Library's button does, with
the cards saying so whichever of the two was used.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.api.routes import webhooks
from src.channels.telegram_transport import TelegramTransport
from src.services.target import commands, prompts, unit_of_work
from src.services.target.commands import Command
from src.services.target.outbox import OutboxPoller
from src.services.target.telegram_dispatch import TelegramDispatcher
from src.services.target.unit_of_work import asyncpg_url
from tests.scripts import test_w4_tap_gate as w4
from tests.scripts.conftest import in_tenant, reap_as_worker

pytestmark = [pytest.mark.integration, pytest.mark.slow]

#: One workspace, its owner linked to Telegram as "Ada", two bound groups.
world = w4.world

ADA, BEN = w4.TAPPER_TG_ID, "7008"
CHATS = {"a": w4.CHAT_A, "b": w4.CHAT_B}

REJECT = "🚫 Reject"
YES = "🚫 Yes, reject"
BACK = "‹ Back"
SKIP_45 = "⏭️ Skip for 45 days"
ALLOW = "↩️ Allow again"
WAITING = [
    ["🚀 Post now", "✅ Posted myself"],
    ["⏭️ Skip", REJECT],
    ["📱 Open Instagram", "⚙️ Configure"],
]
ASKING = [[YES], [BACK], [SKIP_45]]
QUESTION = (
    "Reject this photo? It won't come back by itself, for any account in this"
    " workspace. Skip lets it come back after 45 days."
)
OUT = "It stays out until someone allows it again."
ALLOWED = "It can be picked again. This Story stays rejected."


@pytest.fixture(scope="module")
def ben(world):
    """A second member of the workspace, linked to Telegram as "Ben"."""
    ((user,),) = w4._write(
        world, "INSERT INTO users DEFAULT VALUES RETURNING id::text", fetch=True
    )
    w4._write(
        world,
        "INSERT INTO workspace_members (workspace_id, user_id, role)"
        " VALUES (%s, %s, 'member')",
        (world["ws"], user),
    )
    w4._write(
        world,
        "INSERT INTO user_identities"
        " (user_id, provider, external_id, display_name, verified_at)"
        " VALUES (%s, 'telegram', %s, 'Ben', now())",
        (user, BEN),
    )
    return user


class Chat:
    """Telegram, as far as a card needs it: it keeps each message's words and
    buttons, takes the bot's edits, and hands a tap the message as it stands."""

    def __init__(self, world):
        self.world = world
        self.messages: dict[tuple[str, str], dict] = {}
        self.toasts: list[str] = []
        self.calls: list[str] = []
        self.transport = TelegramTransport(
            "1:test", client=httpx.AsyncClient(transport=httpx.MockTransport(self._api))
        )

    def _api(self, request) -> httpx.Response:
        method = str(request.url).rsplit("/", 1)[1]
        body = json.loads(request.content)
        self.calls.append(method)
        if method == "answerCallbackQuery":
            self.toasts.append(body["text"])
            return httpx.Response(200, json={"ok": True, "result": True})
        message = self.messages[(body["chat_id"], str(body["message_id"]))]
        field = {"editMessageText": "text", "editMessageCaption": "caption"}.get(method)
        if field:
            assert field in message, f"{method} on a message without a {field}"
            message[field] = body[field]
        message["reply_markup"] = body["reply_markup"]
        return httpx.Response(200, json={"ok": True, "result": True})

    def show(self, story, *, photo=False):
        """The story's card in both groups, as the ledger says it was sent."""
        for name, chat in CHATS.items():
            ref = story["cards"][name]
            self.messages[(chat, ref)] = {
                "caption" if photo else "text": story["header"],
                "reply_markup": prompts.card_keyboard(
                    story["id"], state="awaiting_approval", api_publishing_enabled=True
                ),
            }

    def message(self, story, group="a") -> dict:
        return self.messages[(CHATS[group], story["cards"][group])]

    def words(self, story, group="a") -> str:
        message = self.message(story, group)
        words = message.get("caption") or message["text"]
        assert words.startswith(story["header"]), "the card is still this story's"
        return words[len(story["header"]) :].strip("\n")

    def buttons(self, story, group="a") -> list[list[str]]:
        keyboard = self.message(story, group)["reply_markup"]["inline_keyboard"]
        return [[b["text"] for b in row] for row in keyboard]

    def tap_on(self, story, label, *, who=ADA, group="a") -> dict:
        """The update a tap on the button *label* makes, now."""
        message = self.message(story, group)
        (data,) = (
            b["callback_data"]
            for row in message["reply_markup"]["inline_keyboard"]
            for b in row
            if b["text"] == label
        )
        return {
            "update_id": uuid.uuid4().int % 1_000_000_000,
            "callback_query": {
                "id": f"q-{uuid.uuid4().hex[:8]}",
                "from": {"id": int(who)},
                "data": data,
                "message": {
                    "message_id": int(story["cards"][group]),
                    "date": 1,
                    "chat": {"id": int(CHATS[group]), "type": "supergroup"},
                    **json.loads(json.dumps(message)),
                },
            },
        }

    async def decide(self, update):
        """The tap's transaction, without the route's answer: what a person who
        is a moment behind has not seen yet."""
        engine = create_async_engine(
            asyncpg_url(self.world["ingress"]), poolclass=NullPool
        )
        try:
            async with engine.connect() as conn:
                result = await TelegramDispatcher()(conn, update)
                await conn.commit()
            return result
        finally:
            await engine.dispose()

    async def answer(self, update, result):
        """What the route sends once the tap is committed."""
        await webhooks._answer_tap(
            webhooks.IngressRuntime(
                connect=None,
                dispatch=None,
                answer_callback=self.transport.answer_callback,
                edit=self.transport.edit,
            ),
            update,
            result,
            None,
        )
        return result

    async def tap(self, story, label, **kw):
        update = self.tap_on(story, label, **kw)
        return await self.answer(update, await self.decide(update))

    async def deliver(self):
        """The sender, until neither group has anything left to go out."""
        engine = create_async_engine(
            asyncpg_url(self.world["worker"]), poolclass=NullPool
        )
        try:
            for name, binding in self.world["bindings"].items():
                poller = OutboxPoller(
                    unit_of_work.poller_session_factory(engine, self.world["ws"]),
                    binding_id=binding,
                    transport=self.transport.for_chat(CHATS[name]),
                    clock=lambda: datetime.now(timezone.utc),
                    interval_seconds=0,
                    chat_limit=10_000,
                    chat_window_seconds=60,
                    global_limit=10_000,
                    global_window_seconds=1,
                )
                while await poller.tick() is not None:
                    pass
                assert poller.consecutive_failures == 0
        finally:
            await engine.dispose()


@pytest.fixture
async def chat(world):
    chat = Chat(world)
    yield chat
    await chat.transport.aclose()


def _story(world, chat, *, photo=False, media=None, kind="image", **columns):
    """A story that waits, on an item of its own unless *media* names one, with
    its card out in both groups. *columns* are the story's own."""
    story = w4._intent(world, f"ask-{uuid.uuid4().hex[:8]}", origin="planned")
    if media:
        w4._write(
            world,
            "UPDATE post_intents SET media_item_id = %s WHERE id = %s",
            (media, story["id"]),
        )
        story["media"] = media
    if kind != "image":
        w4._write(
            world,
            "UPDATE media_items SET media_kind = %s WHERE id = %s",
            (kind, story["media"]),
        )
    for column, value in columns.items():
        w4._write(
            world,
            f"UPDATE post_intents SET {column} = %s WHERE id = %s",
            (value, story["id"]),
        )
    ((payload,),) = w4._write(
        world,
        "UPDATE channel_outbox SET payload = payload || CAST(%s AS jsonb)"
        " WHERE intent_id = %s AND external_message_ref = %s RETURNING payload",
        (
            json.dumps({"sent_as": "media" if photo else "text"}),
            story["id"],
            story["cards"]["a"],
        ),
        fetch=True,
    )
    if photo:
        w4._write(
            world,
            "UPDATE channel_outbox SET payload = payload || %s WHERE intent_id = %s",
            (json.dumps({"sent_as": "media"}), story["id"]),
        )
    story["header"] = payload["text"]
    chat.show(story, photo=photo)
    return story


def _ledger(world, story) -> dict:
    """Everything a decision could have written about the story and its item."""
    ((state, repeats),) = w4._write(
        world,
        "SELECT state, repeat_unit IS NOT NULL FROM post_intents WHERE id = %s",
        (story["id"],),
        fetch=True,
    )
    return {
        "state": state,
        "repeats": repeats,
        "moves": w4._audit(world, story["id"]),
        "locks": w4._write(
            world,
            "SELECT kind, expires_at IS NULL OR expires_at > now() FROM post_locks"
            " WHERE media_item_id = %s ORDER BY kind",
            (story["media"],),
            fetch=True,
        ),
        "outbox": w4._write(
            world,
            "SELECT kind, state, payload FROM channel_outbox WHERE intent_id = %s"
            " ORDER BY created_at, id",
            (story["id"],),
            fetch=True,
        ),
        "item": w4._write(
            world,
            "SELECT actor_user_id::text, channel, from_state = to_state, detail"
            "  FROM audit_events WHERE entity_kind = 'media_item' AND entity_id = %s"
            " ORDER BY id",
            (story["media"],),
            fetch=True,
        ),
    }


def _remove_item(world, story):
    w4._write(
        world,
        "UPDATE media_items SET state = 'removed' WHERE id = %s",
        (story["media"],),
    )


async def _as_the_web(world, user, kind, **args):
    """A command as a button on the web runs it."""
    return await in_tenant(
        world["ingress"],
        world["ws"],
        user,
        lambda session: commands.execute(
            session,
            Command(
                kind=kind,
                workspace_id=world["ws"],
                actor_user_id=user,
                channel="web",
                args=args,
            ),
        ),
    )


async def _rejected(world, chat, story, *, who=ADA):
    await chat.tap(story, REJECT, who=who)
    result = await chat.tap(story, YES, who=who)
    await chat.deliver()
    return result


class TestATapOnRejectDecidesNothing:
    @pytest.mark.parametrize("photo", [False, True], ids=["text card", "photo"])
    async def test_it_asks_in_the_card_and_writes_nothing(self, world, chat, photo):
        story = _story(world, chat, photo=photo)
        before = _ledger(world, story)

        await chat.tap(story, REJECT)

        assert chat.words(story) == QUESTION
        assert chat.buttons(story) == ASKING
        assert chat.toasts == [""], "the card says it, to everybody in the group"
        assert _ledger(world, story) == before
        assert before["state"] == "awaiting_approval" and before["locks"] == []
        assert chat.buttons(story, "b") == WAITING, "the other group is not asked"

    async def test_so_does_a_card_that_was_out_before_the_question_was(
        self, world, chat
    ):
        """An old card's button says `v1:reject:<story>`, and so does today's:
        nothing in a chat rejects in one tap."""
        story = _story(world, chat)
        update = chat.tap_on(story, REJECT)
        assert update["callback_query"]["data"] == f"v1:reject:{story['id']}"
        before = _ledger(world, story)
        assert (await chat.decide(update)).outcome == "asked"
        assert _ledger(world, story) == before

    async def test_a_message_telegram_no_longer_shows_can_be_asked_too(
        self, world, chat
    ):
        """A tap on an old message arrives without its words and buttons. The
        ledger knows the message, and what is on it."""
        story = _story(world, chat, photo=True)
        update = chat.tap_on(story, REJECT)
        kept = ("message_id", "chat")
        message = update["callback_query"]["message"]
        update["callback_query"]["message"] = {
            **{k: message[k] for k in kept},
            "date": 0,
        }
        await chat.answer(update, await chat.decide(update))
        assert chat.words(story) == QUESTION and chat.buttons(story) == ASKING

    async def test_a_card_whose_picture_never_arrived_keeps_its_words(
        self, world, chat
    ):
        """It stays a text, and only the text names the file: the caption its
        picture would have had is still in the ledger."""
        story = _story(world, chat)
        w4._write(
            world,
            "UPDATE channel_outbox SET payload = payload || %s"
            " WHERE intent_id = %s AND kind = 'approval_prompt'",
            (json.dumps({"caption": "📸 @somebody"}), story["id"]),
        )
        await chat.tap(story, REJECT)
        assert chat.words(story) == QUESTION
        await chat.tap(story, BACK)
        assert chat.words(story) == "" and chat.buttons(story) == WAITING

    async def test_back_leaves_the_card_as_it_was(self, world, chat, ben):
        story = _story(world, chat, photo=True)
        before = _ledger(world, story)
        await chat.tap(story, REJECT)
        await chat.tap(story, BACK, who=BEN)
        assert chat.words(story) == "" and chat.buttons(story) == WAITING
        assert _ledger(world, story) == before

    async def test_only_a_member_can_put_the_question_on_a_card(self, world, chat):
        story = _story(world, chat)
        await chat.tap(story, REJECT, who=w4.STRANGER_TG_ID)
        assert chat.buttons(story) == WAITING


class TestTheQuestionIsTrueOfThisStory:
    @pytest.mark.parametrize("days, words", [(1, "1 day"), (10, "10 days")])
    async def test_the_days_are_the_workspaces_setting(self, world, chat, days, words):
        story = _story(world, chat)
        setting = "UPDATE workspaces SET skip_ttl_days = %s WHERE id = %s"
        w4._write(world, setting, (days, world["ws"]))
        try:
            await chat.tap(story, REJECT)
            assert chat.words(story).endswith(f"Skip lets it come back after {words}.")
            assert chat.buttons(story)[-1] == [f"⏭️ Skip for {words}"]
            await chat.tap(story, f"⏭️ Skip for {words}")
        finally:
            w4._write(world, setting, (None, world["ws"]))
        ((end,),) = w4._write(
            world,
            "SELECT round(extract(epoch FROM expires_at - now()) / 86400) FROM post_locks"
            " WHERE media_item_id = %s AND kind = 'skip'",
            (story["media"],),
            fetch=True,
        )
        assert int(end) == days, "the button does what it says"

    async def test_a_video_is_called_one(self, world, chat):
        story = _story(world, chat, kind="video")
        await chat.tap(story, REJECT)
        assert chat.words(story).startswith("Reject this video? ")

    async def _series(self, world, chat):
        story = _story(world, chat)
        w4._write(
            world,
            "UPDATE post_intents SET repeat_unit = 'day', repeat_every = 7,"
            " repeat_at = '09:00' WHERE id = %s",
            (story["id"],),
        )
        await chat.tap(story, REJECT)
        assert "Its series ends too, and Allow again doesn't start it again." in (
            chat.words(story)
        )
        assert chat.words(story).endswith("only this Story, and the series goes on.")
        return story

    def _next(self, world, story):
        return w4._write(
            world,
            "SELECT state FROM post_intents WHERE media_item_id = %s AND id <> %s",
            (story["media"], story["id"]),
            fetch=True,
        )

    async def test_reject_ends_a_series_and_allow_again_does_not_start_it(
        self, world, chat
    ):
        story = await self._series(world, chat)
        await chat.tap(story, YES)
        await chat.deliver()
        first, below = chat.words(story).split("\n")
        assert first.endswith(" · the series ended") and below == OUT
        await chat.tap(story, ALLOW)
        await chat.deliver()
        assert self._next(world, story) == []
        assert _ledger(world, story)["state"] == "rejected"
        assert " · the series ended\n" in chat.words(story), "and the card says so"

    async def test_skip_leaves_out_this_one_and_the_series_goes_on(self, world, chat):
        story = await self._series(world, chat)
        await chat.tap(story, "⏭️ Skip this one")
        assert chat.toasts[-1] == "⏭️ Skipped this one"
        assert self._next(world, story) == [("scheduled",)]


class TestYesRejects:
    async def test_every_card_says_what_holds_now_and_offers_the_way_back(
        self, world, chat
    ):
        story = _story(world, chat, photo=True)
        assert (await _rejected(world, chat, story)).outcome == "executed"
        assert chat.toasts[-1] == "🚫 Rejected"
        ledger = _ledger(world, story)
        assert ledger["state"] == "rejected" and ledger["locks"] == [("reject", True)]
        assert ledger["moves"] == [("rejected", "user", world["user"], "telegram")]
        for group in CHATS:
            line, below = chat.words(story, group).split("\n")
            assert line.startswith("🚫 Rejected by Ada · ")
            assert below == OUT
            assert chat.buttons(story, group) == [[ALLOW]]

    async def test_a_reject_on_the_web_leaves_the_cards_the_same(self, world, chat):
        story = _story(world, chat)
        await _as_the_web(world, world["user"], "reject", intent_id=story["id"])
        await chat.deliver()
        assert chat.words(story).endswith(f"\n{OUT}")
        assert chat.buttons(story) == [[ALLOW]]


class TestAllowAgain:
    async def test_it_does_what_the_librarys_button_does_and_no_more(
        self, world, chat, ben
    ):
        """The two leave the same behind, on the ledger and on every card."""
        left = []
        for on_the_card in (True, False):
            story = _story(world, chat)
            await _rejected(world, chat, story)
            line = chat.words(story).split("\n")[0]
            if on_the_card:
                await chat.tap(story, ALLOW, who=BEN, group="b")
                assert chat.toasts[-1] == "↩️ Allowed again"
            else:
                await _as_the_web(
                    world, ben, "allow_item", media_item_id=story["media"]
                )
            await chat.deliver()
            for group in CHATS:
                rejected, allowed, then = chat.words(story, group).split("\n")
                assert rejected == line, "who rejected it stays on the card"
                assert allowed.startswith("↩️ Allowed again by Ben · ")
                assert then == ALLOWED
                assert chat.buttons(story, group) == []
            ledger = _ledger(world, story)
            ((actor, channel, same_state, detail),) = ledger["item"]
            assert (actor, channel) == (ben, "telegram" if on_the_card else "web")
            assert same_state and detail == {"v": 1, "event": "allowed_again"}
            left.append((ledger["state"], len(ledger["moves"]), ledger["locks"]))
        assert left[0] == left[1] == ("rejected", 1, [("reject", False)])

    async def test_an_item_something_else_keeps_out_is_not_called_free(
        self, world, chat
    ):
        story = _story(world, chat)
        await _rejected(world, chat, story)
        w4._write(
            world,
            "INSERT INTO post_locks (workspace_id, media_item_id, kind, expires_at)"
            " VALUES (%s, %s, 'skip', now() + interval '3 days')",
            (world["ws"], story["media"]),
        )
        await chat.tap(story, ALLOW)
        await chat.deliver()
        assert chat.words(story).endswith(
            "\nSomething else still keeps it out, such as a Skip."
            " This Story stays rejected."
        )

    async def test_every_story_of_the_item_that_was_rejected_says_so(self, world, chat):
        """Two stories of one item, both rejected: one Reject locks the item,
        and taking it back is true of both cards."""
        first = _story(world, chat)
        await _rejected(world, chat, first)
        second = _story(world, chat, media=first["media"])
        await _rejected(world, chat, second)
        await chat.tap(second, ALLOW)
        await chat.deliver()
        for story in (first, second):
            assert chat.words(story).endswith(f"\n{ALLOWED}")
            assert chat.buttons(story) == []

    async def test_an_earlier_reject_that_was_taken_back_is_left_alone(
        self, world, chat, ben
    ):
        first = _story(world, chat)
        await _rejected(world, chat, first)
        await chat.tap(first, ALLOW)
        await chat.deliver()
        told = chat.words(first)
        second = _story(world, chat, media=first["media"])
        await _rejected(world, chat, second)
        await chat.tap(second, ALLOW, who=BEN)
        await chat.deliver()
        assert "Allowed again by Ben" in chat.words(second)
        assert chat.words(first) == told and "Allowed again by Ada" in told

    async def test_another_workspaces_reject_is_out_of_reach(self, world, chat):
        """The button carries a story, and a story of another workspace is not
        found from this one's group."""
        story = _story(world, chat)
        await _rejected(world, chat, story)
        update = chat.tap_on(story, ALLOW)
        update["callback_query"]["data"] = f"v1:allow:{uuid.uuid4()}"
        result = await chat.decide(update)
        assert result.outcome == "not_found" and result.edit_text is None


class TestEachQuestionHasOneEnd:
    async def test_a_double_tap_on_reject_only_asks(self, world, chat):
        """The second tap left the phone before the question arrived."""
        story = _story(world, chat)
        before = _ledger(world, story)
        first, second = chat.tap_on(story, REJECT), chat.tap_on(story, REJECT)
        await chat.answer(first, await chat.decide(first))
        await chat.answer(second, await chat.decide(second))
        assert chat.buttons(story) == ASKING
        assert _ledger(world, story) == before

    async def test_a_double_tap_on_yes_rejects_once(self, world, chat):
        story = _story(world, chat)
        await chat.tap(story, REJECT)
        first, second = chat.tap_on(story, YES), chat.tap_on(story, YES)
        assert (await chat.decide(first)).outcome == "executed"
        result = await chat.decide(second)
        assert result.outcome == "answered"
        assert result.answer_text.startswith("Already: 🚫 Rejected by Ada · ")
        await chat.answer(second, result)
        await chat.deliver()
        assert len(_ledger(world, story)["moves"]) == 1
        assert chat.buttons(story) == [[ALLOW]]

    @pytest.mark.parametrize(
        "other, state",
        [("✅ Posted myself", "posted"), ("⏭️ Skip", "skipped"), (YES, "rejected")],
    )
    async def test_two_people_at_once_get_one_decision(
        self, world, chat, ben, other, state
    ):
        """Ada is asked in one group while Ben decides in the other, and both
        taps are on their way at the same time."""
        story = _story(world, chat)
        await chat.tap(story, REJECT)
        if other == YES:
            await chat.tap(story, REJECT, who=BEN, group="b")
        ada = chat.tap_on(story, YES)
        ben_ = chat.tap_on(story, other, who=BEN, group="b")
        results = await asyncio.gather(chat.decide(ada), chat.decide(ben_))
        await chat.answer(ada, results[0])
        await chat.answer(ben_, results[1])
        await chat.deliver()
        assert sorted(r.outcome for r in results) == ["answered", "executed"]
        ledger = _ledger(world, story)
        assert len(ledger["moves"]) == 1
        assert ledger["state"] in ("rejected", state)
        assert (("reject", True) in ledger["locks"]) == (ledger["state"] == "rejected")
        assert chat.words(story) == chat.words(story, "b") != ""
        assert YES not in sum(chat.buttons(story) + chat.buttons(story, "b"), [])

    async def test_yes_after_somebody_posted_it_rejects_nothing(self, world, chat, ben):
        story = _story(world, chat)
        await chat.tap(story, REJECT)
        yes = chat.tap_on(story, YES)
        await chat.tap(story, "✅ Posted myself", who=BEN, group="b")
        await chat.deliver()
        assert chat.words(story).startswith("✅ Posted by Ben"), "the question is gone"
        result = await chat.answer(yes, await chat.decide(yes))
        assert result.outcome == "answered"
        assert chat.toasts[-1].startswith("Already: ✅ Posted by Ben · ")
        ledger = _ledger(world, story)
        assert ledger["state"] == "posted"
        assert "reject" not in [kind for kind, _ in ledger["locks"]]

    async def test_a_question_that_lands_after_the_decision_goes_on_touch(
        self, world, chat, ben
    ):
        """The route's edit is not paced, so a slow one can land on a card the
        sender has already settled. The next tap puts the card right."""
        story = _story(world, chat)
        late = chat.tap_on(story, REJECT)
        asked = await chat.decide(late)
        await chat.tap(story, "✅ Posted myself", who=BEN, group="b")
        await chat.deliver()
        await chat.answer(late, asked)
        assert chat.words(story) == QUESTION, "the case this test is about"
        for label in (YES, BACK, SKIP_45):
            await chat.answer(late, asked)
            await chat.tap(story, label)
            assert chat.toasts[-1].startswith("Already: ✅ Posted by Ben · "), label
            await chat.deliver()
            assert chat.words(story).startswith("✅ Posted by Ben · "), label
            assert chat.buttons(story) == [["⚙️ Configure"]], label
        assert _ledger(world, story)["state"] == "posted"

    async def test_nobody_answers_and_the_story_expires(self, world, chat):
        story = _story(world, chat)
        await chat.tap(story, REJECT)
        yes = chat.tap_on(story, YES)
        w4._write(
            world,
            "UPDATE post_intents SET entered_state_at = now() - interval '2 days'"
            " WHERE id = %s",
            (story["id"],),
        )
        await reap_as_worker(world["stream"])
        await chat.deliver()
        assert chat.words(story).startswith("⌛ Expired — slot passed")
        assert "Reject this" not in chat.words(story)
        result = await chat.answer(yes, await chat.decide(yes))
        assert result.outcome == "answered"
        ledger = _ledger(world, story)
        assert ledger["state"] == "expired" and ledger["locks"] == []

    async def test_a_story_that_is_being_cancelled_is_not_rejected(self, world, chat):
        story = _story(world, chat)
        await chat.tap(story, REJECT)
        w4._write(
            world,
            "UPDATE post_intents SET cancel_requested = true WHERE id = %s",
            (story["id"],),
        )
        await chat.tap(story, YES)
        assert chat.toasts[-1] == "This card is being cancelled."
        ledger = _ledger(world, story)
        assert ledger["state"] == "awaiting_approval" and ledger["locks"] == []

    async def test_a_removed_items_card_is_not_asked_and_loses_its_buttons(
        self, world, chat
    ):
        story = _story(world, chat)
        _remove_item(world, story)
        await chat.tap(story, REJECT)
        assert chat.toasts[-1] == "This item can't post again."
        assert chat.buttons(story) == [] and chat.words(story) == ""
        assert _ledger(world, story)["state"] == "awaiting_approval"

    async def test_an_item_removed_after_the_reject_has_no_way_back(self, world, chat):
        """The Library refuses it too, and the card stops promising one."""
        story = _story(world, chat)
        await _rejected(world, chat, story)
        _remove_item(world, story)
        await chat.tap(story, ALLOW)
        assert chat.toasts[-1] == "This item can't post again."
        await chat.deliver()
        assert chat.buttons(story) == [] == chat.buttons(story, "b")
        assert chat.words(story).startswith("🚫 Rejected by Ada · ")
        assert "allows it again" not in chat.words(story)
        ledger = _ledger(world, story)
        assert ledger["locks"] == [("reject", True)] and ledger["item"] == []

    async def test_two_people_allow_it_again_and_it_is_recorded_once(
        self, world, chat, ben
    ):
        story = _story(world, chat)
        await _rejected(world, chat, story)
        ada = chat.tap_on(story, ALLOW)
        ben_ = chat.tap_on(story, ALLOW, who=BEN, group="b")
        results = await asyncio.gather(chat.decide(ada), chat.decide(ben_))
        assert sorted(r.answer_text for r in results) == [
            "Already allowed again.",
            "↩️ Allowed again",
        ]
        assert len(_ledger(world, story)["item"]) == 1

    async def test_a_tap_that_comes_after_the_library_allowed_it(
        self, world, chat, ben
    ):
        """The card's edit is still on its way."""
        story = _story(world, chat)
        await _rejected(world, chat, story)
        await _as_the_web(world, ben, "allow_item", media_item_id=story["media"])
        await chat.tap(story, ALLOW)
        assert chat.toasts[-1] == "Already allowed again."
        await chat.deliver()
        assert "↩️ Allowed again by Ben · " in chat.words(story)
        assert chat.words(story).endswith(f"\n{ALLOWED}")
        assert chat.buttons(story) == []
        assert len(_ledger(world, story)["item"]) == 1

    @pytest.mark.parametrize(
        "missed",
        ["UPDATE channel_outbox SET state = 'failed'", "DELETE FROM channel_outbox"],
        ids=["its edit failed", "it got none"],
    )
    async def test_a_card_that_missed_the_allowing_is_put_right_on_touch(
        self, world, chat, ben, missed
    ):
        story = _story(world, chat)
        await _rejected(world, chat, story)
        await _as_the_web(world, ben, "allow_item", media_item_id=story["media"])
        w4._write(
            world,
            f"{missed} WHERE intent_id = %s AND kind = 'prompt_supersede'"
            " AND state = 'pending'",
            (story["id"],),
        )
        await chat.deliver()
        assert chat.buttons(story) == [[ALLOW]], "it still offers the way back"

        await chat.tap(story, ALLOW)
        await chat.deliver()
        assert chat.toasts[-1] == "Already allowed again."
        assert "↩️ Allowed again by Ben · " in chat.words(story)
        assert chat.buttons(story) == []
        assert len(_ledger(world, story)["item"]) == 1

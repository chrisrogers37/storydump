"""Telegram identity linking — `identity_link`'s handler.

Two steps: opening the link only ASKS (whose it is, Confirm and Cancel);
only a Confirm by the same Telegram user, on a live state, links.

`link_identity`'s two refusals are the load-bearing part: they are opposite
facts (`uq_identity_per_provider` vs `uq_user_provider`) that a boolean cannot
tell apart, and silently replacing either would unlink an account by tap.
"""

from __future__ import annotations

import pytest

from src.services.target import callback_tokens, identity, identity_link
from src.services.target.start_router import REFUSAL as StartRouter_REFUSAL
from src.services.target.start_router import StartContext, StartRouter


class _Rowcount:
    """What a real executor returns from an UPDATE: something with a count."""

    def __init__(self, rowcount: int):
        self.rowcount = rowcount


STATE = "STATE1"


def ctx(payload=STATE, uid="4242", name="ada", chat_id=None, chat_type="private"):
    return StartContext(
        payload=payload,
        telegram_user_id=uid,
        # In a private chat the chat id IS the user id.
        chat_id=uid if chat_id is None else chat_id,
        chat_type=chat_type,
        display_name=name,
    )


def link_tap(action=callback_tokens.LINK_CONFIRM, state=STATE, offered_to="4242"):
    return callback_tokens.LinkTap(
        action=action, state=state, telegram_user_id=offered_to
    )


class _Fake:
    """A scripted `oauth_states` (one live row, CAS-consumed exactly as the
    real one is) and a recording `link_identity`."""

    def __init__(self):
        self.live = {STATE: {"user_id": "user-1"}}
        self.consumed: list[tuple[str, dict]] = []
        self.peeked: list[dict] = []
        self.link = True
        self.linked: list[dict] = []
        self.account = {"primary_email": "ada.lovelace@example.com"}
        self.account_reads: list[str] = []


@pytest.fixture()
def patched(monkeypatch):
    f = _Fake()

    async def peek(conn, **kw):
        f.peeked.append(kw)
        if kw["state"] not in f.live:
            raise identity_link.oauth_states.OAuthStateRefused("unknown state")
        return f.live[kw["state"]]

    async def consume(conn, **kw):
        row = f.live.pop(kw["state"], None)  # one-shot, like the CAS
        if row is None:
            raise identity_link.oauth_states.OAuthStateRefused("consumed or unknown")
        f.consumed.append((kw["state"], kw))
        return row

    async def link(conn, **kw):
        f.linked.append(kw)
        if isinstance(f.link, Exception):
            raise f.link
        return f.link

    async def row(conn, sql, **params):
        f.account_reads.append(sql)
        return f.account

    monkeypatch.setattr(identity_link.oauth_states, "peek_live_state", peek)
    monkeypatch.setattr(identity_link.oauth_states, "consume_state", consume)
    monkeypatch.setattr(identity_link.identity, "link_identity", link)
    monkeypatch.setattr(identity_link.readers, "row", row)
    return f


async def tapped(action=callback_tokens.LINK_CONFIRM, *, by="4242", **kw):
    """A tap on the prompt, in the private chat of *by*."""
    return await identity_link.handle_tap(
        None,
        link_tap(action, **kw),
        from_user_id=by,
        chat_ref=by,
        chat_type="private",
        display_name="ada",
    )


class TestOpeningTheLinkOnlyAsks:
    """Opening the link names the account it belongs to and links nothing."""

    @pytest.mark.asyncio
    async def test_opening_the_link_shows_a_confirmation_and_links_nothing(
        self, patched
    ):
        r = await identity_link.handle_link(None, ctx())
        assert (r.outcome, r.handled) == ("confirmation_offered", True)
        assert r.reply == (
            "This link belongs to the Storydump account ada.lovelace@example.com.\n\n"
            "Confirm only if this is your own Storydump account. It will then be able"
            " to join the workspaces of the groups you write in.\n\n"
            "If someone sent you this link, tap Cancel."
        )
        assert patched.linked == [], "opening the link linked an identity"
        assert patched.consumed == [], "opening the link spent the state"
        assert STATE in patched.live

    @pytest.mark.asyncio
    async def test_the_prompt_carries_confirm_and_cancel_for_this_state_and_user(
        self, patched
    ):
        r = await identity_link.handle_link(None, ctx())
        (row,) = r.reply_markup["inline_keyboard"]
        taps = [callback_tokens.parse_link(b["callback_data"]) for b in row]
        assert [t.action for t in taps] == ["linkok", "linkno"]
        assert {(t.state, t.telegram_user_id) for t in taps} == {(STATE, "4242")}
        assert [b["text"] for b in row] == [
            identity_link.CONFIRM_LABEL,
            identity_link.CANCEL_LABEL,
        ]

    @pytest.mark.asyncio
    async def test_an_account_without_a_confirmed_address_is_named_so(self, patched):
        patched.account = None
        r = await identity_link.handle_link(None, ctx())
        assert r.reply.startswith(
            "This link belongs to an account without a confirmed address.\n"
        )
        assert (await tapped()).edit_text == (
            "✅ This Telegram account is now linked to an account without a"
            " confirmed address."
        )

    @pytest.mark.asyncio
    async def test_the_account_is_read_by_its_confirmed_address_alone(self, patched):
        await identity_link.handle_link(None, ctx())
        (sql,) = patched.account_reads
        assert sql.endswith(identity.EMAIL_CONFIRMED_SQL)
        assert "display_name" not in sql

    @pytest.mark.asyncio
    async def test_the_state_is_peeked_pinned_to_purpose_AND_provider(self, patched):
        """Disjointness is enforced at the lookup, not by the prefix alone —
        an `inv-` token reaching here must not read as a link state."""
        await identity_link.handle_link(None, ctx())
        assert patched.peeked[0]["expected_purpose"] == "link"
        assert patched.peeked[0]["expected_provider"] == "telegram"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "context",
        [
            ctx(chat_id="-100777", chat_type="supergroup"),
            ctx(chat_id="-5", chat_type="group"),
            ctx(chat_id="999"),  # "private" but not the sender's own chat
        ],
        ids=["supergroup", "group", "private-not-own"],
    )
    async def test_only_the_openers_own_private_chat_is_served(self, patched, context):
        r = await identity_link.handle_link(None, context)
        assert (r.outcome, r.handled, r.reply) == ("not_private", False, None)
        assert patched.peeked == [] and patched.linked == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
    async def test_a_group_never_gets_the_address(self, patched, caplog, chat_type):
        """Neither step reads the account outside the opener's private chat."""
        caplog.set_level("DEBUG")
        said = [
            await identity_link.handle_link(
                None, ctx(chat_id="-5", chat_type=chat_type)
            )
        ]
        for action in (callback_tokens.LINK_CONFIRM, callback_tokens.LINK_CANCEL):
            said.append(
                await identity_link.handle_tap(
                    None,
                    link_tap(action),
                    from_user_id="4242",
                    chat_ref="-5",
                    chat_type=chat_type,
                    display_name="ada",
                )
            )
        assert "ada.lovelace" not in repr(said) + caplog.text
        assert patched.account_reads == [] and patched.linked == []
        assert STATE in patched.live


class TestConfirmingLinks:
    @pytest.mark.asyncio
    async def test_confirm_links_the_tappers_identity_to_the_pinned_user(self, patched):
        r = await tapped()
        assert r.outcome == "linked"
        (linked,) = patched.linked
        assert linked["user_id"] == "user-1" and linked["external_id"] == "4242"
        assert linked["provider"] == "telegram"
        assert r.edit_text == (
            "✅ This Telegram account is now linked to the Storydump account"
            " ada.lovelace@example.com."
        )

    @pytest.mark.asyncio
    async def test_the_state_is_consumed_pinned_to_purpose_AND_provider(self, patched):
        await tapped()
        ((state, kw),) = patched.consumed
        assert state == STATE
        assert kw["expected_purpose"] == "link"
        assert kw["expected_provider"] == "telegram"

    @pytest.mark.asyncio
    async def test_the_state_cannot_be_confirmed_twice(self, patched):
        first = await tapped()
        second = await tapped()
        assert first.outcome == "linked"
        assert second.outcome == "state_refused"
        assert second.answer_text == identity_link.REFUSAL
        # the "now linked" prompt is not overwritten by the late tap
        assert second.edit_text is None
        assert len(patched.linked) == 1

    @pytest.mark.asyncio
    async def test_an_already_existing_link_to_the_same_user_is_not_an_error(
        self, patched
    ):
        patched.link = False  # the row already existed
        assert (await tapped()).outcome == "already_linked"


class TestCancellingAndRefusing:
    @pytest.mark.asyncio
    async def test_cancel_links_nothing_and_spends_the_state(self, patched):
        r = await tapped(callback_tokens.LINK_CANCEL)
        assert r.outcome == "cancelled" and r.edit_text == identity_link.CANCELLED
        assert patched.linked == []
        assert (await tapped()).outcome == "state_refused", "confirm after cancel"
        assert patched.linked == []

    @pytest.mark.asyncio
    async def test_a_confirm_from_another_telegram_user_is_refused(self, patched):
        """The button names the Telegram user it was offered to; a tap by any
        other user is refused and leaves the state live."""
        r = await tapped(by="5555")
        assert r.outcome == "tapper_mismatch"
        assert r.answer_text == identity_link.REFUSAL and r.edit_text is None
        assert patched.linked == [] and patched.consumed == []
        assert STATE in patched.live, "a refused tap must not spend the state"

    @pytest.mark.asyncio
    async def test_a_confirm_outside_the_users_private_chat_is_refused(self, patched):
        r = await identity_link.handle_tap(
            None,
            link_tap(),
            from_user_id="4242",
            chat_ref="-100777",
            chat_type="supergroup",
        )
        assert r.outcome == "tapper_mismatch"
        assert patched.linked == [] and patched.consumed == []

    @pytest.mark.asyncio
    async def test_an_expired_or_unknown_state_reads_as_the_routers_refusal(
        self, patched
    ):
        r = await tapped(state="NOPE")
        assert r.outcome == "state_refused"
        assert r.answer_text == identity_link.REFUSAL == StartRouter_REFUSAL
        assert patched.linked == []

    @pytest.mark.asyncio
    async def test_a_refused_open_yields_no_reply_text(self, patched):
        r = await identity_link.handle_link(None, ctx(payload="NOPE"))
        assert r.handled is False
        assert r.reply is None and r.reply_markup is None
        assert r.outcome == "state_refused"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "reason", ["identity_held_by_another_user", "user_already_has_this_provider"]
    )
    async def test_either_half_already_linked_is_refused_by_name(self, patched, reason):
        """Opposite facts (`uq_identity_per_provider` vs `uq_user_provider`):
        named apart in the outcome, one string to the tapper. Replacing
        silently would unlink an account by tap."""
        patched.link = identity.IdentityAlreadyLinked(reason)
        r = await tapped()
        assert r.outcome == reason
        assert r.answer_text == identity_link.ALREADY_LINKED_ELSEWHERE

    @pytest.mark.asyncio
    async def test_a_link_state_with_a_null_user_is_refused_not_trusted(self, patched):
        """`ck_oauth_state_context` makes this unreachable. If it is ever
        reached, the CHECK is gone and trusting the row would attach an
        identity to nobody."""
        patched.live[STATE] = {"user_id": None}
        r = await identity_link.handle_link(None, ctx())
        assert r.outcome == "state_without_user" and r.handled is False
        assert (await tapped()).outcome == "state_without_user"
        assert patched.linked == [], "wrote an identity for a NULL user"


class TestTheDeepLinkAndRegistration:
    def test_the_deep_link_carries_the_disjoint_prefix(self):
        url = identity_link.deep_link("sd_bot", "ABC")
        assert url == "https://t.me/sd_bot?start=link-ABC"

    def test_registering_puts_it_behind_the_link_prefix(self):
        r = StartRouter()
        identity_link.register(r)
        assert "link-" in r._handlers

    def test_lane_c_can_register_alongside_it(self):
        """The whole point of one generic door."""

        async def inv(conn, c): ...

        r = StartRouter()
        identity_link.register(r)
        r.register("inv-", inv)  # must not raise
        assert set(r._handlers) == {"link-", "inv-"}


class TestIssuingRetiresTheUsersEarlierLinks:
    """One live link per user: a copy pasted into a chat stops working the
    moment a new one is minted (the last-issued-wins rule)."""

    async def test_the_users_other_live_link_states_are_consumed_before_issuing(
        self, monkeypatch
    ):
        statements = []

        class _Conn:
            async def execute(self, statement, params=None):
                statements.append((str(statement), params))
                return _Rowcount(1)

        async def issue_state(conn, **kw):
            statements.append(("ISSUE", kw))
            return "st4te"

        monkeypatch.setattr(identity_link.oauth_states, "issue_state", issue_state)
        link = await identity_link.issue_link_state(
            _Conn(), user_id="user-1", bot_username="storydump_app_bot"
        )
        assert link == "https://t.me/storydump_app_bot?start=link-st4te"
        (retire, _), (issue, kw) = statements
        assert "UPDATE oauth_states SET consumed_at = now()" in retire
        assert "consumed_at IS NULL" in retire and "user_id = :uid" in retire
        assert (
            issue == "ISSUE" and kw["user_id"] == "user-1" and kw["purpose"] == "link"
        )

"""The operators' Telegram message (`telegram_ops_notice`): sent once per cause
and window to each operator who has linked Telegram, with how often the cause
has come since the last one, and never raised."""

import asyncio
import logging
from datetime import datetime, timezone

import pytest

from src.channels import telegram_ops_notice
from src.channels.telegram_ops_notice import OpsNotice
from src.channels.telegram_transport import TelegramRefused
from src.services.target.given_up import GivenUp, SoFar
from tests.src.channels.test_telegram_waitlist_ping import _to

ONE, TWO = "424242", "535353"

STORAGE = GivenUp("storage", "Story", "The storage refused it.", "look at it.")
MAIL = GivenUp("signup_mail", "sign-up mail", "The mail was refused.", "look at it.")

FIRST = SoFar(1, None)
LAST = datetime(2026, 9, 12, 14, 2, tzinfo=timezone.utc)


class _Sends:
    """The transport's `send_text`, recording each send; Telegram refuses
    the chats in *refuse*."""

    def __init__(self, refuse=()):
        self.sent = []
        self._refuse = set(refuse)

    async def __call__(self, chat, text, *, reply_markup=None):
        if chat in self._refuse:
            raise TelegramRefused("Forbidden: bot was blocked by the user")
        self.sent.append((chat, text))
        return "1"


class _Latch:
    """The window's latch: *so_far* for the first claim of each key and None
    for every later one, as the `rate_counters` row answers."""

    def __init__(self, so_far=FIRST):
        self.claims = []
        self._so_far = so_far

    async def __call__(self, key):
        first = key not in self.claims
        self.claims.append(key)
        return self._so_far if first else None


async def _fails(*_):
    raise RuntimeError("pool exhausted")


async def test_a_cause_goes_to_every_linked_operator_once_a_window():
    """The second time in the window sends nothing, and the message says how
    many there were since the last one, as the latch answers."""
    sends, so_far = _Sends(), SoFar(10, LAST)
    notice = OpsNotice(sends, _to(ONE, TWO), _Latch(so_far))
    await notice(STORAGE)
    await notice(STORAGE)
    await notice(MAIL)
    assert sends.sent == [
        (ONE, STORAGE.text(so_far)),
        (TWO, STORAGE.text(so_far)),
        (ONE, MAIL.text(so_far)),
        (TWO, MAIL.text(so_far)),
    ]


async def test_nothing_is_claimed_while_no_operator_has_linked_telegram(caplog):
    """The latch waits for someone to tell, so the first notice after an
    operator links still goes."""
    sends, latch = _Sends(), _Latch()
    with caplog.at_level(logging.WARNING):
        await OpsNotice(sends, _to(), latch)(STORAGE)
    assert latch.claims == [] and sends.sent == []
    assert "no one in OPS_USER_IDS has linked Telegram" in caplog.text


async def test_a_refused_send_is_logged_and_the_next_operator_still_gets_it(caplog):
    sends = _Sends(refuse={ONE})
    with caplog.at_level(logging.ERROR):
        await OpsNotice(sends, _to(ONE, TWO), _Latch())(STORAGE)
    assert sends.sent == [(TWO, STORAGE.text(FIRST))]
    assert "not sent to one operator: Forbidden" in caplog.text
    assert ONE not in caplog.text, "no chat id in a log line"


@pytest.mark.parametrize("broken", ["recipients", "claim"])
async def test_a_notice_whose_read_fails_is_logged_and_never_raised(broken, caplog):
    sends = _Sends()
    notice = OpsNotice(
        sends,
        _fails if broken == "recipients" else _to(ONE),
        _fails if broken == "claim" else _Latch(),
    )
    with caplog.at_level(logging.ERROR):
        await notice(STORAGE)
    assert sends.sent == [] and "NOT SENT" in caplog.text


async def test_a_send_that_hangs_ends_with_the_notices_own_time(monkeypatch, caplog):
    """The lane that gave something up waits for the notice, so it may take
    only so long."""

    async def hangs(chat, text, *, reply_markup=None):
        await asyncio.Event().wait()

    monkeypatch.setattr(telegram_ops_notice, "NOTICE_SECONDS", 0.01)
    with caplog.at_level(logging.ERROR):
        await asyncio.wait_for(OpsNotice(hangs, _to(ONE), _Latch())(STORAGE), 5)
    assert "ops notice storage: NOT SENT in" in caplog.text

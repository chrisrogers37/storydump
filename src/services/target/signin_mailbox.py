"""A mailbox challenge continues one consumed Google sign-in.

The browser holds the encrypted continuation. The mailbox receives only a
code. The consumed state stores a digest of the pair, an address digest and
the remaining tries. A fresh challenge retires the subject's previous one.
A later Google sign-in also retires it when independent proof of that mailbox
no longer applies. State cleanup may remove a Google sign-in after expiry.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass

from sqlalchemy import text

from src.exceptions.base import StorydumpError

from src.services.target import (
    email_sender,
    google_oidc,
    identity,
    oauth_states,
    rate_counters,
    sessions,
)
from src.utils.datetime_utils import utcnow

TTL_SECONDS = 600
MAX_TRIES = 5
DAILY_SENDS = 3
DAILY_CHALLENGES = 30
CHALLENGE_BUDGET_KEY = "mailbox-challenges"


class ClaimMailLimitReached(StorydumpError):
    """This transferable link has already funded its daily verification emails."""


@dataclass(frozen=True, repr=False)
class Challenge:
    cookie: str
    code: str


async def retire_superseded(conn, *, who: google_oidc.GoogleIdentity) -> None:
    """Keep an outstanding code only while Google still reports its mailbox."""
    await identity.lock_google_subject(conn, sub=who.sub)
    address = who.email if not who.email_authoritative else None
    await conn.execute(
        text(
            "UPDATE oauth_states SET mailbox_subject_hash = NULL, mailbox_address_hash = NULL,"
            " mailbox_code_hash = NULL, mailbox_attempts = NULL"
            " WHERE mailbox_subject_hash = :subject"
            " AND (CAST(:address AS text) IS NULL OR mailbox_address_hash IS DISTINCT FROM :address)"
        ),
        {"subject": sessions.token_hash(who.sub), "address": _address_hash(address)},
    )


def _address_hash(address: str | None) -> str | None:
    return sessions.token_hash(address) if address else None


async def prepare(
    conn,
    *,
    state: str,
    who: google_oidc.GoogleIdentity,
    claim: str | None,
    limit_claim: bool = False,
) -> Challenge | None:
    """Commit this reservation before calling the email provider."""
    async with conn.begin_nested() as reservation:
        challenge = await _reserve(
            conn, state=state, who=who, claim=claim, limit_claim=limit_claim
        )
        if challenge is None:
            # A refusal spends no capacity and keeps an earlier code valid.
            await reservation.rollback()
        return challenge


async def _reserve(
    conn,
    *,
    state: str,
    who: google_oidc.GoogleIdentity,
    claim: str | None,
    limit_claim: bool,
) -> Challenge | None:
    if not who.email or who.email_authoritative:
        raise ValueError("mailbox challenge requires a third-party address")
    await identity.lock_google_subject(conn, sub=who.sub)
    subject_hash = sessions.token_hash(who.sub)
    now = utcnow()
    window = rate_counters.window_start(now, email_sender.BUDGET_WINDOW_SECONDS)
    if limit_claim and claim is not None:
        if (
            await rate_counters.increment(
                conn,
                scope=email_sender.BUDGET_SCOPE,
                key="mailbox-claim:" + sessions.token_hash(claim),
                window_start=window,
                limit=DAILY_SENDS,
            )
            is None
        ):
            raise ClaimMailLimitReached()
    for key in (
        "mailbox-sub:" + subject_hash,
        "mailbox-to:" + sessions.token_hash(who.email),
    ):
        if (
            await rate_counters.increment(
                conn,
                scope=email_sender.BUDGET_SCOPE,
                key=key,
                window_start=window,
                limit=DAILY_SENDS,
            )
            is None
        ):
            return None
    # Even with many distinct subjects and addresses, verification can spend
    # only part of the provider budget used by invitations and admissions.
    if (
        await email_sender.debit_budget(
            conn,
            person_key=CHALLENGE_BUDGET_KEY,
            person_limit=DAILY_CHALLENGES,
            now=lambda: now,
        )
        is not None
    ):
        return None

    cookie = continuation(state=state, who=who, claim=claim)
    code = f"{secrets.randbelow(100_000_000):08d}"
    await conn.execute(
        text(
            "UPDATE oauth_states SET mailbox_subject_hash = NULL, mailbox_address_hash = NULL,"
            " mailbox_code_hash = NULL, mailbox_attempts = NULL WHERE mailbox_subject_hash = :subject"
        ),
        {"subject": subject_hash},
    )
    reserved = await conn.execute(
        text(
            "UPDATE oauth_states SET mailbox_subject_hash = :subject, mailbox_address_hash = :address,"
            " mailbox_code_hash = :digest,"
            " mailbox_attempts = :tries, expires_at = now() + make_interval(secs => :ttl)"
            " WHERE state = :state AND provider = 'google' AND purpose = 'signin'"
            " AND consumed_at IS NOT NULL AND expires_at > now()"
        ),
        {
            "state": state,
            "subject": subject_hash,
            "address": _address_hash(who.email),
            "digest": sessions.token_hash(cookie + code),
            "tries": MAX_TRIES,
            "ttl": TTL_SECONDS,
        },
    )
    return Challenge(cookie, code) if reserved.rowcount == 1 else None


def continuation(
    *, state: str, who: google_oidc.GoogleIdentity, claim: str | None
) -> str:
    # No admission secret, address or usable code is written to the state.
    return oauth_states.ring().encrypt(
        json.dumps(
            [
                "signin-mailbox",
                state,
                who.sub,
                who.email,
                (who.display_name or "")[:100],
                claim,
            ],
            ensure_ascii=False,
        )
    )


async def consume(
    conn, *, cookie: str, code: str
) -> tuple[google_oidc.GoogleIdentity, str | None] | None:
    """Charge one try atomically. A correct answer spends every remaining try."""
    if not cookie or len(cookie) > 4000 or not cookie.isascii():
        return None
    try:
        marker, state, sub, email, name, claim = json.loads(
            oauth_states.ring().decrypt(cookie)
        )
    except (TypeError, ValueError):
        return None
    if marker != "signin-mailbox" or not isinstance(sub, str):
        return None
    # Issue and redeem lock the subject before the state. A simultaneous
    # reissue cannot hold the subject while its redeem holds the state.
    await identity.lock_google_subject(conn, sub=sub)
    digest = sessions.token_hash(cookie + code)
    result = (
        await conn.execute(
            text(
                "UPDATE oauth_states SET mailbox_attempts = CASE WHEN mailbox_code_hash = :digest"
                " THEN 0 ELSE mailbox_attempts - 1 END"
                " WHERE state = :state AND mailbox_subject_hash = :subject"
                " AND mailbox_attempts > 0 AND expires_at > now()"
                " RETURNING mailbox_code_hash = :digest, mailbox_attempts = 0"
            ),
            {"state": state, "subject": sessions.token_hash(sub), "digest": digest},
        )
    ).first()
    if result is None:
        return None
    matched, exhausted = result
    if exhausted:
        await conn.execute(
            text(
                "UPDATE oauth_states SET mailbox_subject_hash = NULL, mailbox_address_hash = NULL,"
                " mailbox_code_hash = NULL, mailbox_attempts = NULL WHERE state = :state"
            ),
            {"state": state},
        )
    if not matched:
        return None
    return google_oidc.GoogleIdentity(sub, email, name or None, False), claim

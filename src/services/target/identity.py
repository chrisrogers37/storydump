"""Identity — `users` + `user_identities`.

The one writer of a human's identity row. Keyed on the provider's IMMUTABLE
SUBJECT — `(provider, external_id)`, the Google OIDC `sub` — never on the email
address. An authoritative Google claim or a completed mailbox challenge may
set the primary address. A legacy address remains reserved until its subject
proves a replacement. Invitations require proof for the stored address. A claim colliding
with a DIFFERENT user's `primary_email` never merges accounts (merging two
populated users is an operator action with an audit trail, and nothing here
performs it): a new subject is refused, and a returning one signs in keeping
the address it had, with the clash logged.

Both tables are user-plane (`07_row_security.sql` class 3: role-scoped `USING (true)`), so
this runs before any `app.tenant_id` exists — identity precedes tenancy.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.exceptions.base import StorydumpError
from src.services.target import _dbapi, oauth_states, readers, vocabulary

logger = logging.getLogger(__name__)

#: The one constraint an address clash surfaces as.
_EMAIL_HELD = "uq_users_primary_email"

PROVIDER_GOOGLE = vocabulary.PROVIDER_GOOGLE
PROVIDER_TELEGRAM = vocabulary.PROVIDER_TELEGRAM

# The address is recorded with the expiry: a writer changing only primary_email
# (including an earlier API version) cannot carry the old proof to a new address.
EMAIL_VERIFIED_SQL = (
    "email_verified_for = primary_email AND email_verified_until > now()"
)


class IdentityCollision(StorydumpError):
    """The verified email belongs to a different user. Refused, never merged."""


class SignupNotAdmitted(StorydumpError):
    """A new Google account whose verified email nobody admitted or invited
    (`fn_signup_admitted`): no user is created. Sign-in maps it to `not_admitted`."""


class IdentityAlreadyLinked(StorydumpError):
    """This provider identity, or this user's slot for it, is already taken.

    Both directions are refusals and they are NOT the same fact:
    `uq_identity_per_provider` means the external account belongs to someone
    else; `uq_user_provider` means this user already linked a different one.
    Named separately in `reason` so an operator can tell them apart — the
    tapper is told neither.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def lock_google_subject(executor, *, sub: str) -> None:
    # `hashtext` (32-bit), NOT `hashtextextended` (64-bit), and the asymmetry
    # with `provisioning.py` is deliberate rather than an oversight.
    #
    # A hash collision here can only ever OVER-serialize — two unrelated
    # subjects would share one lock and briefly queue. It can never fail to
    # serialize, because the key is what the lock is on. So the only cost is
    # false contention, and the only question is its rate. At a 32-bit width
    # the chance of ANY collision reaches 1% at ~9,884 distinct keys. The
    # provisioning lock uses the wide variant because folder keys are dense
    # "at estate scale"; subjects are not, and will not be until the estate
    # has ten thousand identities.
    #
    # Unifying them is NOT a cleanup. Changing the function changes every
    # key's value, so during a rolling deploy old and new processes compute
    # different keys for the same subject and the lock does not hold for the
    # length of the rollout. That needs a quiesce or a dual-take release, so
    # it is a deploy plan, not a patch. `tests/src/services/target/
    # test_advisory_lock_widths.py` is the ratchet that says so.
    await executor.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"identity:{PROVIDER_GOOGLE}:{sub}"},
    )


async def upsert_google_identity(
    executor,
    *,
    sub: str,
    email: Optional[str],
    display_name: Optional[str],
    signup_open: bool = False,
    mailbox_proven: bool = False,
    observed_email: Optional[str] = None,
) -> str:
    """Find-or-create the user for a verified Google subject. Returns user_id.

    Serialized per subject with a transaction-scoped advisory lock, so two
    concurrent first sign-ins for the same `sub` cannot both insert (the
    second would otherwise create an orphan `users` row and then lose on
    `uq_identity_per_provider`). *email* is an authoritative Google address
    or one the person proved by email. *observed_email* is an unproven claim,
    used only to invalidate earlier proof if the subject's address changed.

    A subject seen before signs in whatever *signup_open* says. A NEW one
    creates its user only when `fn_signup_admitted` admits its email — an
    owner admission or a live invitation addressed to it (`fn_signup_admitted`) from an active
    workspace whose owner or admin still sent it (invitation legitimacy checks) — and is
    refused with `SignupNotAdmitted` otherwise, a None email included.
    *signup_open* (`TARGET_SIGNUP_OPEN`) skips that ask.
    """
    if not sub:
        raise ValueError("sub is required")
    claim = email or None

    await lock_google_subject(executor, sub=sub)
    row = (
        await executor.execute(
            text(
                "SELECT i.user_id, u.primary_email"
                "  FROM user_identities i JOIN users u ON u.id = i.user_id"
                " WHERE i.provider = :p AND i.external_id = :sub"
            ),
            {"p": PROVIDER_GOOGLE, "sub": sub},
        )
    ).first()

    if row is not None:
        user_id, held = str(row[0]), row[1]
        await executor.execute(
            text(
                # COALESCE, not a bare assignment: `google_oidc` maps an
                # absent, non-string or blank `name` claim to None before it
                # reaches here, so NULL means "this token said nothing about the
                # name" — which is not the same as "the name is now empty", and
                # only the second would justify a write. A bare `= :dn` would erase a
                # stored name on every sign-in whose token omits the claim.
                # `verified_at` stays unconditional: the identity was seen.
                "UPDATE user_identities SET verified_at = now(),"
                "       display_name = COALESCE(:dn, display_name)"
                " WHERE provider = :p AND external_id = :sub"
            ),
            {"dn": display_name, "p": PROVIDER_GOOGLE, "sub": sub},
        )
        if claim is not None:
            await _refresh_primary_email(
                executor, user_id=user_id, email=claim, mailbox_proven=mailbox_proven
            )
        elif held is not None:
            # Losing Google authority also retires its earlier ongoing proof.
            # A recent independent code still qualifies the same mailbox.
            await executor.execute(
                text(
                    "UPDATE users SET email_verified_until = NULL, email_verified_for = NULL WHERE id = :u"
                    " AND (primary_email IS DISTINCT FROM :seen"
                    " OR email_verified_until = 'infinity'::timestamptz)"
                    " AND email_verified_until IS NOT NULL"
                ),
                {"u": user_id, "seen": observed_email},
            )
        return user_id

    if not signup_open:
        await _refuse_unless_admitted(executor, email=claim)
    if claim is not None:
        await _refuse_if_email_held(executor, email=claim)
    inserted = await executor.execute(
        text(
            "INSERT INTO users (primary_email, email_verified_for, email_verified_until)"
            f" VALUES (:e, :e, {_PROOF_EXPIRY})"
            " ON CONFLICT ON CONSTRAINT uq_users_primary_email DO NOTHING RETURNING id"
        ),
        {"e": claim, "mailbox": mailbox_proven},
    )
    # A concurrent first sign-in may have taken the address after our read.
    # Leave the surrounding transaction usable, including its spent mailbox code.
    inserted_id = inserted.scalar()
    if inserted_id is None:
        raise IdentityCollision(_COLLISION)
    user_id = str(inserted_id)
    await executor.execute(
        text(
            "INSERT INTO user_identities"
            " (user_id, provider, external_id, display_name, verified_at)"
            " VALUES (:u, :p, :sub, :dn, now())"
        ),
        {"u": user_id, "p": PROVIDER_GOOGLE, "sub": sub, "dn": display_name},
    )
    return user_id


async def _refuse_unless_admitted(executor, *, email: Optional[str]) -> None:
    """The sign-up gate (`fn_signup_admitted`): the door answers for the owner's admissions and
    every workspace's invitations, which this login cannot read itself. Asked
    before the collision check, so a refused address learns nothing about
    which accounts exist."""
    if email is not None:
        admitted = (
            await executor.execute(text("SELECT fn_signup_admitted(:e)"), {"e": email})
        ).scalar()
        if admitted:
            return
    raise SignupNotAdmitted(
        "a new account needs an admitted or invited email while sign-up is gated"
    )


_COLLISION = (
    "the verified email belongs to a different account; accounts are never merged"
)


async def _refuse_if_email_held(executor, *, email: str) -> None:
    held = (
        await executor.execute(
            text("SELECT 1 FROM users WHERE primary_email = :e"), {"e": email}
        )
    ).first()
    if held is not None:
        raise IdentityCollision(_COLLISION)


# Invitations use independent mailbox proof only during this short window.
_PROOF_EXPIRY = (
    "CASE WHEN CAST(:e AS text) IS NULL THEN NULL WHEN :mailbox"
    " THEN now() + interval '15 minutes' ELSE 'infinity'::timestamptz END"
)


async def _refresh_primary_email(
    executor, *, user_id: str, email: str, mailbox_proven: bool
) -> None:
    """Point a returning user's `primary_email` at their verified claim.
    A different user's address remains reserved even on a concurrent write.
    The subject can still sign in, but the older address it retains can no
    longer be used to accept invitations."""
    try:
        async with executor.begin_nested():
            await executor.execute(
                text(
                    f"UPDATE users SET primary_email = :e, email_verified_for = :e, email_verified_until = {_PROOF_EXPIRY}"
                    " WHERE id = :u AND (primary_email IS DISTINCT FROM :e OR email_verified_for IS DISTINCT FROM :e"
                    f" OR email_verified_until IS DISTINCT FROM {_PROOF_EXPIRY})"
                ),
                {"e": email, "u": user_id, "mailbox": mailbox_proven},
            )
    except IntegrityError as exc:
        if not _dbapi.constraint_violated(exc, _EMAIL_HELD):
            raise
        await executor.execute(
            text(
                "UPDATE users SET email_verified_until = NULL, email_verified_for = NULL WHERE id = :u"
            ),
            {"u": user_id},
        )
        # A warning, not `logger.exception`: the driver's detail quotes the
        # key ("Key (primary_email)=(...)"), and an address never reaches a log.
        logger.warning(
            "identity: user %s's verified email is held by another account"
            " (%s); primary_email was NOT updated, the stored address is kept",
            user_id,
            _EMAIL_HELD,
        )
        return


async def has_email_proof(executor, *, user_id: str, email: str) -> bool:
    return bool(
        (
            await executor.execute(
                text(
                    f"SELECT 1 FROM users WHERE id = :u AND primary_email = :e AND {EMAIL_VERIFIED_SQL}"
                ),
                {"u": user_id, "e": email},
            )
        ).scalar()
    )


async def user_for_identity(
    executor, *, provider: str, external_id: str
) -> Optional[str]:
    """The user a `(provider, external_id)` belongs to, or None. User-plane and
    role-open, so a door may ask this BEFORE any tenant context exists — the
    `bind-` lane checks the tapper against the minting admin with it."""
    row = (
        await executor.execute(
            text(
                "SELECT user_id FROM user_identities"
                " WHERE provider = :p AND external_id = :sub"
            ),
            {"p": provider, "sub": external_id},
        )
    ).first()
    return None if row is None else str(row[0])


async def tapper_for_identity(
    executor, *, provider: str, external_id: str
) -> Optional[tuple[str, Optional[str]]]:
    """`user_for_identity` plus the identity's own display name, in ONE read —
    for a tap, whose outcome line names the tapper (without a second query
    inside the flip). The Telegram identity's name is the one a group already
    sees, which is exactly `display_name_for`'s first choice; an empty name
    here means "ask the long way" (`_actor_name`)."""
    row = (
        await executor.execute(
            text(
                "SELECT user_id, display_name FROM user_identities"
                " WHERE provider = :p AND external_id = :sub"
            ),
            {"p": provider, "sub": external_id},
        )
    ).first()
    if row is None:
        return None
    name = row[1]
    return str(row[0]), (str(name) if name else None)


async def identity_for_user(executor, *, user_id: str, provider: str) -> Optional[str]:
    """The external id *user_id* holds for *provider*, or None — "has this
    person linked Telegram?" asked before a flow that needs it."""
    row = (
        await executor.execute(
            text(
                "SELECT external_id FROM user_identities"
                " WHERE user_id = :u AND provider = :p"
            ),
            {"u": str(user_id), "p": provider},
        )
    ).first()
    return None if row is None else str(row[0])


async def telegram_ids_for(executor, user_ids: Iterable[str]) -> list[str]:
    """The Telegram ids of those of *user_ids* who have linked Telegram, in a
    stable order; a person who has not linked, or whose account is disabled,
    is simply absent."""
    user_ids = [str(u) for u in user_ids]
    if not user_ids:
        return []
    rows = await executor.execute(
        text(
            "SELECT i.external_id FROM user_identities i"
            " JOIN users u ON u.id = i.user_id AND u.state = 'active'"
            " WHERE i.provider = :p AND i.user_id = ANY(CAST(:u AS uuid[]))"
            " ORDER BY i.external_id"
        ),
        {"p": PROVIDER_TELEGRAM, "u": user_ids},
    )
    return [str(row[0]) for row in rows]


def display_name_sql(user_id_sql: str) -> str:
    """The name a shared chat may see for the person *user_id_sql* names (an
    SQL operand: a column or a bind, never user input) as one SQL expression:
    the Telegram identity's display name first (the group already sees it),
    else another identity's, else "a teammate" — never an email, since an
    address in a group chat is a disclosure. A read that names many
    people joins this instead of asking once per person."""
    return (
        "COALESCE((SELECT ui.display_name FROM user_identities ui"
        f" WHERE ui.user_id = {user_id_sql}"
        "   AND ui.display_name IS NOT NULL AND ui.display_name <> ''"
        " ORDER BY (ui.provider = 'telegram') DESC, ui.created_at LIMIT 1),"
        " 'a teammate')"
    )


async def display_name_for(executor, *, user_id: str) -> str:
    """Func:`display_name_sql` for one person."""
    found = await readers.row(
        executor,
        f"SELECT {display_name_sql('CAST(:u AS uuid)')} AS name",
        u=str(user_id),
    )
    return str(found["name"])


def member_name_sql(user_id_sql: str, workspace_id_sql: str) -> str:
    """Func:`display_name_sql` while the person is still a member of the
    workspace, else NULL, as one SQL expression. Both operands are SQL, never
    user input. A story planned by someone who has since left reads as planned,
    with no name. Under the tenant policy, `workspace_members` shows a
    row only inside its own workspace, which is where every caller reads."""
    return (
        "CASE WHEN EXISTS (SELECT 1 FROM workspace_members wm"
        f" WHERE wm.workspace_id = {workspace_id_sql}"
        f" AND wm.user_id = {user_id_sql})"
        f" THEN {display_name_sql(user_id_sql)} END"
    )


async def member_name_for(
    executor, *, user_id: str, workspace_id: str
) -> Optional[str]:
    """Func:`member_name_sql` for one person in one workspace."""
    found = await readers.row(
        executor,
        f"SELECT {member_name_sql('CAST(:u AS uuid)', 'CAST(:ws AS uuid)')} AS name",
        u=str(user_id),
        ws=str(workspace_id),
    )
    return found["name"]


def invitation_sender_name_sql(user_id_sql: str) -> str:
    """The name an invitation's recipient is shown for the inviter
    *user_id_sql* names (an SQL operand, never user input), as one SQL
    expression: their Google identity's display name, trimmed, else NULL.
    Not :func:`display_name_sql`, whose Telegram-first "a teammate" is for a
    group that already knows the person; an outsider reads a name or none,
    never an address. `uq_user_provider` keeps it to one row."""
    return (
        "(SELECT NULLIF(btrim(ui.display_name), '') FROM user_identities ui"
        f" WHERE ui.user_id = {user_id_sql} AND ui.provider = 'google')"
    )


async def get_user(executor, *, user_id: str) -> Optional[dict]:
    """The user row plus its identities — `/me`'s user half."""
    user = await readers.row(
        executor,
        "SELECT id, primary_email, state, created_at,"
        f" NOT COALESCE(({EMAIL_VERIFIED_SQL}), false)"
        " AND EXISTS (SELECT 1 FROM user_identities i WHERE i.user_id = users.id AND i.provider = 'google')"
        " AS email_needs_verification FROM users WHERE id = :u",
        u=str(user_id),
    )
    if user is None:
        return None
    user["identities"] = await readers.rows(
        executor,
        "SELECT provider, display_name, verified_at, created_at"
        "  FROM user_identities WHERE user_id = :u ORDER BY created_at",
        u=str(user_id),
    )
    return user


async def link_identity(
    executor,
    *,
    user_id: str,
    provider: str,
    external_id: str,
    display_name: Optional[str] = None,
) -> bool:
    """Attach a provider identity to an EXISTING, pinned user. Returns whether
    a new row was written (False = this exact link already existed).

    **A sibling of `upsert_google_identity`, deliberately not a parameterised
    version of it.** That function is find-or-CREATE: it may mint a `users`
    row and it carries verified-email machinery. Linking is a different
    operation with different preconditions — the user already exists and is
    pinned by the `link` state (a link pins the user but no
    workspace), it must NEVER create one, and Telegram supplies no verified
    email at all. Parameterising the provider would drag a create path and an
    email path into a flow where both are wrong.

    Idempotent on the exact pair, so a double-tap of the same deep link is not
    an error — but linking a DIFFERENT account, or an account already held by
    another user, is refused by name.

    Serialized per (provider, subject) with a transaction-scoped advisory lock,
    the same discipline `upsert_google_identity` uses and for the same reason:
    two concurrent taps for one subject must not race the uniqueness checks.
    """
    if not user_id or not external_id:
        raise ValueError("user_id and external_id are required")

    # The same 32-bit width, and it must stay the same as the site above:
    # both lock the `identity:` namespace, so they only exclude each other
    # while they agree on the function.
    await executor.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"identity:{provider}:{external_id}"},
    )

    held = (
        await executor.execute(
            text(
                "SELECT user_id FROM user_identities"
                " WHERE provider = :p AND external_id = :sub"
            ),
            {"p": provider, "sub": external_id},
        )
    ).first()
    if held is not None:
        if str(held[0]) == str(user_id):
            return False  # already linked to THIS user — idempotent, not an error
        raise IdentityAlreadyLinked("identity_held_by_another_user")

    mine = (
        await executor.execute(
            text(
                "SELECT external_id FROM user_identities"
                " WHERE user_id = :u AND provider = :p"
            ),
            {"u": str(user_id), "p": provider},
        )
    ).first()
    if mine is not None:
        # `uq_user_provider`. Replacing it would silently unlink the old
        # account; the person unlinks it first (`unlink_telegram`, `fn_identity_unlink`).
        raise IdentityAlreadyLinked("user_already_has_this_provider")

    await executor.execute(
        text(
            "INSERT INTO user_identities"
            " (user_id, provider, external_id, display_name, verified_at)"
            " VALUES (:u, :p, :sub, :dn, now())"
        ),
        {"u": str(user_id), "p": provider, "sub": external_id, "dn": display_name},
    )
    return True


async def unlink_telegram(executor, *, user_id: str) -> str:
    """Remove *user_id*'s own Telegram identity — the reverse of
    :func:`link_identity`. Returns the door's outcome: `unlinked`,
    `not_linked` or `last_identity` (`fn_identity_unlink`).

    The delete is the `fn_identity_unlink` door's (`fn_identity_unlink`): no runtime role
    deletes from `user_identities`, and the door keeps the user's other
    identity, answering `last_identity` rather than leave an account with no
    way to sign in. The caller proves the person — this is the session's user.

    Memberships are untouched: a workspace joined from a Telegram group stays
    joined. That Telegram account now resolves to nobody, so its taps answer
    `unlinked` and its group messages join no one until the person links
    again. In the same transaction the user's live `link` states are retired,
    so a link minted before the unlink cannot re-attach an account the person
    just removed.
    """
    outcome = (
        await executor.execute(
            text("SELECT fn_identity_unlink(CAST(:u AS uuid), :p)"),
            {"u": str(user_id), "p": PROVIDER_TELEGRAM},
        )
    ).scalar_one()
    if outcome != "last_identity":
        # "link" is `identity_link.PURPOSE`, which imports this module.
        await oauth_states.retire_live_states(
            executor, provider=PROVIDER_TELEGRAM, purpose="link", user_id=user_id
        )
    return str(outcome)

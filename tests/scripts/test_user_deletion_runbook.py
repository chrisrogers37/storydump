"""The "Deleting a user" runbook (`documentation/guides/deployment.md`), run
as written on the replayed advertised stream as the schema owner.

The three SQL blocks are read from the guide, so the guide cannot drift from
what was proven. The listing names every live workspace token with no recorded
minter. A member or an admin is deleted, whether or not they were removed
through the product first, with the tokens they minted and the pending
invitations they sent revoked. An owner is refused while their workspace
exists. A person who approved a story that has since finished cannot be
deleted (the finished story is frozen with the reference), and the erase block
leaves a bare, disabled id with no email, identities, sessions, live tokens or
link attempts.

Both blocks also remove what is kept under the person's email, Telegram id and
display name. The person here carries marks that exist nowhere else, and every
table of the built schema is read for them afterwards: `KEEPS` is the whole
list of what may stay. A neighbour's rows are read the same way and stay as
they were.
"""

from __future__ import annotations

import asyncio
import re
import zlib
from pathlib import Path

import psycopg2
import psycopg2.errors
import pytest
from psycopg2.extras import Json
from src.services.target import workspaces
from tests.scripts.conftest import (
    _scratch,
    as_user,
    in_tenant,
    build_world,
    rows_holding,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

GUIDE = Path(__file__).resolve().parents[2] / "documentation/guides/deployment.md"

#: The tables where a mark of the person may stay after either block, by mark.
#: A card in a chat that stays keeps the line it showed ("Approved by <name>").
KEEPS = {"display name": {"public.channel_outbox"}}


def _runbook_blocks() -> tuple[str, str, str]:
    """The guide's unattributed-token listing, its delete block and its erase
    block, in that order."""
    text = GUIDE.read_text()
    section = text[text.index("**Deleting a user**") : text.index("## 7. Backup")]
    blocks = re.findall(r"```sql\n(.*?)```", section, re.S)
    assert len(blocks) == 3, "the runbook has a listing, a delete and an erase block"
    return tuple(blocks)


def _for(block: str, user) -> list[str]:
    """The block's statements for *user*, without BEGIN/COMMIT: the test owns
    the transaction, so a refusal rolls back exactly as the operator's would."""
    sql = block.replace("'…'", f"'{user}'")
    return [
        s.strip()
        for s in sql.split(";")
        if s.strip() and s.strip().upper() not in ("BEGIN", "COMMIT")
    ]


@pytest.fixture(scope="module")
def world(admin_conn, owner_actor):
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        owner = build_world(db, owner_actor, admin_conn)
        yield {"owner": owner, "ingress": as_user(db, "svc_ingress")}
    finally:
        gen.close()


def _run(world, statements, params=()):
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:
            for sql in statements:
                cur.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _one(world, sql, params=()):
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    finally:
        conn.close()


def _all(world, sql, params=()):
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def _person(world, chain, tag, role="admin"):
    """A member with everything the blocks look for: Google and Telegram
    identities, a verified email, a session, an unfinished Telegram link, a
    waitlist entry, the owner's admission of their email, two emails on the
    job queue (one sent), a workspace token they minted, the workspace's
    binding to their private chat with a card queued on it, a card in the
    group that names them, an invitation they sent, and invitations to them by
    email, by Telegram id and, accepted, under another address. `marks` are
    the texts that identify them, each found nowhere else.

    The neighbour is a linked person in the same workspace with the same kinds
    of rows, among them the invitation the person sent. `controls` are the
    bindings of the group and of the neighbour's private chat."""
    ws = chain["ws"]
    tg = 7_000_000_000 + 10 * zlib.crc32(tag.encode())
    person = {
        "email": f"{tag}@person.example",
        "other email": f"{tag}@elsewhere.example",
        "telegram id": str(tg),
        "display name": f"Name Of {tag}",
    }
    neighbour = {
        "email": f"{tag}@neighbour.example",
        "telegram id": str(tg + 1),
        "display name": f"Neighbour Of {tag}",
    }
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:

            def insert(table, returning="id", **row):
                cur.execute(
                    f"INSERT INTO {table} ({', '.join(row)})"
                    f" VALUES ({', '.join(['%s'] * len(row))}) RETURNING {returning}",
                    tuple(row.values()),
                )
                return cur.fetchone()[0]

            def account(marks):
                """A person as the product records one: the address as typed on
                the account, in lower case wherever it is a key."""
                address = marks["email"].lower()
                user = insert("users", primary_email=marks["email"])
                cur.execute(
                    "UPDATE users SET email_verified_for = %s,"
                    " email_verified_until = now() + interval '1 day' WHERE id = %s",
                    (address, user),
                )
                for provider, external_id in (
                    ("google", f"sub-{user}"),
                    ("telegram", marks["telegram id"]),
                ):
                    insert(
                        "user_identities",
                        user_id=user,
                        provider=provider,
                        external_id=external_id,
                        display_name=marks["display name"],
                    )
                insert("waitlist_entries", "email", email=address)
                insert("signup_admissions", "email", email=address)
                for template, to, state in (
                    ("admission", address, "succeeded"),
                    ("activation", marks["email"], "ready"),
                ):
                    insert(
                        "jobs",
                        kind="send_email",
                        lane="bulk",
                        serialization_key=f"email:{template}:{user}",
                        max_attempts=5,
                        state=state,
                        payload=Json(
                            {
                                "v": 1,
                                "to": to,
                                "template": template,
                                "params": {"address": to},
                            }
                        ),
                    )
                binding = insert(
                    "channel_bindings",
                    workspace_id=ws,
                    channel="telegram_dm",
                    external_ref=marks["telegram id"],
                )
                return user, binding

            def invite(name, by, **to):
                cur.execute("SELECT now() + interval '7 days'")
                return insert(
                    "workspace_invitations",
                    workspace_id=ws,
                    token_hash=f"invite-{name}-{tag}",
                    expires_at=cur.fetchone()[0],
                    invited_by_user_id=by,
                    **to,
                )

            cur.execute("SET app.actor_kind = 'migration'")
            user, dm = account(person)
            _, neighbours_dm = account(neighbour)
            insert(
                "workspace_members",
                "user_id",
                workspace_id=ws,
                user_id=user,
                role=role,
            )
            cur.execute(
                "INSERT INTO oauth_states (state, user_id, provider, purpose,"
                " expires_at) VALUES (%s, %s, 'telegram', 'link',"
                " now() + interval '15 minutes')",
                (f"link-{tag}", user),
            )
            cur.execute(
                "INSERT INTO session_tokens (token_hash, user_id, expires_at)"
                " VALUES (%s, %s, now() + interval '1 day')",
                (f"session-{tag}", user),
            )
            token = insert(
                "service_tokens",
                name="ops",
                token_hash=f"token-{tag}",
                role="operator",
                workspace_id=ws,
                created_by_user_id=user,
            )
            group = insert(
                "channel_bindings",
                workspace_id=ws,
                channel="telegram_group",
                external_ref=f"-100{tg + 2}",
            )
            queued = insert(
                "channel_outbox",
                workspace_id=ws,
                binding_id=dm,
                kind="notification",
                payload=Json({"v": 1}),
            )
            insert(
                "channel_outbox",
                workspace_id=ws,
                binding_id=group,
                kind="approval_prompt",
                state="superseded",
                payload=Json(
                    {"v": 2, "outcome_text": f"Approved by {person['display name']}"}
                ),
            )
            owner = chain["user"]
            address = person["email"].lower()
            sent = invite(
                "sent", user, delivery_channel="email", email=neighbour["email"].lower()
            )
            invite("email", owner, delivery_channel="email", email=address)
            invite(
                "expired",
                owner,
                delivery_channel="email",
                email=address,
                state="expired",
            )
            invite(
                "telegram",
                owner,
                delivery_channel="telegram",
                invited_tg_user_id=tg,
                invited_channel_hint=person["display name"],
            )
            invite(
                "accepted",
                owner,
                delivery_channel="email",
                email=person["other email"],
                state="accepted",
                accepted_by_user_id=user,
                accepted_email_matched=False,
            )
        conn.commit()
        return {
            "user": user,
            "marks": person,
            "neighbour": neighbour,
            "token": token,
            "dm": dm,
            "queued": queued,
            "controls": [group, neighbours_dm],
            "sent": sent,
        }
    finally:
        conn.close()


def _found(world, marks) -> dict[str, dict[str, int]]:
    """For each mark, the tables with rows that contain it, in any column, as
    typed or in lower case, and how many."""
    found = {}
    for mark, value in marks.items():
        for spelling in {value, value.lower()}:
            for table, rows in rows_holding(world["owner"], spelling).items():
                tables = found.setdefault(mark, {})
                tables[table] = max(tables.get(table, 0), rows)
    return found


def _assert_only_keeps_stay(world, who, neighbour_before):
    """No table contains a mark of the person outside `KEEPS`; the invitation
    they sent is revoked; their private chat's binding and its queue are gone;
    the neighbour's rows, their private chat and the group are as before."""
    found = _found(world, who["marks"])
    assert {mark: set(tables) for mark, tables in found.items()} == KEEPS
    assert _found(world, who["neighbour"]) == neighbour_before
    assert _one(
        world, "SELECT state FROM workspace_invitations WHERE id = %s", (who["sent"],)
    ) == ("revoked",)
    assert _one(
        world,
        "SELECT (SELECT count(*) FROM channel_bindings WHERE id = %s),"
        " (SELECT count(*) FROM channel_outbox WHERE id = %s)",
        (who["dm"], who["queued"]),
    ) == (0, 0)
    assert _all(
        world,
        "SELECT state FROM channel_bindings WHERE id = ANY(%s::uuid[])",
        ([str(c) for c in who["controls"]],),
    ) == [("active",), ("active",)]


def _remove(world, chain, user):
    """Settings › Members → Remove: the service the command port calls, as
    the production role in the tenant."""
    return asyncio.run(
        in_tenant(
            world["ingress"],
            chain["ws"],
            chain["user"],
            lambda s: workspaces.remove_member(
                s,
                workspace_id=str(chain["ws"]),
                user_id=str(user),
                by_user_id=str(chain["user"]),
            ),
        )
    )


def _end_binding(world, binding):
    """As when the person blocks the bot: the binding ends and its row stays."""
    _run(
        world,
        [
            "SET LOCAL app.actor_kind = 'migration'",
            "UPDATE channel_bindings SET state = 'revoked' WHERE id = %(id)s",
        ],
        {"id": str(binding)},
    )


@pytest.mark.parametrize("role", ["member", "admin"])
@pytest.mark.parametrize("removed_first", [False, True], ids=["direct", "removed"])
def test_a_member_is_deleted_and_their_tokens_and_invitations_are_revoked(
    world, role, removed_first
):
    """The delete block for a member or an admin, whether or not the product
    removed them first (and their private chat's binding had ended): the
    membership cascade needs the actor the block sets, the token they minted
    and the invitation they sent end revoked, and what is kept under their
    email, Telegram id and name goes."""
    chain = seed_workspace_chain(
        psycopg2.connect(world["owner"]), f"runbook-{role}-{removed_first}"
    )
    who = _person(world, chain, f"{role}-{removed_first}", role)
    if removed_first:
        assert _remove(world, chain, who["user"]) == role
        _end_binding(world, who["dm"])
    neighbour_before = _found(world, who["neighbour"])
    _listing, delete, _erase = _runbook_blocks()

    _run(world, _for(delete, who["user"]))

    assert _one(world, "SELECT count(*) FROM users WHERE id = %s", (who["user"],)) == (
        0,
    )
    assert _one(
        world,
        "SELECT revoked_at IS NOT NULL FROM service_tokens WHERE id = %s",
        (who["token"],),
    ) == (True,)
    _assert_only_keeps_stay(world, who, neighbour_before)


def test_every_column_for_an_email_address_is_one_the_person_fills(world):
    """Every text column of the built schema whose name says it is an email
    address contains the invented person's before the blocks run, so reading
    the tables afterwards covers it. A new one is filled in `_person`."""
    chain = seed_workspace_chain(psycopg2.connect(world["owner"]), "runbook-columns")
    who = _person(world, chain, "columns")
    columns = _all(
        world,
        "SELECT c.table_name, c.column_name FROM information_schema.columns c"
        "  JOIN information_schema.tables t USING (table_schema, table_name)"
        " WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'"
        "   AND c.data_type IN ('text', 'character varying')"
        "   AND c.column_name ~ '(mail|address)' AND c.column_name !~ '_hash$'",
    )

    assert ("users", "primary_email") in columns
    assert [
        f"{table}.{column}"
        for table, column in columns
        if not _one(
            world,
            f"SELECT EXISTS (SELECT 1 FROM {table} WHERE lower({column}) = %s)",
            (who["marks"]["email"].lower(),),
        )[0]
    ] == []


def test_the_listing_names_what_nothing_ties_to_them(world):
    """The first query finds every live workspace token with no recorded
    minter, marking the ones in a workspace the person ever belonged to
    (here one they were already removed from) as theirs; not a revoked one or
    one whose minter is recorded. The second finds the private chat of a
    person who unlinked Telegram, its binding ended or not, and not a linked
    person's."""
    chain = seed_workspace_chain(psycopg2.connect(world["owner"]), "runbook-l1")
    elsewhere = seed_workspace_chain(psycopg2.connect(world["owner"]), "runbook-l2")
    who = _person(world, chain, "lister", "admin")
    assert _remove(world, chain, who["user"]) == "admin"
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            tokens = {}
            for label, ws, revoked in (
                ("unattributed", chain["ws"], False),
                ("revoked", chain["ws"], True),
                ("elsewhere", elsewhere["ws"], False),
            ):
                cur.execute(
                    "INSERT INTO service_tokens (name, token_hash, role,"
                    " workspace_id, revoked_at) VALUES (%s, %s, 'operator', %s,"
                    " CASE WHEN %s THEN now() END) RETURNING id",
                    (label, f"listing-{label}", ws, revoked),
                )
                tokens[label] = cur.fetchone()[0]
            # They unlinked Telegram: nothing ties their private chat to them.
            cur.execute(
                "DELETE FROM user_identities WHERE user_id = %s AND provider = 'telegram'",
                (who["user"],),
            )
        conn.commit()
    finally:
        conn.close()
    listing, _delete, _erase = _runbook_blocks()

    tokens_sql, chats_sql = _for(listing, who["user"])
    listed = {row[0]: row[-1] for row in _all(world, tokens_sql)}  # -1: theirs
    chats = {row[0] for row in _all(world, chats_sql)}
    _end_binding(world, who["dm"])
    chats_after_it_ended = {row[0] for row in _all(world, chats_sql)}

    assert listed[tokens["unattributed"]] is True
    assert listed[tokens["elsewhere"]] is False
    assert not set(listed) & {tokens["revoked"], who["token"]}
    assert who["dm"] in chats & chats_after_it_ended
    assert not (chats | chats_after_it_ended) & set(who["controls"])


def test_an_owner_is_refused_while_their_workspace_exists(world):
    """The delete block for a workspace's owner fails at commit and changes
    nothing: the step the runbook says comes first."""
    chain = seed_workspace_chain(psycopg2.connect(world["owner"]), "runbook-owner")
    _listing, delete, _erase = _runbook_blocks()

    with pytest.raises(psycopg2.Error, match="has no owner at commit"):
        _run(world, _for(delete, chain["user"]))

    assert _one(
        world, "SELECT count(*) FROM users WHERE id = %s", (chain["user"],)
    ) == (1,)


def test_a_person_with_a_finished_story_is_erased_instead(world):
    """The delete is refused for someone who approved a story that has since
    posted; the erase block then leaves a bare, disabled id with nothing that
    signs in, nothing outside `KEEPS` that identifies them, and the finished
    story untouched."""
    chain = seed_workspace_chain(psycopg2.connect(world["owner"]), "runbook-b")
    who = _person(world, chain, "approver")
    # A story they approved that has since posted, born terminal the way only
    # the migration actor may write history.
    conn = psycopg2.connect(world["owner"])
    try:
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO media_items (workspace_id, source_id, content_hash,"
                " file_name, media_kind, provider_file_ref)"
                " VALUES (%s, %s, 'hash-posted', 'p.jpg', 'image', 'ref-posted')"
                " RETURNING id",
                (chain["ws"], chain["src"]),
            )
            media = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO post_intents (workspace_id, ig_account_id,"
                " media_item_id, provider_account_ref, approval_mode,"
                " schedule_slot_at, state, published_via, cap_consumed_on, approved_by_user_id)"
                " VALUES (%s, %s, %s, 'acct-runbook-b', 'manual', now(), 'posted', 'manual', current_date, %s)"
                " RETURNING id",
                (chain["ws"], chain["iga"], media, who["user"]),
            )
            posted = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    _listing, delete, erase = _runbook_blocks()

    with pytest.raises(psycopg2.Error, match="terminal"):
        _run(world, _for(delete, who["user"]))

    neighbour_before = _found(world, who["neighbour"])
    _run(world, _for(erase, who["user"]))

    assert _one(
        world,
        "SELECT primary_email, email_verified_for, email_verified_until, state"
        " FROM users WHERE id = %s",
        (who["user"],),
    ) == (None, None, None, "disabled")
    assert _one(
        world, "SELECT count(*) FROM user_identities WHERE user_id = %s", (who["user"],)
    ) == (0,)
    assert _one(
        world,
        "SELECT count(*) FROM session_tokens WHERE user_id = %s AND revoked_at IS NULL",
        (who["user"],),
    ) == (0,)
    assert _one(
        world,
        "SELECT revoked_at IS NOT NULL FROM service_tokens WHERE id = %s",
        (who["token"],),
    ) == (True,)
    _assert_only_keeps_stay(world, who, neighbour_before)
    assert _one(
        world, "SELECT count(*) FROM oauth_states WHERE user_id = %s", (who["user"],)
    ) == (0,)
    assert _one(
        world,
        "SELECT approved_by_user_id, state FROM post_intents WHERE id = %s",
        (posted,),
    ) == (who["user"], "posted")

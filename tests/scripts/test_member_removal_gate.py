"""workspace member removal: a removal sticks, and a removed admin's tokens go with them.

`fn_member_remove` records the removal and `fn_group_member_seen` honours it:
a removed person seen in the bound group is refused (`removed`) until invited
back, while a person never removed still joins. A workspace service identity
records its minter, and the removal revokes the tokens the removed person
minted (and only those) with the membership.

Both doors run here as the production role (`svc_ingress`) on the replayed
advertised stream, and the removal runs through `workspaces.remove_member`, the
service the command port calls, so the token half is proven in the same
transaction the API uses. invitation legitimacy checks adds the invitations the removed member sent or
was sent: the service revokes the pending ones in that same transaction. The
Google Drive they connected is the command's to end, so those tests run it.
"""

from __future__ import annotations

import asyncio

import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.services.target import (
    commands,
    invitations,
    oauth_states,
    service_tokens,
    workspaces,
)
from tests.scripts.conftest import (
    _scratch,
    as_user,
    async_url,
    execute,
    fetch_one,
    build_world,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

GROUP = "-1000000000090"


@pytest.fixture()
def world(admin_conn, owner_actor):
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        owner_dsn = build_world(db, owner_actor, admin_conn)
        conn = psycopg2.connect(owner_dsn)
        try:
            chain = seed_workspace_chain(conn, "removal")
            with conn.cursor() as cur:
                cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id")
                admin = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (%s, %s, 'admin')",
                    (chain["ws"], admin),
                )
                cur.execute(
                    "INSERT INTO channel_bindings (workspace_id, channel, external_ref)"
                    " VALUES (%s, 'telegram_group', %s)",
                    (chain["ws"], GROUP),
                )
            conn.commit()
        finally:
            conn.close()
        yield {
            "owner_dsn": owner_dsn,
            "ingress": as_user(db, "svc_ingress"),
            "ws": str(chain["ws"]),
            "owner": str(chain["user"]),
            "admin": str(admin),
        }
    finally:
        gen.close()


def _seen(dsn: str, user: str) -> str:
    conn = psycopg2.connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT o_outcome FROM fn_group_member_seen('telegram_group', %s, %s)",
                (GROUP, user),
            )
            outcome = cur.fetchone()[0]
        conn.commit()
        return outcome
    finally:
        conn.close()


async def _in_tenant(dsn: str, ws: str, actor: str, work):
    engine = create_async_engine(async_url(dsn))
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.tenant_id', :ws, true),"
                    " set_config('app.actor_kind', 'user', true),"
                    " set_config('app.actor_user_id', :u, true),"
                    " set_config('app.channel', 'web', true)"
                ),
                {"ws": ws, "u": actor},
            )
            return await work(conn)
    finally:
        await engine.dispose()


def _remove(world, user: str) -> str:
    return asyncio.run(
        _in_tenant(
            world["ingress"],
            world["ws"],
            world["owner"],
            lambda conn: workspaces.remove_member(
                conn, workspace_id=world["ws"], user_id=user, by_user_id=world["owner"]
            ),
        )
    )


def _is_member(world, user: str) -> bool:
    async def read(conn):
        result = await conn.execute(
            text(
                "SELECT 1 FROM workspace_members"
                " WHERE workspace_id = :ws AND user_id = :u"
            ),
            {"ws": world["ws"], "u": user},
        )
        return result.first() is not None

    return asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], read))


def test_a_removed_member_is_not_re_added_by_speaking_in_the_group(world):
    assert _remove(world, world["admin"]) == "admin"
    assert not _is_member(world, world["admin"])

    assert _seen(world["ingress"], world["admin"]) == "removed"
    assert not _is_member(world, world["admin"])


def test_someone_never_removed_still_joins_through_the_group(world):
    # a fresh person, seen in the group for the first time
    seed = psycopg2.connect(world["ingress"])
    try:
        with seed.cursor() as cur:
            cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id")
            newcomer = str(cur.fetchone()[0])
        seed.commit()
    finally:
        seed.close()
    assert _seen(world["ingress"], newcomer) == "joined"
    assert _is_member(world, newcomer)


def test_the_removed_admins_service_tokens_are_revoked_with_the_membership(world):
    async def mint(conn):
        _, mine = await service_tokens.mint(
            conn,
            name="theirs",
            role="readonly",
            workspace_id=world["ws"],
            created_by_user_id=world["admin"],
        )
        _, other = await service_tokens.mint(
            conn,
            name="the owners",
            role="readonly",
            workspace_id=world["ws"],
            created_by_user_id=world["owner"],
        )
        return str(mine["id"]), str(other["id"])

    theirs, owners = asyncio.run(
        _in_tenant(world["ingress"], world["ws"], world["owner"], mint)
    )
    _remove(world, world["admin"])

    async def states(conn):
        rows = await service_tokens.list_for_workspace(conn, workspace_id=world["ws"])
        return {str(r["id"]): r["revoked_at"] is not None for r in rows}

    revoked = asyncio.run(
        _in_tenant(world["ingress"], world["ws"], world["owner"], states)
    )
    assert revoked == {theirs: True, owners: False}


def _admitted(world, email: str) -> bool:
    return fetch_one(world["ingress"], "SELECT fn_signup_admitted(%s)", (email,))[0]


def test_the_removed_members_pending_invitations_are_revoked_with_them(world):
    """invitation legitimacy checks: what the removed admin sent and nobody has used yet is
    revoked in the removal's transaction, so it neither admits a new account
    (`fn_signup_admitted`) nor can be accepted; the owner's invitation and the
    removed admin's already-accepted one are left as they were."""
    sent = {
        "theirs@example.com": (world["admin"], "pending"),
        "used@example.com": (world["admin"], "accepted"),
        "owners@example.com": (world["owner"], "pending"),
    }

    async def invite(conn):
        for email, (by, state) in sent.items():
            await conn.execute(
                text(
                    "INSERT INTO workspace_invitations (workspace_id, token_hash,"
                    " delivery_channel, email, state, expires_at, invited_by_user_id)"
                    " VALUES (:ws, :h, 'email', :e, :s, now() + interval '7 days',"
                    " CAST(:by AS uuid))"
                ),
                {"ws": world["ws"], "h": email, "e": email, "s": state, "by": by},
            )

    asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], invite))
    assert _admitted(world, "theirs@example.com")

    _remove(world, world["admin"])

    async def states(conn):
        rows = await conn.execute(
            text(
                "SELECT email, state FROM workspace_invitations WHERE workspace_id = :ws"
            ),
            {"ws": world["ws"]},
        )
        return dict(rows.all())

    assert asyncio.run(
        _in_tenant(world["ingress"], world["ws"], world["owner"], states)
    ) == {
        "theirs@example.com": "revoked",
        "used@example.com": "accepted",
        "owners@example.com": "pending",
    }
    assert not _admitted(world, "theirs@example.com")
    assert _admitted(world, "owners@example.com")


def test_the_invitations_addressed_to_the_removed_person_are_revoked_too(world):
    """An invitation to the removed person, by email or by Telegram id, is
    revoked with the removal: the accept door would refuse it anyway (invitation legitimacy checks), and
    a pending one would hold `uq_invite_live` against the fresh invitation that
    is meant to bring them back. That fresh invitation, to the same address,
    is sent and accepted."""
    address, tg = "Removed.Admin@example.com", 424242
    execute(
        world["owner_dsn"],
        "UPDATE users SET primary_email = %s, email_verified_for = %s,"
        " email_verified_until = now() - interval '1 minute' WHERE id = %s",
        (address, address, world["admin"]),
    )
    execute(
        world["owner_dsn"],
        "INSERT INTO user_identities (user_id, provider, external_id)"
        " VALUES (%s, 'telegram', %s)",
        (world["admin"], str(tg)),
    )

    async def invite(conn):
        await conn.execute(
            text(
                "INSERT INTO workspace_invitations (workspace_id, token_hash,"
                " delivery_channel, email, expires_at, invited_by_user_id)"
                " VALUES (:ws, 'to-email', 'email', :e, now() + interval '7 days',"
                " CAST(:by AS uuid))"
            ),
            {"ws": world["ws"], "e": address.lower(), "by": world["owner"]},
        )
        await conn.execute(
            text(
                "INSERT INTO workspace_invitations (workspace_id, token_hash,"
                " delivery_channel, invited_tg_user_id, expires_at,"
                " invited_by_user_id)"
                " VALUES (:ws, 'to-telegram', 'telegram', :tg,"
                " now() + interval '7 days', CAST(:by AS uuid))"
            ),
            {"ws": world["ws"], "tg": tg, "by": world["owner"]},
        )

    asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], invite))
    # The same person's invitation to another workspace is not this removal's.
    conn = psycopg2.connect(world["owner_dsn"])
    try:
        other = seed_workspace_chain(conn, "removal-other")
    finally:
        conn.close()
    execute(
        world["owner_dsn"],
        "INSERT INTO workspace_invitations (workspace_id, token_hash,"
        " delivery_channel, email, expires_at, invited_by_user_id)"
        " VALUES (%s, 'elsewhere', 'email', %s, now() + interval '7 days', %s)",
        (other["ws"], address.lower(), other["user"]),
    )
    _remove(world, world["admin"])

    async def states(conn):
        rows = await conn.execute(
            text(
                "SELECT token_hash, state FROM workspace_invitations"
                " WHERE workspace_id = :ws"
            ),
            {"ws": world["ws"]},
        )
        return dict(rows.all())

    assert asyncio.run(
        _in_tenant(world["ingress"], world["ws"], world["owner"], states)
    ) == {"to-email": "revoked", "to-telegram": "revoked"}
    assert fetch_one(
        world["owner_dsn"],
        "SELECT state FROM workspace_invitations WHERE token_hash = 'elsewhere'",
    ) == ("pending",)

    async def reinvite(conn):
        _, token = await invitations.create(
            conn,
            workspace_id=world["ws"],
            invited_by_user_id=world["owner"],
            email=address,
        )
        return token

    token = asyncio.run(
        _in_tenant(world["ingress"], world["ws"], world["owner"], reinvite)
    )

    async def accept(conn):
        return await invitations.accept(
            conn, token=token, user_id=world["admin"], channel="web"
        )

    # Removal retires the old invitation even with expired proof. Accepting
    # the new invitation still requires current proof for the same address.
    with pytest.raises(invitations.InvitationRefused):
        asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], accept))
    execute(
        world["owner_dsn"],
        "UPDATE users SET email_verified_until = now() + interval '15 minutes' WHERE id = %s",
        (world["admin"],),
    )
    out = asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], accept))
    assert out["role"] == "member"
    assert _is_member(world, world["admin"])


def _as_owner(world, work):
    return asyncio.run(_in_tenant(world["ingress"], world["ws"], world["owner"], work))


def _connect_drive(world, granted_by: str) -> None:
    """The workspace's Google Drive grant, given by *granted_by*; the seeded
    source is its folder."""
    execute(
        world["owner_dsn"],
        "SET app.actor_kind = 'migration';"
        " INSERT INTO oauth_credentials (workspace_id, provider, encrypted_payload,"
        " state, granted_by_user_id) VALUES (%s, 'gdrive', 'sealed', 'active', %s)",
        (world["ws"], granted_by),
    )


def _drive(world) -> tuple[str, str]:
    """How the grant and its folder stand."""
    return fetch_one(
        world["owner_dsn"],
        "SELECT c.state, s.state FROM oauth_credentials c"
        " JOIN media_sources s ON s.workspace_id = c.workspace_id"
        " WHERE c.workspace_id = %s AND c.provider = 'gdrive' AND s.provider = 'gdrive'",
        (world["ws"],),
    )


def _command_remove(world, user: str):
    command = commands.Command(
        kind="remove_member",
        workspace_id=world["ws"],
        actor_user_id=world["owner"],
        channel="web",
        args={"user_id": user},
    )
    return _as_owner(
        world, lambda conn: commands.REGISTRY["remove_member"](conn, command)
    )


def test_the_drive_the_removed_person_connected_is_disconnected(world):
    _connect_drive(world, world["admin"])
    members = _as_owner(
        world, lambda conn: workspaces.list_members(conn, workspace_id=world["ws"])
    )
    assert {str(m["user_id"]): m["connected_drive"] for m in members} == {
        world["owner"]: False,
        world["admin"]: True,
    }

    result = _command_remove(world, world["admin"])

    assert result.data == {
        "user_id": world["admin"],
        "removed_role": "admin",
        "drive_disconnected": True,
    }
    assert _drive(world) == ("revoked", "paused")
    assert fetch_one(
        world["owner_dsn"],
        "SELECT count(*) FROM audit_events WHERE workspace_id = %s"
        " AND detail->>'event' = 'manual_withdrawal_required'",
        (world["ws"],),
    ) == (1,)


def test_a_drive_somebody_else_connected_stays(world):
    _connect_drive(world, world["owner"])
    result = _command_remove(world, world["admin"])
    assert result.data["drive_disconnected"] is False
    assert _drive(world) == ("active", "active")


def test_a_drive_connection_still_being_made_ends_with_its_person_only(world):
    """Google has answered, and the callback waits to write the grant: the
    removed person's must not land, another admin's still may."""
    for person in ("admin", "owner"):
        execute(
            world["owner_dsn"],
            "INSERT INTO oauth_states (state, user_id, workspace_id, purpose, provider,"
            " reconnect_target, expires_at, consumed_at) VALUES (%s, %s, %s, 'connect',"
            " 'gdrive', %s, now() + interval '10 minutes', now())",
            (person, world[person], world["ws"], world["ws"]),
        )
    _command_remove(world, world["admin"])

    async def may_land(conn):
        return {
            person: await oauth_states.connect_state_current(
                conn, state=person, workspace_id=world["ws"]
            )
            for person in ("admin", "owner")
        }

    assert _as_owner(world, may_land) == {"admin": False, "owner": True}

"""The gate, literally, through the real app, AS THE PRODUCTION ROLE.

It reads *"an approval completed web-only passes end-to-end."* This drives
exactly that against the replayed target schema, connected as `svc_ingress`
— the role the API runs as — because a gate run as the owner would bypass
every RLS policy and prove the SQL rather than the deployment:

    sign in (cold Google subject, exchange stubbed) → /me → create a workspace
    → read it back → an awaiting_approval intent appears in the list →
    approve is refused in manual mode by name → settings_change flips
    api_publishing_enabled → approve enqueues publish_pipeline → the replay
    is acknowledged without re-execution → a second cold user sees 404, not
    403 → sign-out revokes.

No Telegram binding exists at any point. The provider call is the only stub
(`google_oidc.exchange_code` returns an unsigned token whose nonce is the
state's); everything else — oauth_states, session_tokens, command_dedup,
rate_counters, the audit triggers, the intent guard — is the real thing.

The membership class measures the tenth door (`fn_memberships_for_caller`) under this role: the
membership list — a cross-tenant question `p_tenant` cannot serve — answers
through `fn_memberships_for_caller()`, is the caller's alone, and reads
empty when no caller is claimed.
"""

from __future__ import annotations

import asyncio

import psycopg2
import pytest
from sqlalchemy import text

from tests.scripts.conftest import (
    _scratch,
    as_user,
    fetch_one,
    build_world,
    seed_intent_chain,
)
from tests.src.api import conftest as api_conftest
from tests.src.api.conftest import api_client, publishing_workspace, sign_in

#: The configured sign-in world, registered here as a fixture by assignment.
google_configured = api_conftest.google_configured

pytestmark = [pytest.mark.integration, pytest.mark.slow]


@pytest.fixture(scope="module")
def world(admin_conn, owner_actor):
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        stream = build_world(db, owner_actor, admin_conn)
        yield {"stream": stream, "ingress": as_user(db, "svc_ingress")}
    finally:
        gen.close()


def _run(coro):
    return asyncio.run(coro)


def _seed_intent(
    dsn: str,
    workspace_id: str,
    tag: str,
    origin: str | None = None,
    repeat: tuple | None = None,
    login_state: str = "active",
) -> str:
    """Fixture data INTO an API-created workspace, as the migration actor —
    the suite's one spelling of the chain, with the state the gate reads, and
    a planned story's rule as its four columns when *repeat* is given:
    `(unit, every, days, at)`. Its account's Instagram login is in
    *login_state*."""
    conn = psycopg2.connect(dsn)
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            chain = seed_intent_chain(
                cur, workspace_id, tag, state="awaiting_approval", origin=origin
            )
            # the account column the queue renders: a handle to read back
            cur.execute(
                "UPDATE ig_accounts SET handle = %s WHERE id = %s",
                (f"@{tag}_acct", str(chain["iga"])),
            )
            # `approve` refuses a post without a usable Instagram token
            # (`not_connected`); the API workspace this gate flips to
            # api_publishing is connected, as the real one is.
            cur.execute(
                "INSERT INTO oauth_credentials (workspace_id, ig_account_id,"
                " provider, encrypted_payload, state)"
                " VALUES (%s, %s, 'ig_login', 'ciphertext', %s)",
                (workspace_id, str(chain["iga"]), login_state),
            )
            if repeat:
                cur.execute(
                    "UPDATE post_intents SET (repeat_unit, repeat_every, repeat_days,"
                    " repeat_at) = (%s, %s, %s, %s) WHERE id = %s",
                    (*repeat, str(chain["intent"])),
                )
        conn.commit()
        return str(chain["intent"])
    finally:
        conn.close()


def test_web_only_approval_as_svc_ingress(world, google_configured, monkeypatch):
    async def main():
        async with api_client(world["ingress"]) as (client, engine):
            # subject gate: the app really runs as the production role
            async with engine.connect() as conn:
                who = (await conn.execute(text("SELECT current_user"))).scalar()
                assert who == "svc_ingress", who

            owner = await sign_in(
                client, monkeypatch, sub="sub-owner", email="Owner@Example.test"
            )
            me = await client.get("/api/v1/me", headers=owner)
            assert me.status_code == 200, me.text
            assert me.json()["user"]["primary_email"] == "owner@example.test"
            assert [i["provider"] for i in me.json()["user"]["identities"]] == [
                "google"
            ]
            owner_id = me.json()["user"]["id"]

            created = await client.post(
                "/api/v1/workspaces",
                json={"name": "Gate", "tz": "America/New_York"},
                headers={**owner, "Idempotency-Key": "create-1"},
            )
            assert created.status_code == 201, created.text
            ws = created.json()["workspace_id"]
            replay = await client.post(
                "/api/v1/workspaces",
                json={"name": "Gate", "tz": "America/New_York"},
                headers={**owner, "Idempotency-Key": "create-1"},
            )
            assert (replay.status_code, replay.json()) == (200, {"outcome": "replayed"})

            # A time zone the database doesn't know refuses the whole create, its
            # key included: the site then asks again under it, without one.
            no_zone = {**owner, "Idempotency-Key": "create-2"}
            refused = await client.post(
                "/api/v1/workspaces",
                json={"name": "No zone", "tz": "Mars/Olympus_Mons"},
                headers=no_zone,
            )
            assert refused.status_code == 400, refused.text
            assert refused.json()["reason"] == "invalid_args"
            second = await client.post(
                "/api/v1/workspaces", json={"name": "No zone"}, headers=no_zone
            )
            assert second.status_code == 201, second.text
            on_utc = await client.get(
                f"/api/v1/workspaces/{second.json()['workspace_id']}", headers=owner
            )
            assert on_utc.json()["tz"] == "UTC"

            got = await client.get(f"/api/v1/workspaces/{ws}", headers=owner)
            assert got.status_code == 200, got.text
            assert got.json()["name"] == "Gate"
            assert got.json()["tz"] == "America/New_York"
            assert got.json()["api_publishing_enabled"] is False
            # A new workspace carries the column's own default.
            assert got.json()["approval_mode"] == "manual"
            members = await client.get(
                f"/api/v1/workspaces/{ws}/members", headers=owner
            )
            assert [(m["user_id"], m["role"]) for m in members.json()["members"]] == [
                (owner_id, "owner")
            ]

            intent_id = _seed_intent(world["stream"], ws, "gate")
            pending = await client.get(
                f"/api/v1/workspaces/{ws}/intents?state=awaiting_approval",
                headers=owner,
            )
            assert pending.status_code == 200, pending.text
            assert [i["id"] for i in pending.json()["intents"]] == [intent_id]
            # the queue's account column rides the intent row
            assert pending.json()["intents"][0]["account_handle"] == "@gate_acct"

            approve_url = f"/api/v1/workspaces/{ws}/commands/approve"
            manual = await client.post(
                approve_url,
                json={"intent_id": intent_id},
                headers={**owner, "Idempotency-Key": "approve-0"},
            )
            assert manual.status_code == 409, manual.text
            assert manual.json()["reason"] == "manual_mode"

            # Manual mode's own tap, through the real route: a second
            # intent is marked posted by hand and terminalizes with no job.
            by_hand = _seed_intent(world["stream"], ws, "byhand")
            marked = await client.post(
                f"/api/v1/workspaces/{ws}/commands/mark_posted",
                json={"intent_id": by_hand},
                headers={**owner, "Idempotency-Key": f"mark_posted:{by_hand}"},
            )
            assert marked.status_code == 200, marked.text
            assert marked.json() == {
                "outcome": "executed",
                "intent_id": by_hand,
                "state": "posted",
                "published_via": "manual",
            }
            assert fetch_one(
                world["stream"],
                "SELECT state, published_via FROM post_intents WHERE id = %s",
                (by_hand,),
            ) == ("posted", "manual")

            bad = await client.post(
                f"/api/v1/workspaces/{ws}/commands/settings_change",
                json={"settings": {"tz": "Mars/Olympus_Mons"}},
                headers={**owner, "Idempotency-Key": "settings-0"},
            )
            assert bad.status_code == 400, (
                bad.text
            )  # the CHECK refused it, as invalid_args
            assert bad.json()["reason"] == "invalid_args"

            flipped = await client.post(
                f"/api/v1/workspaces/{ws}/commands/settings_change",
                json={"settings": {"api_publishing_enabled": True}},
                headers={**owner, "Idempotency-Key": "settings-1"},
            )
            assert flipped.status_code == 200, flipped.text

            approved = await client.post(
                approve_url,
                json={"intent_id": intent_id},
                headers={**owner, "Idempotency-Key": "approve-1"},
            )
            assert approved.status_code == 202, approved.text
            assert approved.json()["job"] == "publish_pipeline"

            again = await client.post(
                approve_url,
                json={"intent_id": intent_id},
                headers={**owner, "Idempotency-Key": "approve-1"},
            )
            assert (again.status_code, again.json()) == (200, {"outcome": "replayed"})
            reused = await client.post(
                approve_url,
                json={"intent_id": intent_id, "extra": 1},
                headers={**owner, "Idempotency-Key": "approve-1"},
            )
            assert reused.status_code == 409, reused.text

            # ground truth, read as the owner
            assert fetch_one(
                world["stream"],
                "SELECT state FROM post_intents WHERE id = %s",
                (intent_id,),
            ) == ("approved",)
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM jobs WHERE workspace_id = %s AND kind = 'publish_pipeline'",
                (ws,),
            ) == (1,)
            # create-1, create-2, settings-1, approve-1, mark_posted:<by_hand>,
            # and NEITHER approve-0 NOR settings-0, nor create-2 twice: a
            # refused command rolled back with its dedup row, so its key is
            # free to retry. That is the one-transaction property, measured.
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM command_dedup WHERE channel = 'web'",
            ) == (5,)

    _run(main())


def test_a_second_user_sees_404_not_403_and_signout_revokes(
    world, google_configured, monkeypatch
):
    async def main():
        async with api_client(world["ingress"]) as (client, _):
            owner = await sign_in(
                client, monkeypatch, sub="sub-a", email="a@example.test"
            )
            created = await client.post(
                "/api/v1/workspaces",
                json={"name": "A"},
                headers={**owner, "Idempotency-Key": "a-create"},
            )
            ws = created.json()["workspace_id"]

            other = await sign_in(
                client, monkeypatch, sub="sub-b", email="b@example.test"
            )
            assert (
                await client.get(f"/api/v1/workspaces/{ws}", headers=other)
            ).status_code == 404
            denied = await client.post(
                f"/api/v1/workspaces/{ws}/commands/rename_workspace",
                json={"name": "Stolen"},
                headers={**other, "Idempotency-Key": "b-rename"},
            )
            assert denied.status_code == 404, denied.text
            assert (await client.get(f"/api/v1/workspaces/{ws}", headers=owner)).json()[
                "name"
            ] == "A"

            out = await client.post("/auth/signout", headers=other)
            assert out.status_code == 200
            assert (await client.get("/api/v1/me", headers=other)).status_code == 401

    _run(main())


class TestMembershipListingUnderTheProductionRole:
    """The tenth door, measured as `svc_ingress`: the list answers, it is the
    CALLER's list and nobody else's, and a caller that claimed nothing reads
    nothing — the failure direction is closed, not open."""

    def test_the_creator_lists_their_workspace_and_only_theirs(
        self, world, google_configured, monkeypatch
    ):
        async def main():
            async with api_client(world["ingress"]) as (client, ingress):
                a = await sign_in(
                    client, monkeypatch, sub="sub-list-a", email="la@example.test"
                )
                b = await sign_in(
                    client, monkeypatch, sub="sub-list-b", email="lb@example.test"
                )
                made_a = await client.post(
                    "/api/v1/workspaces",
                    json={"name": "A"},
                    headers={**a, "Idempotency-Key": "la-1"},
                )
                made_b = await client.post(
                    "/api/v1/workspaces",
                    json={"name": "B"},
                    headers={**b, "Idempotency-Key": "lb-1"},
                )
                ws_a, ws_b = (
                    made_a.json()["workspace_id"],
                    made_b.json()["workspace_id"],
                )

                listed = await client.get("/api/v1/workspaces", headers=a)
                assert listed.status_code == 200, listed.text
                assert [(w["id"], w["role"]) for w in listed.json()["workspaces"]] == [
                    (ws_a, "owner")
                ]
                whoami = await client.get("/api/v1/me", headers=a)
                assert [w["id"] for w in whoami.json()["workspaces"]] == [ws_a]
                assert [
                    w["id"]
                    for w in (await client.get("/api/v1/workspaces", headers=b)).json()[
                        "workspaces"
                    ]
                ] == [ws_b]

                # The door with no caller claimed: nothing, never everything.
                async with ingress.connect() as conn:
                    who = (await conn.execute(text("SELECT current_user"))).scalar()
                    assert who == "svc_ingress"
                    unclaimed = (
                        await conn.execute(
                            text("SELECT count(*) FROM fn_memberships_for_caller()")
                        )
                    ).scalar()
                    assert unclaimed == 0

        _run(main())


def test_a_planned_story_is_approved_through_the_web_route_by_its_person(
    world, google_configured, monkeypatch
):
    """`post_intents.origin` lets only a person approve a planned story. The web route is a
    person: the session principal opens the tenant as `user` with the
    signed-in id (`principal.open_tenant`), so the trigger admits it, and the
    audit row names who approved."""

    async def main():
        async with api_client(world["ingress"]) as (client, engine):
            owner, owner_id, ws = await publishing_workspace(
                client, monkeypatch, tag="web-planned"
            )
            intent_id = _seed_intent(world["stream"], ws, "planned", origin="planned")
            assert fetch_one(
                world["stream"],
                "SELECT origin, state FROM post_intents WHERE id = %s",
                (intent_id,),
            ) == ("planned", "awaiting_approval"), "positive control: a planned card"

            approved = await client.post(
                f"/api/v1/workspaces/{ws}/commands/approve",
                json={"intent_id": intent_id},
                headers={**owner, "Idempotency-Key": "approve-planned"},
            )
            assert approved.status_code == 202, approved.text
            assert fetch_one(
                world["stream"],
                "SELECT state FROM post_intents WHERE id = %s",
                (intent_id,),
            ) == ("approved",)
            assert fetch_one(
                world["stream"],
                "SELECT actor_kind, actor_user_id::text, channel FROM audit_events"
                " WHERE entity_id = %s AND to_state = 'approved'",
                (intent_id,),
            ) == ("user", owner_id, "web")

    _run(main())


def test_the_queue_read_carries_a_planned_storys_rule(
    world, google_configured, monkeypatch
):
    """The web's Queue reads a repeating story's rule through the route,
    as the production role reads it: `repeat`, in the rule's one shape
    (`intent_ledger.repeat_sql`), and null on a story with no rule."""

    async def main():
        async with api_client(world["ingress"]) as (client, engine):
            owner, _owner_id, ws = await publishing_workspace(
                client, monkeypatch, tag="web-repeat"
            )
            planned = _seed_intent(
                world["stream"],
                ws,
                "repeat",
                origin="planned",
                repeat=("week", 1, [1, 4], "16:07"),
            )
            cadence = _seed_intent(world["stream"], ws, "once")

            read = await client.get(
                f"/api/v1/workspaces/{ws}/intents?state=awaiting_approval",
                headers=owner,
            )
            assert read.status_code == 200, read.text
            rules = {row["id"]: row["repeat"] for row in read.json()["intents"]}
            assert rules == {
                planned: {"unit": "week", "every": 1, "days": [1, 4], "at": "16:07"},
                cadence: None,
            }

    _run(main())


@pytest.mark.parametrize("login_state", ["expired", "revoked"])
def test_approve_is_refused_not_connected_when_the_login_is_not_active(
    world, google_configured, monkeypatch, login_state
):
    """`approve`'s precondition is a working Instagram login, the one
     spelling the serve step's rules read too (`ig_credentials.usable_login_sql`,
    ). A login in any state but `active` is none, so the web's approve is
     refused `not_connected` and writes nothing, its dedup row included. A story
     beside it whose login is active is approved, so the login's state is what
     refused it."""

    async def main():
        async with api_client(world["ingress"]) as (client, _):
            owner, _owner_id, ws = await publishing_workspace(
                client, monkeypatch, tag=f"web-{login_state}"
            )
            approve_url = f"/api/v1/workspaces/{ws}/commands/approve"
            dead = _seed_intent(
                world["stream"], ws, f"dead-{login_state}", login_state=login_state
            )
            key = f"approve-dead-{login_state}"
            refused = await client.post(
                approve_url,
                json={"intent_id": dead},
                headers={**owner, "Idempotency-Key": key},
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["reason"] == "not_connected"
            assert fetch_one(
                world["stream"],
                "SELECT state FROM post_intents WHERE id = %s",
                (dead,),
            ) == ("awaiting_approval",)
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM jobs WHERE payload->>'intent_id' = %s",
                (dead,),
            ) == (0,)
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM audit_events"
                " WHERE entity_id = %s AND to_state = 'approved'",
                (dead,),
            ) == (0,)
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM command_dedup WHERE external_ref = %s",
                (key,),
            ) == (0,), "a refused command rolls its dedup row back"

            live = _seed_intent(world["stream"], ws, f"live-{login_state}")
            live_key = f"approve-live-{login_state}"
            approved = await client.post(
                approve_url,
                json={"intent_id": live},
                headers={**owner, "Idempotency-Key": live_key},
            )
            assert approved.status_code == 202, approved.text
            assert fetch_one(
                world["stream"],
                "SELECT count(*) FROM command_dedup WHERE external_ref = %s",
                (live_key,),
            ) == (1,), "the control: an accepted command keeps its dedup row"

    _run(main())

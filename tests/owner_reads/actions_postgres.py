"""Run explicitly with --noconftest on the private, socket-only owner fixture."""

import asyncio
import time
from dataclasses import replace
from datetime import UTC, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.api import owner_release
from src.services.target import owner_actions as actions, owner_reads as reads
from src.services.target.owner_connections import PostgresAccess, handle_hash
from src.services.target.owner_oauth import IssuerProfile, TimedReply
from tests.owner_reads import postgres

cluster = postgres.cluster
store = postgres.store
pytestmark = pytest.mark.asyncio


@pytest.fixture
async def owner(store, cluster):
    person = postgres.seed(cluster.admin, owner=True)
    selection = owner_release.selection(
        postgres.private_enrollment(person.actor.user_id, person.studio, "sd3")
    )
    profile = IssuerProfile.hosted(selection)
    access = PostgresAccess(
        store.engine, clients=profile.read_clients, enrollment=selection
    )
    try:
        yield access, person
    finally:
        # Leave the read fixture's no-admission assertion intact for all other
        # users and workspaces. Only these synthetic connection principals go.
        with cluster.admin.begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM command_dedup d USING owner_read_connections c"
                    " WHERE c.workspace_id=:ws AND d.principal='owner:'||c.audience||':'||c.id::text"
                ),
                {"ws": person.studio},
            )


async def connect(
    owner, audience="mcp", *, chat=True, permission="settings:change", publishing=False
):
    access, p = owner
    client = next(c for c in access.clients if c.audience == audience)
    scopes = frozenset(op.scope for op in reads.INSPECTION_CATALOG) | {
        "changes:review",
        permission,
    }
    if publishing:
        scopes |= {"publishing:control"}
    if chat:
        scopes |= {"changes:confirm"}
    request = await access.begin_setup(p.actor, p.studio, client, scopes)
    grant = await access.bind(p.actor, request, digest=handle_hash(uuid4().hex))
    assert grant and grant.contract == "sd6"
    return grant


async def preview(access, grant, value="6000"):
    result = await actions.perform(
        access,
        grant,
        "preview_settings",
        {"setting": "approval_ttl_minutes", "value": value},
    )
    assert result["state"] == "pending"
    return result


def key(review):
    return {"change_ref": review["change_ref"]}


def evidence(cluster, grant):
    with cluster.admin.connect() as db:
        return db.execute(
            text(
                "SELECT approval_ttl_minutes,"
                " (SELECT count(*) FROM command_dedup WHERE principal=:principal),"
                " (SELECT count(*) FROM audit_events WHERE workspace_id=:ws"
                " AND actor_user_id=:actor AND detail->>'event'='owner_command'"
                " AND detail->>'audience'=:audience)"
                " FROM workspaces WHERE id=:ws"
            ),
            {
                "ws": grant.workspace_id,
                "actor": grant.user_id,
                "audience": grant.client.audience,
                "principal": f"owner:{grant.client.audience}:{grant.ref}",
            },
        ).one()


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_raced_accept_and_lost_reply_replay_exactly_once(
    owner, cluster, audience
):
    access, p = owner
    grant = await connect(owner, audience)
    pending = await preview(access, grant)
    assert evidence(cluster, grant) == (None, 0, 0)
    first, second = await asyncio.gather(
        actions.perform(access, grant, "apply_change", key(pending)),
        actions.browser_decide(
            access, p.actor, p.studio, grant.ref, pending["change_ref"], "apply"
        ),
    )
    assert first == second == pending | {"state": "verified"}
    assert type(first) is dict and isinstance(second, TimedReply)
    assert second.deadline > time.monotonic()
    # Recover after the reply was lost, including after a credential rotation.
    await access.engine.dispose()
    next_grant = await access.bind(p.actor, grant, digest=handle_hash(uuid4().hex))
    assert (
        await actions.perform(access, next_grant, "change_status", key(pending))
        == first
    )
    assert (
        await actions.perform(access, next_grant, "apply_change", key(pending)) == first
    )
    assert evidence(cluster, grant) == (6000, 1, 1)


async def test_browser_only_subject_and_history_after_revocation(owner, cluster):
    access, p = owner
    grant = await connect(owner, chat=False)
    sibling = await connect(owner, "cli")
    pending = await preview(access, grant)
    assert pending["confirmation"] == "browser"
    assert await actions.browser_list(access, p.actor, p.studio, grant.ref) == {
        "changes": [pending]
    }
    with pytest.raises(PermissionError):
        await actions.perform(access, grant, "apply_change", key(pending))
    with pytest.raises(PermissionError):
        await actions.browser_decide(
            access, p.peer, p.studio, grant.ref, pending["change_ref"], "apply"
        )
    with pytest.raises(PermissionError):
        await actions.browser_list(access, p.actor, p.gallery, grant.ref)
    for op in ("change_status", "apply_change", "decline_change"):
        with pytest.raises(LookupError):
            await actions.perform(access, sibling, op, key(pending))
    receipt = await actions.browser_decide(
        access, p.actor, p.studio, grant.ref, pending["change_ref"], "apply"
    )
    assert receipt == pending | {"state": "verified"}
    assert (
        await actions.perform(access, grant, "change_status", key(pending)) == receipt
    )
    with pytest.raises(LookupError):
        await actions.perform(access, sibling, "change_status", key(pending))
    # A busy connection must still have an exact route to its older receipt.
    for _ in range(21):
        pending = await preview(access, grant, "6001")
    assert await access.revoke(p.actor, p.studio, grant.ref)
    recent = await actions.browser_list(access, p.actor, p.studio, grant.ref)
    assert isinstance(recent, TimedReply) and recent.deadline > time.monotonic()
    assert len(recent["changes"]) == 20 and receipt not in recent["changes"]
    assert recent["changes"][0] == pending | {"state": "stale"}
    exact = await actions.browser_list(
        access, p.actor, p.studio, grant.ref, **key(receipt)
    )
    assert exact == {"changes": [receipt]} and exact.deadline > time.monotonic()
    assert await actions.browser_list(
        access, p.actor, p.studio, sibling.ref, **key(receipt)
    ) == {"changes": []}
    with pytest.raises(PermissionError):
        await actions.browser_decide(
            access, p.actor, p.studio, grant.ref, pending["change_ref"], "apply"
        )
    assert evidence(cluster, grant) == (6000, 1, 1)


async def test_two_clients_and_competing_workspace_edit(owner, cluster):
    access, _ = owner
    grants = await asyncio.gather(connect(owner), connect(owner, "cli"))
    requests = [
        await preview(access, g, v)
        for g, v in zip(grants, ("6000", "6001"), strict=True)
    ]
    results = await asyncio.gather(
        *(
            actions.perform(access, g, "apply_change", key(r))
            for g, r in zip(grants, requests, strict=True)
        )
    )
    assert sorted(r["state"] for r in results) == ["stale", "verified"]
    assert sum(evidence(cluster, g)[1] for g in grants) == 1


@pytest.mark.parametrize("second", ["apply", "decline"])
async def test_decline_is_final(owner, cluster, second):
    access, p = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    receipt = await actions.perform(access, grant, "decline_change", key(request))
    assert receipt == request | {"state": "declined"}
    assert (
        await actions.browser_decide(
            access, p.actor, p.studio, grant.ref, request["change_ref"], second
        )
        == receipt
    )
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_apply_and_decline_converge(owner, cluster):
    access, _ = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    first, second = await asyncio.gather(
        *(
            actions.perform(access, grant, op, key(request))
            for op in ("decline_change", "apply_change")
        )
    )
    assert first == second
    assert (
        evidence(cluster, grant)
        == {"verified": (6000, 1, 1), "declined": (None, 0, 0)}[first["state"]]
    )


@pytest.mark.parametrize(
    "event", ["rotate", "narrow", "expire", "role", "session", "stop", "revoke"]
)
async def test_pending_execution_loses_authority(owner, cluster, event):
    access, p = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    if event in ("rotate", "narrow"):
        scopes = (
            grant.scopes if event == "rotate" else grant.scopes - {"changes:confirm"}
        )
        current = await access.bind(
            p.actor, grant, digest=handle_hash(uuid4().hex), scopes=scopes
        )
        assert (await actions.perform(access, current, "change_status", key(request)))[
            "state"
        ] == "stale"
        assert (
            await actions.browser_decide(
                access, p.actor, p.studio, current.ref, request["change_ref"], "apply"
            )
        )["state"] == "stale"
    elif event == "stop":
        await access.stop(p.actor)
    elif event == "revoke":
        await access.revoke(p.actor, p.studio, grant.ref)
    else:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            args = {
                "ws": p.studio,
                "u": p.actor.user_id,
                "peer": p.peer.user_id,
                "id": p.actor.id,
                **key(request),
            }
            if event == "session":
                db.execute(
                    text(
                        "UPDATE session_tokens SET expires_at=clock_timestamp() WHERE id=:id"
                    ),
                    args,
                )
            elif event == "role":
                db.execute(
                    text(
                        "UPDATE workspace_members SET role='member' WHERE user_id=:u AND workspace_id=:ws"
                    ),
                    args,
                )
                db.execute(
                    text(
                        "UPDATE workspace_members SET role='owner' WHERE user_id=:peer AND workspace_id=:ws"
                    ),
                    args,
                )
            else:
                db.execute(
                    text(
                        "UPDATE owner_changes SET created_at=now()-interval '11 minutes',expires_at=now()-interval '1 minute' WHERE id=:change_ref"
                    ),
                    args,
                )
    if event == "expire":
        expired = (await actions.browser_list(access, p.actor, p.studio, grant.ref))[
            "changes"
        ][0]
        assert expired["state"] == "expired"
        for op in ("change_status", "apply_change"):
            assert await actions.perform(access, grant, op, key(request)) == expired
    else:
        with pytest.raises(PermissionError):
            await actions.perform(access, grant, "apply_change", key(request))
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_ownership_restored_after_demotion_cannot_reactivate_a_review(
    owner, cluster
):
    access, p = owner
    grant = await connect(owner)
    pending = await preview(access, grant)
    for previous, following in ((p.actor, p.peer), (p.peer, p.actor)):
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            for user, role in ((previous, "member"), (following, "owner")):
                db.execute(
                    text(
                        "UPDATE workspace_members SET role=:role WHERE workspace_id=:ws AND user_id=:user"
                    ),
                    {"ws": p.studio, "user": user.user_id, "role": role},
                )
    stale = pending | {"state": "stale"}
    assert await actions.perform(access, grant, "change_status", key(pending)) == stale
    assert await actions.browser_list(access, p.actor, p.studio, grant.ref) == {
        "changes": [stale]
    }
    assert await actions.perform(access, grant, "apply_change", key(pending)) == stale
    assert evidence(cluster, grant) == (None, 0, 0)
    assert (await preview(access, grant))["state"] == "pending"


async def test_revoke_wins_while_apply_waits_for_the_connection(
    owner, cluster, monkeypatch
):
    access, p = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    held, release = asyncio.Event(), asyncio.Event()
    revoke = actions.connections._revoke_locked

    async def pause(tx, ref):
        await revoke(tx, ref)
        held.set()
        await release.wait()

    monkeypatch.setattr(actions.connections, "_revoke_locked", pause)
    async with asyncio.timeout(6):
        winner = asyncio.create_task(access.revoke(p.actor, p.studio, grant.ref))
        await held.wait()
        loser = asyncio.create_task(
            actions.perform(access, grant, "apply_change", key(request))
        )
        try:
            await postgres.wait_for_blocked_ingress(cluster.admin)
        finally:
            release.set()
        assert await winner
        with pytest.raises(PermissionError):
            await loser
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_verification_rolls_back_admission_before_settling(
    owner, cluster, monkeypatch
):
    access, _ = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    monkeypatch.setattr(actions.proposals, "verify", AsyncMock(return_value=False))
    assert await actions.perform(
        access, grant, "apply_change", key(request)
    ) == request | {"state": "refused"}
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_no_authority_from_old_contract_and_no_bare_confirmation(owner, cluster):
    access, _ = owner
    grant = await connect(owner)
    with pytest.raises(PermissionError):
        await preview(access, replace(grant, contract="sd5"))
    with pytest.raises(PermissionError):
        await actions.perform(access, grant, "change_targets", {"kind": "stories"})
    request = await preview(access, grant)
    for args in ({"confirm": True}, key(request) | {"value": "40"}):
        with pytest.raises(ValueError):
            await actions.perform(access, grant, "apply_change", args)
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_interruption_before_commit_leaves_no_command_or_terminal_receipt(
    owner, cluster, monkeypatch
):
    access, _ = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    settle = actions._settle

    async def interrupt(tx, row, state, via):
        assert state == "verified"
        await settle(tx, row, state, via)
        raise ConnectionError("lost before commit")

    monkeypatch.setattr(actions, "_settle", interrupt)
    with pytest.raises(ConnectionError):
        await actions.perform(access, grant, "apply_change", key(request))
    assert (
        await actions.perform(access, grant, "change_status", key(request)) == request
    )
    assert evidence(cluster, grant) == (None, 0, 0)


async def test_discovery_and_status_cannot_write(owner, monkeypatch):
    access, _ = owner
    grant = await connect(owner)
    request = await preview(access, grant)
    status = actions._change
    targets = actions.proposals.targets

    def read_only(fn):
        async def checked(tx, *args):
            assert await tx.scalar(text("SHOW transaction_read_only")) == "on"
            return await fn(tx, *args)

        return checked

    monkeypatch.setattr(actions, "_change", read_only(status))
    monkeypatch.setattr(actions.proposals, "targets", read_only(targets))
    assert (
        await actions.perform(access, grant, "change_status", key(request)) == request
    )
    found = await actions.perform(
        access, grant, "change_targets", {"kind": "accounts", "offset": 0, "limit": 5}
    )
    assert found["items"] == []


@pytest.fixture
def planned_story(owner, cluster):
    """Only this test adds catalog rows to the socket-only owner cluster."""
    _, person = owner
    args = {"ws": person.studio}
    with cluster.admin.connect() as db:
        baseline = postgres.product_rows(db)
    postgres.seed_planned(cluster.admin, person.studio)
    try:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            intent, start = db.execute(
                text(
                    "UPDATE post_intents SET schedule_slot_at=date_trunc('minute',now())+interval '2 days'"
                    " WHERE workspace_id=:ws AND state='scheduled' RETURNING id,schedule_slot_at"
                ),
                args,
            ).one()
        yield intent, start.astimezone(UTC)
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            for table in (
                "post_intents",
                "media_items",
                "media_sources",
                "ig_accounts",
            ):
                db.execute(text(f"DELETE FROM {table} WHERE workspace_id=:ws"), args)
            assert postgres.product_rows(db) == baseline


async def test_move_rechecks_slot_and_verifies_one_planned_story(
    owner, cluster, planned_story
):
    access, person = owner
    grant = await connect(owner, permission="stories:reschedule")
    intent, start = planned_story
    desired = start + timedelta(hours=2)
    args = {"ws": person.studio, "id": intent}

    def readback():
        with cluster.admin.connect() as db:
            return db.execute(
                text(
                    "SELECT state,schedule_slot_at,repeat_unit,"
                    " (SELECT count(*) FROM audit_events WHERE workspace_id=:ws AND entity_id=:id"
                    " AND detail->>'event'='rescheduled') FROM post_intents WHERE workspace_id=:ws AND id=:id"
                ),
                args,
            ).one()

    async def review():
        page = await actions.perform(
            access,
            grant,
            "change_targets",
            {"kind": "stories", "offset": 0, "limit": 5},
        )
        (item,) = page["items"]
        change = await actions.perform(
            access,
            grant,
            "preview_reschedule",
            {"target": item["target"], "local_at": desired.strftime("%Y-%m-%d %H:%M")},
        )
        assert change["state"] == "pending" and change["publishing"] is False
        assert desired.strftime("%Y-%m-%d %H:%M") in change["after"]
        return change

    outdated = await review()
    assert readback() == ("scheduled", start, None, 0)
    assert evidence(cluster, grant) == (None, 0, 0)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "UPDATE post_intents SET schedule_slot_at=schedule_slot_at+interval '1 hour'"
                " WHERE workspace_id=:ws AND id=:id"
            ),
            args,
        )
    assert await actions.perform(
        access, grant, "apply_change", key(outdated)
    ) == outdated | {"state": "stale"}
    assert readback() == ("scheduled", start + timedelta(hours=1), None, 0)
    assert evidence(cluster, grant) == (None, 0, 0)
    current = await review()
    verified = current | {"state": "verified"}
    for operation in ("apply_change", "change_status", "apply_change"):
        assert await actions.perform(access, grant, operation, key(current)) == verified
    assert readback() == ("scheduled", desired, None, 1)
    assert evidence(cluster, grant) == (None, 1, 1)


async def test_shorter_window_requires_publishing_and_rechecks_pending_items(
    owner, cluster, planned_story
):
    access, person = owner
    ordinary = await connect(owner)
    with pytest.raises(PermissionError):
        await preview(access, ordinary, "30")
    grant = await connect(owner, publishing=True)
    review = await preview(access, grant, "30")
    assert review["publishing"] and "repeat" in review["effects"]
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("UPDATE media_items SET auto_approve=true WHERE workspace_id=:ws"),
            {"ws": person.studio},
        )
    assert (await actions.perform(access, grant, "apply_change", key(review)))[
        "state"
    ] == "stale"
    assert evidence(cluster, grant) == (None, 0, 0)
    fresh = await preview(access, grant, "30")
    result = await actions.perform(access, grant, "apply_change", key(fresh))
    assert result["state"] == "verified"
    assert evidence(cluster, grant) == (30, 1, 1)


async def test_account_cadence_needs_publication_permission_and_exact_target(
    owner, cluster, planned_story
):
    access, person = owner
    grant = await connect(owner, publishing=True)
    page = await actions.perform(access, grant, "change_targets", {"kind": "accounts"})
    (account,) = page["items"]
    params = {"setting": "posts_per_day", "value": "4", "target": account["target"]}
    proposal = await actions.perform(access, grant, "preview_settings", params)
    assert proposal["publishing"] and "inherited" in proposal["before"]
    applied = await actions.perform(access, grant, "apply_change", key(proposal))
    assert applied["state"] == "verified"
    with cluster.admin.connect() as db:
        assert (
            db.scalar(
                text("SELECT posts_per_day FROM ig_accounts WHERE workspace_id=:ws"),
                {"ws": person.studio},
            )
            == 4
        )
    assert evidence(cluster, grant) == (None, 1, 1)

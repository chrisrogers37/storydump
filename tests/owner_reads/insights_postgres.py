"""Run explicitly with --noconftest on the private, socket-only owner fixture."""

import json
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    instagram_sources,
    owner_connections,
    owner_insights,
    owner_reads,
)
from tests.owner_reads import postgres

cluster = postgres.cluster
store = postgres.store
pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
def owner(cluster):
    person = postgres.seed(cluster.admin, owner=True)
    ws = person.studio
    postgres.seed_planned(cluster.admin, ws)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        midnight = db.scalar(
            text("""UPDATE workspaces SET tz='Pacific/Honolulu',
                     created_at=now()-interval '35 days'
                     WHERE id=:ws RETURNING
                     (now() AT TIME ZONE tz)::date::timestamp AT TIME ZONE tz"""),
            dict(ws=ws),
        )
        args = dict(ws=ws, at=midnight + timedelta(days=1, hours=12))
        db.execute(
            text("""UPDATE ig_accounts SET handle='example.1', posts_per_day=1,
                 posting_hours_start=12, next_slot_at=:at WHERE workspace_id=:ws"""),
            args,
        )
        db.execute(
            text("""UPDATE post_intents SET schedule_slot_at=:at, repeat_unit='day',
                 repeat_at='12:00', repeat_every=1
                 WHERE workspace_id=:ws AND state='scheduled'"""),
            args,
        )
        # Same local day, following UTC day. Neither the slot nor the cap date
        # is the day the outcome was recorded. One row falls outside two days.
        for state, via, actor, minutes in (
            ("posted", "api", "system", 30),
            ("posted", "api", "user", 30),
            ("posted", "api", None, 30),
            ("posted", "manual", None, 30),
            ("posted", "dry_run", None, 30),
            ("failed", None, None, 30),
            ("skipped", None, None, 30),
            ("rejected", None, None, 30),
            ("posted", "manual", None, 1441),
        ):
            intent = db.scalar(
                text("""INSERT INTO post_intents(workspace_id,ig_account_id,media_item_id,
                    provider_account_ref,approval_mode,origin,state,schedule_slot_at,
                    entered_state_at,cap_consumed_on,published_via,publish_step,ig_container_id)
                    SELECT workspace_id,ig_account_id,media_item_id,provider_account_ref,
                    'manual','planned',:state,now()-interval '5 days',
                    :at,current_date,:via,'effect_confirmed','private'
                    FROM post_intents WHERE workspace_id=:ws AND state='scheduled'
                    RETURNING id"""),
                dict(
                    ws=ws,
                    state=state,
                    via=via or "api",
                    at=midnight - timedelta(minutes=minutes),
                ),
            )
            if actor:
                db.execute(
                    text("""INSERT INTO audit_events(workspace_id,entity_kind,entity_id,
                         actor_kind,from_state,to_state)
                         VALUES (:ws,'post_intent',:id,:actor,:before,'posted')"""),
                    dict(
                        ws=ws,
                        id=intent,
                        actor=actor,
                        before="publishing" if actor == "system" else "review_required",
                    ),
                )
    try:
        yield person
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            for table in (
                "post_intents",
                "media_items",
                "media_sources",
                "ig_accounts",
            ):
                db.execute(
                    text(f"DELETE FROM {table} WHERE workspace_id=:ws"), dict(ws=ws)
                )


@pytest.fixture
def grant(owner):
    return owner_connections.Selection(
        ref="private",
        generation=1,
        user_id=owner.actor.user_id,
        workspace_id=owner.studio,
        workspace_ref="ws_selected",
        scopes=frozenset({"workspace:insights"}),
        client=postgres.MCP,
        session_id=owner.actor.id,
        epoch=0,
        contract="sd5",
    )


async def read(store, grant, name, **options):
    async with store.tenant(grant) as tx:
        assert await tx.scalar(text("SHOW transaction_read_only")) == "on"
        assert await tx.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        result = await owner_reads.execute(
            tx,
            grant,
            grant.client.audience,
            name,
            {"workspace": grant.workspace_ref, **options},
            operations=owner_reads.INSPECTION_BY_NAME,
        )
    wire = json.dumps(result)
    assert len(wire.encode()) <= owner_reads.MAX_RESULT_BYTES
    assert all(
        token not in wire for token in ("private", "fixture", grant.workspace_id)
    )
    return result


async def test_local_calendar_preserves_ties_and_marks_estimates(store, grant):
    first = (await read(store, grant, "forecast", days=3, limit=1))["data"]
    assert first["timezone"] == "Pacific/Honolulu"
    assert first["next_offset"] == 1 and not first["truncated"]
    today = date.fromisoformat(first["from_date"])
    assert first["through_date"] == (today + timedelta(days=2)).isoformat()
    second = (await read(store, grant, "forecast", days=3, offset=1))["data"]
    assert second["next_offset"] is None and not second["truncated"]
    assert first["slots"] + second["slots"] == [
        dict(
            kind=kind,
            local_at=f"{today + timedelta(days=days)}T12:00:00-10:00",
            account="@example.1",
        )
        for kind, days in (
            ("scheduled", 1),
            ("cadence_estimate", 1),
            ("cadence_estimate", 2),
            ("repeat_estimate", 2),
        )
    ]


async def test_activity_counts_records_by_local_transition_day(store, grant):
    data = (await read(store, grant, "activity", days=2))["data"]
    yesterday, today = data["days"]
    assert data == {
        "timezone": "Pacific/Honolulu",
        "days": [
            dict(date=yesterday["date"], recorded_posts=4, dry_runs=1),
            dict(date=today["date"], recorded_posts=0, dry_runs=0),
        ],
        "provider_confirmed": 1,
        "member_reported": 2,
        "unverified": 1,
        "failed": 1,
        "skipped": 1,
        "rejected": 1,
    }
    assert date.fromisoformat(yesterday["date"]) + timedelta(
        days=1
    ) == date.fromisoformat(today["date"])
    month = (await read(store, grant, "activity", days=30))["data"]
    assert len(month["days"]) == 30 and month["member_reported"] == 3


@pytest.mark.parametrize("name", ["forecast", "activity", "runway"])
async def test_other_workspace_and_authorization(store, owner, grant, name):
    other = replace(
        grant, workspace_id=owner.gallery, workspace_ref="ws_other", client=postgres.CLI
    )
    empty = (await read(store, other, name))["data"]
    if name == "runway":
        assert empty["accounts"] == [] and not empty["truncated"]
    elif name == "forecast":
        assert empty["slots"] == [] and not empty["truncated"]
    else:
        assert all(day["recorded_posts"] == 0 for day in empty["days"])
    with pytest.raises(TenantResolutionError):
        await read(
            store,
            replace(grant, user_id=owner.peer.user_id, session_id=owner.peer.id),
            name,
        )
    assert (await read(store, grant, name, days=True))["error"][
        "reason"
    ] == "invalid_args"
    assert (await read(store, grant, name, workspace=other.workspace_ref))["error"][
        "reason"
    ] == "not_found"
    limited = replace(grant, scopes=frozenset({"stories:history"}))
    assert (await read(store, limited, name))["error"]["reason"] == "not_authorized"


async def test_truncation_and_invalid_handle_are_visible(store, grant, monkeypatch):
    monkeypatch.setattr(owner_insights, "HORIZON", 1)
    original = owner_insights.upcoming.upcoming

    async def unsafe(*args, **kwargs):
        result = await original(*args, **kwargs)
        result["planned"][0]["account_handle"] = "private\ntext"
        return result

    monkeypatch.setattr(owner_insights.upcoming, "upcoming", unsafe)
    data = (await read(store, grant, "forecast"))["data"]
    assert data["truncated"] and data["next_offset"] is None
    assert len(data["slots"]) == 1 and data["slots"][0]["account"] is None


async def test_runway_uses_the_planner_and_respects_paused_state(
    store, grant, owner, cluster
):
    page = (await read(store, grant, "runway", limit=1))["data"]
    (account,) = page["accounts"]
    assert account["account"] == "@example.1" and account["posts_per_day"] == 1
    assert account["days_left"] == account["candidates"]
    assert account["low"] == (account["days_left"] < page["below_days"])
    assert page["next_offset"] is None and not page["truncated"]
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("UPDATE workspaces SET is_paused=true WHERE id=:ws"),
            {"ws": owner.studio},
        )
    try:
        paused = (await read(store, grant, "runway"))["data"]["accounts"][0]
        assert (
            paused["days_left"] is None and not paused["low"] and not paused["posting"]
        )
    finally:
        with cluster.admin.begin() as db:
            db.execute(text("SET LOCAL app.actor_kind='migration'"))
            db.execute(
                text("UPDATE workspaces SET is_paused=false WHERE id=:ws"),
                {"ws": owner.studio},
            )


@pytest.mark.parametrize("readiness", [False, True])
async def test_runway_with_active_history_uses_one_unlocked_snapshot(
    store, grant, cluster, monkeypatch, readiness
):
    person = cluster.ready
    scopes = grant.scopes | ({"workspace:readiness"} if readiness else set())
    selected = replace(
        grant,
        user_id=person.actor.user_id,
        session_id=person.actor.id,
        workspace_id=person.studio,
        scopes=scopes,
    )
    store.past_posts_capability = instagram_sources.PastPostsCapability(enabled=True)
    observed = []
    original = owner_insights.content_runway.category_mix.pool

    async def observe(*args, **kwargs):
        observed.append(kwargs["context"].past_posts_enabled)
        return await original(*args, **kwargs)

    monkeypatch.setattr(owner_insights.content_runway.category_mix, "pool", observe)
    first = (await read(store, selected, "runway", limit=1))["data"]
    assert first["next_offset"] == 1 and not first["truncated"]
    second = (await read(store, selected, "runway", limit=1, offset=1))["data"]
    assert len(second["accounts"]) == 1 and second["next_offset"] is None
    assert observed and all(observed)

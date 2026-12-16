"""P3 enrollment governs fresh spots across the ingress transaction."""

import asyncio
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from sqlalchemy import text

from src.config.settings import settings
from src.services.target import (
    enrollment,
    identity,
    sessions,
    signup_admissions,
    telegram_dispatch,
)
from tests.scripts.conftest import (
    execute,
    fetch_all,
    in_user_plane,
    ingress_engine,
    seed_workspace_chain,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

OWNER = str(uuid.UUID(int=1))
RESPONDER = str(uuid.UUID(int=2))
BASE = "https://example.test/claim/"


@pytest.fixture
def policy_world(ingress_world):
    execute(ingress_world["owner"], "DELETE FROM enrollment_decisions")
    execute(
        ingress_world["owner"],
        "UPDATE enrollment_policy SET revision=1, mode='compatibility', wave=NULL,"
        " seat_limit=NULL, used=0, closes_at=NULL, reason=NULL WHERE singleton",
    )
    return ingress_world


def fields(action, revision, **details):
    return enrollment.change_fields(
        {
            "action": action,
            "expected_revision": revision,
            "reason": "operator_decision",
            "request_key": str(uuid.uuid4()),
            **details,
        }
    )


async def change(world, action, revision, *, actor=OWNER, role="owner", **details):
    change_fields = fields(action, revision, **details)
    return await in_user_plane(
        world["ingress"],
        lambda conn: enrollment.change(
            conn, actor=actor, role=role, fields=change_fields
        ),
    )


async def admit(world, email, *, issuer=False, resend=False, revision=3):
    return await in_user_plane(
        world["ingress"],
        lambda conn: signup_admissions.admit(
            conn,
            email=email,
            claim_base=BASE,
            managed_issuer=issuer,
            resend=resend,
            expected_revision=revision,
        ),
    )


async def open_wave(world, **options):
    assert (await change(world, "pause", 1))["mode"] == "paused"
    return await change(world, "open", 2, wave="pilot", **options)


def rows(world, table, criteria, *params):
    return fetch_all(world["owner"], f"SELECT * FROM {table} WHERE {criteria}", params)


async def test_compatibility_keeps_existing_admissions_and_old_writers_obey_pause(
    policy_world,
):
    world = policy_world
    assert await admit(world, "compat-admission@example.test") == "admitted"
    assert (await change(world, "pause", 1, actor=RESPONDER, role="responder"))[
        "mode"
    ] == "paused"
    assert await admit(world, "compat-admission@example.test") == "admitted_before"
    assert await admit(world, "compat-admission@example.test", resend=True) == "resent"
    assert (
        await admit(world, "stale-resend@example.test", resend=True)
        == "enrollment_paused"
    )
    assert not rows(
        world, "signup_admissions", "email = %s", "stale-resend@example.test"
    )
    assert (
        len(rows(world, "jobs", "payload->>'to' = %s", "compat-admission@example.test"))
        == 1
    )
    assert await in_user_plane(
        world["ingress"],
        lambda conn: identity.email_admitted(
            conn, email="compat-admission@example.test"
        ),
    )


async def test_only_one_last_seat_commits_with_one_email_job(policy_world):
    world = policy_world
    await open_wave(world, limit=1)
    assert await admit(world, "unauthorized@example.test") == "enrollment_forbidden"
    answers = await asyncio.gather(
        admit(world, "last-one@example.test", issuer=True),
        admit(world, "last-two@example.test", issuer=True),
    )
    assert sorted(answers) == ["admitted", "enrollment_full"]
    spots = rows(
        world,
        "signup_admissions",
        "email IN (%s, %s)",
        "last-one@example.test",
        "last-two@example.test",
    )
    assert [spot["enrollment_wave"] for spot in spots] == ["pilot"]
    assert (
        len(rows(world, "jobs", "payload->>'to' LIKE %s", "last-%@example.test")) == 1
    )
    assert (await in_user_plane(world["ingress"], enrollment.read))["used"] == 1


async def test_queue_failure_rolls_back_spot_and_capacity(policy_world, monkeypatch):
    world = policy_world
    await open_wave(world, limit=1)
    async with ingress_engine(world["ingress"]) as engine:

        async def fail_job(*_args, **_kwargs):
            raise RuntimeError("synthetic queue failure")

        with monkeypatch.context() as patch:
            patch.setattr(signup_admissions.jobs, "enqueue", fail_job)
            with pytest.raises(RuntimeError, match="synthetic queue failure"):
                async with engine.begin() as conn:
                    await signup_admissions.admit(
                        conn,
                        email="rollback@example.test",
                        claim_base=BASE,
                        managed_issuer=True,
                        expected_revision=3,
                    )
    assert not rows(world, "signup_admissions", "email = %s", "rollback@example.test")
    assert (await in_user_plane(world["ingress"], enrollment.read))["used"] == 0
    assert await admit(world, "rollback-retry@example.test", issuer=True) == "admitted"


async def test_cutoff_after_queue_rolls_back_new_spot_but_keeps_resend(
    policy_world, monkeypatch
):
    world = policy_world
    prior = "cutoff-prior@example.test"
    late = "cutoff-late@example.test"
    assert await admit(world, prior) == "admitted"

    async def future_cutoff(conn):
        return await conn.scalar(
            text("SELECT clock_timestamp() + interval '5 seconds'")
        )

    cutoff = await in_user_plane(world["ingress"], future_cutoff)
    assert (await open_wave(world, limit=2, closes_at=cutoff.isoformat()))["used"] == 0
    enqueue = signup_admissions.jobs.enqueue
    queued = []

    async def slow_queue(conn, **kwargs):
        job = await enqueue(conn, **kwargs)
        if kwargs["payload"]["to"] == late:
            queued.append(job)
            policy = await enrollment.read(conn)
            assert (policy["used"], policy["admission_state"]) == (1, "open")
            await conn.execute(
                text(
                    "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM"
                    " (CAST(:cutoff AS timestamptz) - clock_timestamp())), 0) + 0.02)"
                ),
                {"cutoff": cutoff},
            )
        return job

    monkeypatch.setattr(signup_admissions.jobs, "enqueue", slow_queue)
    assert await admit(world, late, issuer=True) == "enrollment_full"
    assert len(queued) == 1 and queued[0] is not None, (
        "the queue ran before the cutoff check"
    )
    assert rows(world, "signup_admissions", "email = %s", late) == []
    assert rows(world, "jobs", "payload->>'to' = %s", late) == []
    policy = await in_user_plane(world["ingress"], enrollment.read)
    assert policy["used"] == 0 and policy["cutoff_reached"]
    assert await admit(world, prior, issuer=True, resend=True) == "resent"
    assert len(rows(world, "jobs", "payload->>'to' = %s", prior)) == 1


async def test_in_flight_admission_precedes_pause_on_the_same_lock(policy_world):
    world = policy_world
    await open_wave(world, limit=2)
    release = asyncio.Event()
    admitted = asyncio.Event()
    pause_pid = asyncio.get_running_loop().create_future()

    async def issue():
        async with ingress_engine(world["ingress"]) as engine, engine.begin() as conn:
            assert (
                await signup_admissions.admit(
                    conn,
                    email="in-flight@example.test",
                    claim_base=BASE,
                    managed_issuer=True,
                    expected_revision=3,
                )
                == "admitted"
            )
            admitted.set()
            await release.wait()

    async def stop():
        await admitted.wait()
        async with ingress_engine(world["ingress"]) as engine, engine.begin() as conn:
            pid = await conn.scalar(text("SELECT pg_backend_pid()"))
            pause_pid.set_result(pid)
            return await enrollment.change(
                conn, actor=RESPONDER, role="responder", fields=fields("pause", 3)
            )

    async def wait_for_database_lock():
        pid = await pause_pid
        async with (
            ingress_engine(world["ingress"]) as engine,
            engine.connect() as observer,
        ):
            while not await observer.scalar(
                text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}
            ):
                assert not pausing.done(), (
                    "the pause completed while the admission held its lock"
                )
                await asyncio.sleep(0.01)

    issuing = asyncio.create_task(issue())
    pausing = asyncio.create_task(stop())
    try:
        await asyncio.wait_for(wait_for_database_lock(), 5)
    finally:
        release.set()
        await asyncio.wait_for(issuing, 5)
    stopped = await asyncio.wait_for(pausing, 5)
    assert (stopped["mode"], stopped["used"]) == ("paused", 1)
    assert (
        len(rows(world, "jobs", "payload->>'to' = %s", "in-flight@example.test")) == 1
    )
    assert (
        await admit(world, "after-pause@example.test", issuer=True)
        == "enrollment_paused"
    )


async def test_cas_idempotency_reopen_and_wave_cannot_reset_usage(policy_world):
    world = policy_world
    same = fields("pause", 1)
    other = fields("pause", 1)

    async def attempt(field_set):
        return await in_user_plane(
            world["ingress"],
            lambda conn: enrollment.change(
                conn, actor=OWNER, role="owner", fields=field_set
            ),
        )

    answers = await asyncio.gather(attempt(same), attempt(other))
    assert sorted(a.get("error", "success") for a in answers) == [
        "enrollment_stale",
        "success",
    ]
    winner = 0 if "error" not in answers[0] else 1
    winning_request = (same, other)[winner]
    await change(world, "open", 2, wave="pilot", limit=3)
    assert await attempt(winning_request) == answers[winner]
    assert await attempt({**winning_request, "reason": "incident"}) == {
        "error": "enrollment_request_conflict"
    }
    assert await admit(world, "kept-seat@example.test", issuer=True) == "admitted"
    assert (await change(world, "pause", 3, actor=RESPONDER, role="responder"))[
        "used"
    ] == 1
    for action, details in (
        ("resume", {}),
        ("open", {"wave": "delegate", "limit": 4}),
    ):
        assert await change(
            world, action, 4, role="responder", actor=RESPONDER, **details
        ) == {"error": "enrollment_forbidden"}
    assert await change(world, "open", 4, wave="pilot", limit=8) == {
        "error": "enrollment_transition"
    }
    assert (await change(world, "resume", 4))["remaining"] == 2


async def test_expiration_and_missing_policy_hold_fresh_intake(policy_world):
    world = policy_world
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    await open_wave(world, limit=2, closes_at=expiry)
    execute(
        world["owner"],
        "UPDATE enrollment_policy SET closes_at = now() - interval '1 second'",
    )
    assert await admit(world, "expired@example.test", issuer=True) == "enrollment_full"
    await change(world, "pause", 3)
    assert await change(world, "resume", 4) == {"error": "enrollment_transition"}

    execute(world["owner"], "DELETE FROM enrollment_policy")
    try:
        assert await in_user_plane(world["ingress"], enrollment.read) is None
        assert (
            await admit(world, "missing-policy@example.test", issuer=True)
            == "enrollment_unavailable"
        )
    finally:
        execute(
            world["owner"],
            "INSERT INTO enrollment_policy (singleton, revision, mode, used, effective_at)"
            " VALUES (true, 1, 'compatibility', 0, now())",
        )


async def test_telegram_stale_tap_uses_shared_managed_and_paused_gate(
    policy_world, monkeypatch
):
    world = policy_world
    email = "telegram-stale@example.test"
    execute(
        world["owner"], "INSERT INTO waitlist_entries (email) VALUES (%s)", (email,)
    )
    monkeypatch.setattr(settings, "WEB_APP_URL", "https://example.test")
    monkeypatch.setattr(settings, "OPS_USER_IDS", f"{OWNER},{RESPONDER}")
    monkeypatch.setattr(settings, "ENROLLMENT_OWNER_USER_ID", OWNER)

    async def resolve_operator(*_args, **_kwargs):
        return RESPONDER, "Test operator"

    async def active_link(*_args):
        return ["901"]

    monkeypatch.setattr(identity, "tapper_for_identity", resolve_operator)
    monkeypatch.setattr(identity, "telegram_ids_for", active_link)

    async def tap(conn):
        return await telegram_dispatch._admit(conn, 901, signup_admissions.ref(email))

    await open_wave(world, limit=2)
    assert await in_user_plane(world["ingress"], tap) == ("enrollment_forbidden", None)
    await change(world, "pause", 3)
    assert await in_user_plane(world["ingress"], tap) == ("enrollment_paused", None)
    assert not rows(world, "jobs", "payload->>'to' = %s", email)

    async def resolve_owner(*_args, **_kwargs):
        return OWNER, "Test owner"

    monkeypatch.setattr(identity, "tapper_for_identity", resolve_owner)
    assert (await change(world, "resume", 4))["revision"] == 5
    assert await in_user_plane(world["ingress"], tap) == ("enrollment_stale", None)
    assert await admit(world, email, issuer=True, revision=3) == "enrollment_stale"
    assert await admit(world, email, issuer=True, revision=None) == "enrollment_stale"
    assert not rows(world, "signup_admissions", "email = %s", email)
    assert not rows(world, "jobs", "payload->>'to' = %s", email)
    assert await admit(world, email, issuer=True, revision=5) == "admitted"


def test_role_grants_allow_only_the_narrow_ingress_doors(policy_world):
    world = policy_world
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        execute(world["ingress"], "UPDATE enrollment_policy SET used=0")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        execute(world["ingress"], "SELECT request FROM enrollment_decisions")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        execute(world["ingress"], "DELETE FROM enrollment_decisions")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        execute(world["ingress"], "SET ROLE svc_membership")


async def test_pause_preserves_a_claim_valid_invite_and_returning_user(policy_world):
    world = policy_world
    admitted_email = "issued-right@example.test"
    invited_email = "invited-right@example.test"
    token = sessions.new_token()

    async def sign_in(email, *, subject, signup_open=False):
        return await in_user_plane(
            world["ingress"],
            lambda conn: identity.upsert_google_identity(
                conn,
                sub=subject,
                email=email,
                display_name=None,
                signup_open=signup_open,
            ),
        )

    returning = await sign_in(
        "returning-right@example.test", subject="synthetic-returning", signup_open=True
    )
    assert await admit(world, admitted_email) == "admitted"
    execute(
        world["owner"],
        "UPDATE signup_admissions SET claim_token_hash = %s, emailed_at = now() WHERE email = %s",
        (sessions.token_hash(token), admitted_email),
    )
    with closing(psycopg2.connect(world["owner"])) as conn, conn:
        chain = seed_workspace_chain(conn, "synthetic-intake-inviter")
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workspace_invitations (workspace_id, token_hash,"
                " delivery_channel, email, expires_at, invited_by_user_id)"
                " VALUES (%s, %s, 'email', %s, now() + interval '7 days', %s)",
                (
                    chain["ws"],
                    sessions.token_hash(sessions.new_token()),
                    invited_email,
                    chain["user"],
                ),
            )

    assert (await change(world, "pause", 1))["mode"] == "paused"
    with pytest.raises(identity.SignupNotAdmitted):
        await sign_in("new-right@example.test", subject="synthetic-new")
    assert (
        await sign_in("returning-right@example.test", subject="synthetic-returning")
        == returning
    )
    assert await sign_in(invited_email, subject="synthetic-invited")
    assert len(rows(world, "jobs", "payload->>'to' = %s", admitted_email)) == 1

    async def claim(conn):
        return await signup_admissions.claim(conn, token=token)

    assert await in_user_plane(world["ingress"], claim) is True
    assert await in_user_plane(world["ingress"], claim) is False

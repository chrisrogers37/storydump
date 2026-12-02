"""Gate — the credential lifecycle against the real machinery.

Two pins pulled: without the refresh executor every credential silently
reaches `mark_dead` at ~60d, and without arming at store a
reconnect-stored credential is invisible to the tick forever. This gate
proves the whole loop on the replayed schema: the tick mints, the executor
refreshes through the seam, a definitive rejection flips BOTH state rows in
one transaction and mints the immediate prompt, the prompt executor lands a
notification on the workspace's binding, and the weekly cadence dedups.

Controls: every negative here has a positive sibling in the same class — a
leg that minted nothing must sit beside the same leg minting, or the zero
proves only that the test ran.
"""

import json

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests.scripts.conftest import async_url, seed_workspace_chain

pytestmark = [pytest.mark.integration]


def _tick(conn, max_jobs: int = 50) -> None:
    """Run the clock door exactly as the scheduler does.

    Commits first: psycopg2 opens an implicit transaction at the first
    statement after a commit, and `now()` is transaction-start time — a tick
    running inside a transaction that predates the rows it should see reads
    them as not-yet-due."""
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "SELECT fn_clock_tick(%s, %s::interval, %s::jsonb)",
            (max_jobs, "7 days", "{}"),
        )
    conn.commit()


def _due_now(conn, cred_id) -> None:
    """Bring a freshly stored credential's first refresh forward to now.

    `store_credential` arms the first refresh ~7 days out — Meta refuses to
    refresh a long-lived token younger than 24 hours — so a test that
    exercises the refresh leg itself must make the credential due first."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE oauth_credentials SET next_refresh_at = now() WHERE id = %s",
            (cred_id,),
        )
    conn.commit()


def _account_of(chain: dict, conn) -> tuple[str, str]:
    """(ig_account_id, provider_account_ref) of the seeded chain."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT provider_account_ref FROM ig_accounts WHERE id = %s",
            (chain["iga"],),
        )
        ref = cur.fetchone()[0]
    return str(chain["iga"]), ref


def _set_account_state(conn, account_id: str, state: str) -> None:
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "UPDATE ig_accounts SET state = %s WHERE id = %s", (state, account_id)
        )
    conn.commit()


def _jobs_of_kind(conn, kind: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, payload, serialization_key, state FROM jobs"
            " WHERE kind = %s ORDER BY created_at",
            (kind,),
        )
        return [
            {
                "id": r[0],
                "payload": r[1],
                "serialization_key": r[2],
                "state": r[3],
            }
            for r in cur.fetchall()
        ]


class TestTheClockMintsTheReauthLeg:
    """`fn_clock_tick` mints due reauthentication prompts."""

    def test_a_reauth_required_account_is_prompted_and_an_active_one_is_not(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w5de-reauth-mint")
        account_id, ref = _account_of(chain, sync_conn)

        # Negative half FIRST, from the same world: active account, no mint.
        _tick(sync_conn)
        assert _jobs_of_kind(sync_conn, "reauth_prompt") == [], (
            "an active account must never be prompted"
        )

        # Positive half: flip to reauth_required, the same leg mints.
        _set_account_state(sync_conn, account_id, "reauth_required")
        _tick(sync_conn)
        jobs = _jobs_of_kind(sync_conn, "reauth_prompt")
        assert len(jobs) == 1, "the reauth leg must mint for a reauth_required account"
        assert jobs[0]["payload"]["v"] == 1
        assert jobs[0]["payload"]["ig_account_id"] == account_id
        assert jobs[0]["serialization_key"] == f"ig:{ref}"

        # The marker is stamped, so the mint is once-per-cadence.
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT last_reauth_prompt_at FROM ig_accounts WHERE id = %s",
                (account_id,),
            )
            assert cur.fetchone()[0] is not None

    def test_the_weekly_cadence_dedups_and_then_reprompts(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w5de-reauth-cadence")
        account_id, _ = _account_of(chain, sync_conn)
        _set_account_state(sync_conn, account_id, "reauth_required")

        _tick(sync_conn)
        assert len(_jobs_of_kind(sync_conn, "reauth_prompt")) == 1

        # Same week: no second mint.
        _tick(sync_conn)
        assert len(_jobs_of_kind(sync_conn, "reauth_prompt")) == 1, (
            "within the cadence window the leg must not re-mint"
        )

        # Push the marker past the window AND complete the first job: the
        # still-open-job guard is load-bearing (a slow executor must not pile
        # up prompts), so the re-mint precondition is "executed AND a week
        # passed". The SAME leg minting again is the dedup's positive
        # control, proving the quiet tick was the window and not a dead leg.
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE jobs SET state = 'succeeded'"
                " WHERE kind = 'reauth_prompt' AND state = 'ready'"
            )
            cur.execute(
                "UPDATE ig_accounts SET last_reauth_prompt_at = now() - interval '8 days'"
                " WHERE id = %s",
                (account_id,),
            )
        sync_conn.commit()
        _tick(sync_conn)
        assert len(_jobs_of_kind(sync_conn, "reauth_prompt")) == 2


class TestTheRefreshLegIsProviderGuarded:
    """`fn_clock_tick` refreshes due Instagram credentials and skips Drive grants.

    Both providers are legal credential rows. `ig_refresh` sends Instagram
    parameters to its provider host, so only `ig_login` credentials may reach
    it. The same tick must mint for Instagram and leave Drive untouched; the
    positive control prevents a provider filter that rejects every row from
    passing this gate.
    """

    @staticmethod
    def _arm(conn, chain, provider: str, account_id, token_label: str) -> str:
        """Insert an ARMED credential directly — bypassing store_credential.

        `store_credential` accepts only Instagram credentials. Direct insertion
        supplies both provider shapes so the tick's provider filter is tested.

        The owner column differs by provider and the schema enforces it —
        `ck_credentials_one_owner` (workspace Drive grant) requires an `ig_login` credential to
        name its account and a `gdrive` credential to name NOTHING (the
        workspace is its owner). Writing a Drive credential account-owned
        raises CheckViolation rather than reaching the leg under test.
        """
        ig_owned = provider == "ig_login"
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO oauth_credentials"
                " (workspace_id, ig_account_id, media_source_id, provider,"
                "  encrypted_payload, state, next_refresh_at)"
                " VALUES (%s, %s, %s, %s, %s, 'active', now()) RETURNING id",
                (
                    chain["ws"],
                    account_id if ig_owned else None,
                    None,
                    provider,
                    token_label,
                ),
            )
            cred_id = cur.fetchone()[0]
        conn.commit()
        return str(cred_id)

    def test_a_gdrive_credential_is_never_minted_for_refresh(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w5de-guard")
        account_id, _ = _account_of(chain, sync_conn)

        ig_id = self._arm(sync_conn, chain, "ig_login", account_id, "ct-ig")
        gd_id = self._arm(sync_conn, chain, "gdrive", account_id, "ct-gd")

        _tick(sync_conn)
        minted = {
            j["payload"].get("credential_id")
            for j in _jobs_of_kind(sync_conn, "refresh_credential")
        }

        # POSITIVE CONTROL FIRST: a guard that refused everything would satisfy
        # the assertion below while silently breaking the refresh leg.
        assert ig_id in minted, (
            "the ig_login credential must still mint — without this the next"
            " assertion passes for a guard that refuses every provider"
        )
        assert gd_id not in minted, (
            "a gdrive credential was minted for refresh. ig_refresh would post"
            " its token to graph.instagram.com, take a definitive 400, and"
            " mark_dead it — permanent until reconnect"
        )


class TestStoreArmsTheTick:
    """The second pin: a stored credential must be visible to the refresh leg."""

    @pytest.mark.asyncio
    async def test_store_credential_arms_next_refresh_at_and_the_tick_mints(
        self, world_db, sync_conn
    ):
        from src.services.target import ig_login_oauth as oauth

        chain = seed_workspace_chain(sync_conn, "w5de-arming")
        account_id, _ = _account_of(chain, sync_conn)

        engine = create_async_engine(async_url(world_db))
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as session:
                async with session.begin():
                    await session.execute(
                        __import__("sqlalchemy").text(
                            "SET LOCAL app.actor_kind = 'migration'"
                        )
                    )
                    cred_id = await oauth.store_credential(
                        session,
                        workspace_id=chain["ws"],
                        ig_account_id=account_id,
                        token="tok-armed",
                    )
        finally:
            await engine.dispose()

        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT next_refresh_at FROM oauth_credentials WHERE id = %s",
                (cred_id,),
            )
            armed = cur.fetchone()[0]
        assert armed is not None, (
            "store_credential must arm next_refresh_at — an unarmed credential"
            " is invisible to the refresh leg forever"
        )
        # Armed for LATER, not for now: Meta refuses to refresh a long-lived
        # token younger than 24 hours, so a credential due on the very
        # next tick would be refreshed into a definitive 400 and marked dead
        # minutes after it was connected. The first refresh is
        # one refresh cadence out; the tick must NOT mint yet.
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT next_refresh_at > now() + interval '6 days'"
                "   AND next_refresh_at <= now() + interval '8 days'"
                "  FROM oauth_credentials WHERE id = %s",
                (cred_id,),
            )
            assert cur.fetchone()[0], "the first refresh must be ~7 days out"
        _tick(sync_conn)
        assert not any(
            j["payload"].get("credential_id") == cred_id
            for j in _jobs_of_kind(sync_conn, "refresh_credential")
        ), "a brand-new credential must not be refreshed on the next tick"
        # Once it IS due, the leg sees it — the property this test exists for.
        _due_now(sync_conn, cred_id)

        _tick(sync_conn)
        minted = _jobs_of_kind(sync_conn, "refresh_credential")
        assert any(j["payload"].get("credential_id") == cred_id for j in minted), (
            "the tick must mint a refresh job for the newly stored credential"
        )


async def _refresh_cycle(world_db, refresh_stub):
    """One bulk-lane cycle with a scripted refresh door, on the harness of
    `test_w1_worker_gate.py`."""
    from src.services.target.work_loop import WorkerConfig
    from src.worker import compose

    engine = create_async_engine(async_url(world_db))
    try:
        app = compose(
            engine=engine, config=WorkerConfig(), env={}, refresh=refresh_stub
        )
        wl = next(wl_ for wl_ in app.loops if wl_.lane == "bulk")
        conn = await engine.connect()
        try:
            wl.bind_claim_conn(conn)
            claimed = await wl.run_once()
        finally:
            await conn.close()
        return wl, claimed
    finally:
        await engine.dispose()


async def _store_cred(world_db, chain) -> str:
    from sqlalchemy import text as sqltext

    from src.services.target import ig_login_oauth as oauth

    engine = create_async_engine(async_url(world_db))
    try:
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            async with session.begin():
                await session.execute(sqltext("SET LOCAL app.actor_kind = 'migration'"))
                return await oauth.store_credential(
                    session,
                    workspace_id=chain["ws"],
                    ig_account_id=chain["iga"],
                    token="tok-OLD",
                )
    finally:
        await engine.dispose()


def _cred_row(conn, cred_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state, expires_at, next_refresh_at FROM oauth_credentials"
            " WHERE id = %s",
            (cred_id,),
        )
        r = cur.fetchone()
    return {"state": r[0], "expires_at": r[1], "next_refresh_at": r[2]}


class TestRefreshExecutorOnTheRealMachinery:
    @pytest.mark.asyncio
    async def test_success_swaps_in_place_and_the_job_finalizes(
        self, world_db, sync_conn
    ):
        from datetime import datetime, timezone

        from src.services.target import ig_login_oauth as oauth, past_posts_lifecycle

        chain = seed_workspace_chain(sync_conn, "w5d-ok")
        cred_id = await _store_cred(world_db, chain)
        _due_now(sync_conn, cred_id)
        _tick(sync_conn)
        assert _jobs_of_kind(sync_conn, "refresh_credential")

        seen_tokens = []

        async def stub(token):
            seen_tokens.append(token)
            return "tok-NEW", datetime(2027, 1, 1, tzinfo=timezone.utc)

        wl, claimed = await _refresh_cycle(world_db, stub)
        assert claimed is True and wl.processed == 1
        assert seen_tokens == ["tok-OLD"], "the door must receive the stored token"

        row = _cred_row(sync_conn, cred_id)
        assert row["state"] == "active"
        assert row["expires_at"] is not None

        # The NEW token is what the ring now holds — read it back through the
        # real decrypt path, not by comparing ciphertext.
        engine = create_async_engine(async_url(world_db))
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as s:
                captured = await past_posts_lifecycle.capture_credential(
                    s, workspace_id=str(chain["ws"]), credential_id=cred_id
                )
                got = await oauth.load_credential(
                    s, credential_id=cred_id, captured=captured
                )
        finally:
            await engine.dispose()
        assert got == "tok-NEW"

        jobs = _jobs_of_kind(sync_conn, "refresh_credential")
        assert {j["state"] for j in jobs} == {"succeeded"}

    @pytest.mark.asyncio
    async def test_definitive_rejection_flips_both_and_the_cadence_prompts(
        self, world_db, sync_conn
    ):
        """The whole refresh→`fn_clock_tick`→prompt arc, end to end on the real schema."""
        import uuid as uuidlib

        from src.services.target.credential_lifecycle import RefreshRejected

        chain = seed_workspace_chain(sync_conn, "w5d-dead")
        cred_id = await _store_cred(world_db, chain)
        _due_now(sync_conn, cred_id)
        _tick(sync_conn)

        async def rejecting(token):
            raise RefreshRejected(401)

        wl, claimed = await _refresh_cycle(world_db, rejecting)
        assert claimed is True and wl.processed == 1

        assert _cred_row(sync_conn, cred_id)["state"] == "expired"
        with sync_conn.cursor() as cur:
            cur.execute("SELECT state FROM ig_accounts WHERE id = %s", (chain["iga"],))
            assert cur.fetchone()[0] == "reauth_required", (
                "both flips must land — account side missing"
            )
        refresh_jobs = _jobs_of_kind(sync_conn, "refresh_credential")
        assert {j["state"] for j in refresh_jobs} == {"succeeded"}, (
            "a definitive rejection is handled work, not a retry"
        )

        # `fn_clock_tick` is the single prompt producer: next tick mints.
        _tick(sync_conn)
        prompts_minted = _jobs_of_kind(sync_conn, "reauth_prompt")
        assert len(prompts_minted) == 1

        # Give the workspace a surface, run the prompt executor, and the
        # notification lands on the binding.
        binding = str(uuidlib.uuid4())
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "INSERT INTO channel_bindings (id, workspace_id, channel, external_ref)"
                " VALUES (%s, %s, 'telegram_group', '-100555001')",
                (binding, chain["ws"]),
            )
        sync_conn.commit()

        wl, claimed = await _refresh_cycle(world_db, rejecting)
        assert claimed is True and wl.processed == 1
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT payload FROM channel_outbox"
                " WHERE binding_id = %s AND kind = 'notification'",
                (binding,),
            )
            rows = cur.fetchall()
        assert len(rows) == 1, "exactly one notification per binding"
        assert set(rows[0][0]) == {"v", "text"} and rows[0][0]["v"] == 1, (
            "the `outbox.fanout_notification` envelope, pinned from outside the"
            " door the prompt goes through"
        )
        assert "re-authoriz" in rows[0][0]["text"], (
            "the prompt must say what happened and what is paused"
        )
        prompt_jobs = _jobs_of_kind(sync_conn, "reauth_prompt")
        assert {j["state"] for j in prompt_jobs} == {"succeeded"}
        _no_stranded(sync_conn)

    @pytest.mark.asyncio
    async def test_transient_failure_retries_and_never_marks_dead(
        self, world_db, sync_conn
    ):
        from src.services.target.credential_lifecycle import RefreshTransient

        chain = seed_workspace_chain(sync_conn, "w5d-flaky")
        cred_id = await _store_cred(world_db, chain)
        _due_now(sync_conn, cred_id)
        _tick(sync_conn)

        async def flaky(token):
            raise RefreshTransient(503)

        wl, claimed = await _refresh_cycle(world_db, flaky)
        assert claimed is True

        assert _cred_row(sync_conn, cred_id)["state"] == "active", (
            "a transient fault must never take the liveness edge"
        )
        job = _jobs_of_kind(sync_conn, "refresh_credential")[0]
        assert job["state"] == "ready", "alive on the ladder, not dead, not done"
        _no_stranded(sync_conn)

    @pytest.mark.asyncio
    async def test_undecryptable_payload_is_handled_work_not_a_retry_loop(
        self, world_db, sync_conn
    ):
        chain = seed_workspace_chain(sync_conn, "w5d-corrupt")
        cred_id = await _store_cred(world_db, chain)
        _due_now(sync_conn, cred_id)
        _tick(sync_conn)
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE oauth_credentials SET encrypted_payload = 'not-a-token'"
                " WHERE id = %s",
                (cred_id,),
            )
        sync_conn.commit()

        async def must_not_be_called(token):
            raise AssertionError("provider must not be called for an unreadable token")

        wl, claimed = await _refresh_cycle(world_db, must_not_be_called)
        assert claimed is True and wl.processed == 1
        assert _cred_row(sync_conn, cred_id)["state"] == "expired"
        job = _jobs_of_kind(sync_conn, "refresh_credential")[0]
        assert job["state"] == "succeeded", (
            "retrying an unreadable payload cannot make it readable"
        )


class TestTheRevokeDispositionIsDecidedByTheCaller:
    """`revoke_workspace_credentials` decides its own revoke
    disposition, and this class covers that decision directly: mutate the
    retryable branch to swallow instead of raise and these go red.

    `google_oidc.revoke_token` is tested to REPORT the status and interpret
    nothing — its own test says "only the caller can say whether an answer is a
    failure" — so the decision lives in the caller, and this class checks it
    there. A disclaimer is not a delegation.

    Follows the sibling disposition trio above (`ig_refresh`: success,
    definitive rejection, transient retries, undecryptable) and asserts the
    same observable — the JOB ROW state — rather than the exception type. A
    swallow returns a value, the job succeeds, and `state == "ready"` fails;
    an assertion on the raise alone would be satisfied by any raise at all.
    """

    async def _store_gdrive_cred(self, world_db, chain) -> str:
        """A gdrive credential with a REAL Drive v1 envelope.

        `_store_cred` above writes an ig_login payload, and the revoke path
        decodes with `google_drive_oauth.decode_payload` — so an ig_login row
        takes the `undecryptable` branch and returns before Google is ever
        called. On such a row the retryable cases fail for the right symptom
        and the wrong cause, and the SETTLED cases pass for that same wrong
        cause, because `succeeded` is what the undecryptable branch produces
        too.
        """
        from sqlalchemy import text as sqltext

        from src.services.target import google_drive_oauth as gdrive

        engine = create_async_engine(async_url(world_db))
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as session:
                async with session.begin():
                    await session.execute(
                        sqltext("SET LOCAL app.actor_kind = 'migration'")
                    )
                    return await gdrive.store_credential(
                        session,
                        workspace_id=chain["ws"],
                        grant=gdrive.DriveGrant(
                            access_token="ya29.x",
                            refresh_token="1//revoke-me",
                            expires_at=None,
                        ),
                        granted_by=chain["user"],
                    )
        finally:
            await engine.dispose()

    def _arm(self, sync_conn, chain, cred_id, *, legacy=False):
        """A revoke job for a credential a disconnect has already marked."""
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'migration'")
            cur.execute(
                "UPDATE oauth_credentials SET state = 'revoked' WHERE id = %s"
                " RETURNING encode(sha256(convert_to(encrypted_payload, 'UTF8')), 'hex')",
                (cred_id,),
            )
            digest = cur.fetchone()[0]
            payload = (
                {"v": 1, "credential_id": str(cred_id)}
                if legacy
                else {"v": 2, "credential_id": str(cred_id), "digest": digest}
            )
            cur.execute(
                "INSERT INTO jobs (kind, workspace_id, lane, serialization_key,"
                " run_at, max_attempts, payload)"
                " VALUES ('revoke_workspace_credentials', %s, 'bulk', %s, now(), 5,"
                "         CAST(%s AS jsonb))",
                (
                    chain["ws"],
                    f"cred:{cred_id}",
                    json.dumps(payload),
                ),
            )
        sync_conn.commit()

    @pytest.mark.parametrize("status", [429, 500, 503])
    @pytest.mark.asyncio
    async def test_an_unsettled_status_keeps_the_job_alive_on_the_ladder(
        self, world_db, sync_conn, monkeypatch, status
    ):
        """THE MUTANT THIS EXISTS TO KILL. Swap the `raise RevokeRetryable`
        for a return and this goes red: the job finalizes as `succeeded`, and
        a grant Google never revoked is recorded as revoked."""
        from src.services.target import google_oidc

        chain = seed_workspace_chain(sync_conn, f"w5d-revoke-{status}")
        cred_id = await self._store_gdrive_cred(world_db, chain)
        self._arm(sync_conn, chain, cred_id)

        called = []

        async def answered(client, *, token):
            called.append(token)
            return status

        monkeypatch.setattr(google_oidc, "revoke_token", answered)
        _wl, claimed = await _refresh_cycle(world_db, None)
        assert claimed is True

        assert called == ["1//revoke-me"], (
            "Google must actually have been asked — without this the test"
            " passes on any branch that returns before the provider call"
        )
        job = _jobs_of_kind(sync_conn, "revoke_workspace_credentials")[0]
        assert job["state"] == "ready", (
            f"google answered {status} — the grant may still be live, so the"
            " job must ride the ladder rather than finalize as done"
        )

    @pytest.mark.parametrize("status,why", [(200, "revoked"), (400, "already invalid")])
    @pytest.mark.asyncio
    async def test_a_settled_status_finalizes_the_job(
        self, world_db, sync_conn, monkeypatch, status, why
    ):
        """The positive control, and it is what stops the test above passing
        for the wrong reason: if every status left the job `ready`, the
        retryable assertion would hold while the logic did nothing. 400 is
        settled BECAUSE the grant is already invalid — the outcome a revoke
        wanted."""
        from src.services.target import google_oidc

        chain = seed_workspace_chain(sync_conn, f"w5d-revoke-ok-{status}")
        cred_id = await self._store_gdrive_cred(world_db, chain)
        self._arm(sync_conn, chain, cred_id)

        called = []

        async def answered(client, *, token):
            called.append(token)
            return status

        monkeypatch.setattr(google_oidc, "revoke_token", answered)
        _wl, claimed = await _refresh_cycle(world_db, None)
        assert claimed is True

        assert called == ["1//revoke-me"], "the provider call must have happened"
        job = _jobs_of_kind(sync_conn, "revoke_workspace_credentials")[0]
        assert job["state"] == "succeeded", f"{status} is settled ({why})"

    @pytest.mark.asyncio
    async def test_the_revoke_failed_record_survives_the_workers_transaction(
        self, world_db, sync_conn
    ):
        """This row is the ONLY trace of the disposition: the payload
        cannot be decrypted, so the grant cannot be revoked, and the branch
        deliberately lets the job SUCCEED. Abandoning without a record is the
        swallowed failure this module's own docstring says it exists to stop.

        The read happens through a SEPARATE connection after the worker's
        transaction has ended, and that is the entire point. Inside that
        transaction an assertion sees the row and passes even when a missing
        commit rolls it back at session close.

        """
        chain = seed_workspace_chain(sync_conn, "w5d-revoke-audit")
        cred_id = await self._store_gdrive_cred(world_db, chain)
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind='migration'")
            cur.execute(
                "UPDATE oauth_credentials SET encrypted_payload='unreadable' WHERE id=%s",
                (cred_id,),
            )
        sync_conn.commit()
        self._arm(sync_conn, chain, cred_id)

        _wl, claimed = await _refresh_cycle(world_db, None)
        assert claimed is True

        job = _jobs_of_kind(sync_conn, "revoke_workspace_credentials")[0]
        assert job["state"] == "succeeded", (
            "the undecryptable branch audits and abandons rather than"
            " retrying -- if the job did not finalize, this test has stopped"
            " exercising that branch and the assertion below means nothing"
        )

        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_events"
                " WHERE workspace_id = %s"
                "   AND detail->>'event' = 'revoke_failed'"
                "   AND detail->>'reason' = 'undecryptable'",
                (chain["ws"],),
            )
            found = cur.fetchone()[0]
        assert found == 1, (
            "the revoke_failed row did not survive the worker's transaction:"
            " _audit_revoke_failed opens its own session and must commit it,"
            " because the factory yields uncommitted and audit.record writes"
            " in the caller's transaction"
        )

    @pytest.mark.parametrize("legacy", [True, False])
    async def test_instagram_withdrawal_never_uses_the_google_door(
        self, world_db, sync_conn, monkeypatch, legacy
    ):
        from src.services.target import google_oidc

        chain = seed_workspace_chain(sync_conn, "w5d-meta-removal")
        cid = await _store_cred(world_db, chain)
        self._arm(sync_conn, chain, cid, legacy=legacy)

        async def forbidden(*args, **kwargs):
            pytest.fail("Instagram removal reached Google")

        monkeypatch.setattr(google_oidc, "revoke_token", forbidden)
        await _refresh_cycle(world_db, None)
        assert (
            _jobs_of_kind(sync_conn, "revoke_workspace_credentials")[0]["state"]
            == "succeeded"
        )
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT detail FROM audit_events WHERE entity_id=%s AND detail ? 'event'",
                (cid,),
            )
            records = [row[0] for row in cur.fetchall()]
        if legacy:
            (held,) = [row for row in records if row["event"] == "revoke_failed"]
            assert (
                held["provider"] == "ig_login"
                and held["reason"] == "unbound_legacy_grant"
            )
        else:
            (manual,) = [
                row for row in records if row["event"] == "manual_withdrawal_required"
            ]
            assert (
                manual["provider"] == "ig_login" and len(manual["grant_digest"]) == 64
            )

    @pytest.mark.parametrize("legacy", [False, True], ids=["bound", "legacy"])
    @pytest.mark.parametrize("replacement_state", ["active", "revoked"])
    async def test_a_queued_revoke_leaves_a_replacement_google_grant_alone(
        self, world_db, sync_conn, monkeypatch, legacy, replacement_state
    ):
        from src.services.target import google_oidc

        chain = seed_workspace_chain(sync_conn, "w5d-google-reconnect")
        cid = await self._store_gdrive_cred(world_db, chain)
        self._arm(sync_conn, chain, cid, legacy=legacy)
        assert await self._store_gdrive_cred(world_db, chain) == cid
        with sync_conn.cursor() as cur:
            cur.execute("SET app.actor_kind='migration'")
            cur.execute(
                "UPDATE oauth_credentials SET state=%s WHERE id=%s",
                (replacement_state, cid),
            )
        sync_conn.commit()
        calls = []

        async def revoke(client, *, token):
            calls.append(token)
            return 200

        monkeypatch.setattr(google_oidc, "revoke_token", revoke)
        await _refresh_cycle(world_db, None)
        assert calls == []
        assert (
            _jobs_of_kind(sync_conn, "revoke_workspace_credentials")[0]["state"]
            == "succeeded"
        )
        assert _cred_row(sync_conn, cid)["state"] == replacement_state
        with sync_conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_events WHERE entity_id=%s AND detail->>'reason'=%s",
                (cid, "unbound_legacy_grant" if legacy else "grant_changed"),
            )
            assert cur.fetchone()[0] == 1


class TestReauthPromptStale:
    @pytest.mark.asyncio
    async def test_a_reconnected_account_gets_no_prompt(self, world_db, sync_conn):
        chain = seed_workspace_chain(sync_conn, "w5e-stale")
        _set_account_state(sync_conn, chain["iga"], "reauth_required")
        _tick(sync_conn)
        assert len(_jobs_of_kind(sync_conn, "reauth_prompt")) == 1
        _set_account_state(sync_conn, chain["iga"], "active")

        async def unused(token):
            raise AssertionError("refresh door must not be touched")

        wl, claimed = await _refresh_cycle(world_db, unused)
        assert claimed is True and wl.processed == 1
        with sync_conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM channel_outbox")
            assert cur.fetchone()[0] == 0, "a stale prompt must not fire"
        assert _jobs_of_kind(sync_conn, "reauth_prompt")[0]["state"] == "succeeded"


def _no_stranded(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM jobs WHERE state = 'leased'")
        assert cur.fetchone()[0] == 0, "a leased row nobody owns"

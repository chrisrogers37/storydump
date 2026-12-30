"""Gate — target-side Instagram Login OAuth against a real database.

Covers the gate clauses that are provable without Meta: state replay, expiry and
cross-workspace rejection; the credential under the MultiFernet ring; and the
part of the dead-token symptom gate that belongs to the OAuth flow.

**What is NOT claimed here, stated rather than left to inference.** The gate's
first clause — *"a fresh Professional account connects with zero Facebook
surface"* — requires Meta App Review for an arbitrary account. That external
gate has a human owner and cannot be closed by tests.
And the dead-token symptom gate's other two halves (the dispatcher minting no
further intents, the publish pipeline recording the fault) belong to those
components' gates. Nothing below pretends otherwise.

Scope: runs as the schema OWNER, so RLS is bypassed. `oauth_states` is an
auth-plane table whose policies the runtime harness
(`test_rls_runtime_harness.py`) already exercises as the declared logins;
mixing the two here would make a state-machine failure and a policy failure
indistinguishable.
"""

from __future__ import annotations

import asyncio
import uuid

import psycopg2
import pytest

from src.services.target import ig_login_oauth as oauth
from src.services.target import oauth_states, past_posts_lifecycle
from src.services.target.ig_login_oauth import CredentialUndecryptable
from src.services.target.oauth_states import OAuthStateRefused
from tests.scripts.conftest import (
    _scratch,
    async_url,
    build_world,
    seed_workspace_chain,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def oauth_db(admin_conn, owner_actor):
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    db = next(gen)
    try:
        dsn = build_world(db, owner_actor, admin_conn)
        conn = psycopg2.connect(dsn)
        try:
            chain = seed_workspace_chain(conn, "l6-gate")
        finally:
            conn.close()

        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy.pool import NullPool

        engine = create_async_engine(
            async_url(dsn),
            connect_args={"server_settings": {"app.actor_kind": "system"}},
            poolclass=NullPool,
        )
        try:
            yield {
                "owner": dsn,
                "ws": chain["ws"],
                "user": chain["user"],
                "iga": chain["iga"],
                "engine": engine,
            }
        finally:
            _run(engine.dispose())
    finally:
        gen.close()


def _run(coro):
    """A fresh loop per call — `asyncio.get_event_loop()` RAISES on 3.10 (CI)
    while merely warning on 3.11 (local), so it cannot be used here."""
    return asyncio.run(coro)


def _exec(oauth_db, sql, params=None, fetch=False):
    conn = psycopg2.connect(oauth_db["owner"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            # `trg_governance_audit` refuses an anonymous write outright. The
            # harness sets a named actor for the same reason the service layer
            # does not invent one: the guard is the point.
            cur.execute("SET app.actor_kind = 'system'")
            cur.execute(sql, params)
            return cur.fetchall() if fetch else cur.rowcount
    finally:
        conn.close()


def _new_account(oauth_db) -> str:
    """A fresh ig_account per credential test.

    `uq_credential_per_account` is UNIQUE on (workspace, account, provider) —
    one live credential per account, which is what makes the reconnect
    swap-in-place rule enforceable rather than merely intended. Reusing the
    seeded account across tests collides with it, so each test brings its own.
    """
    return _exec(
        oauth_db,
        "INSERT INTO ig_accounts (workspace_id, provider_account_ref)"
        " VALUES (%s, %s) RETURNING id",
        (str(oauth_db["ws"]), f"acct-{uuid.uuid4()}"),
        fetch=True,
    )[0][0]


def _call(oauth_db, fn):
    async def go():
        async with oauth_db["engine"].begin() as conn:
            return await fn(conn)

    return _run(go())


async def _capture(conn, oauth_db, cid):
    return await past_posts_lifecycle.capture_credential(
        conn, workspace_id=str(oauth_db["ws"]), credential_id=cid
    )


def _load(oauth_db, cid):
    async def read(conn):
        captured = await _capture(conn, oauth_db, cid)
        return await oauth.load_credential(conn, credential_id=cid, captured=captured)

    return _call(oauth_db, read)


def _second_workspace(oauth_db):
    """A second workspace, WITH an owner — `trg_workspaces_owner_at_insert`
    refuses an ownerless one, which is the invariant that makes "every
    workspace has somebody accountable" true rather than intended."""
    conn = psycopg2.connect(oauth_db["owner"])
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET app.actor_kind = 'system'")
            cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id")
            user = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO workspaces (name) VALUES (%s) RETURNING id",
                (f"other-{uuid.uuid4()}",),
            )
            ws = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (%s, %s, 'owner')",
                (ws, user),
            )
        conn.commit()
        return ws
    finally:
        conn.close()


class TestTheTokenReadCannotCrossATenant:
    """Two workspaces holding ONE real Instagram account.

    `uq_ig_account_live` is unique on `(workspace_id, provider_account_ref)`,
    so this is a state the schema allows — and `usage_precheck`'s cache note
    ("shared across duplicate workspace rows of one real account") says the
    design expects it. `token_for_account` has no path for callers with no
    workspace: one with a bare sessionmaker, no GUCs, no `a.workspace_id`
    predicate and an ORDER BY that prefers the freshest active row would
    read across every tenant.

    The state arises only when two workspaces connect the same account, so it
    is easy to leave unexercised. This test creates the state on purpose,
    which is the only way to assert the boundary rather than assume it.
    """

    def _account_with_token(self, oauth_db, *, workspace, ref, token):
        acct = _exec(
            oauth_db,
            "INSERT INTO ig_accounts (workspace_id, provider_account_ref)"
            " VALUES (%s, %s) RETURNING id",
            (str(workspace), ref),
            fetch=True,
        )[0][0]
        _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c, workspace_id=str(workspace), ig_account_id=acct, token=token
            ),
        )
        return acct

    def test_each_workspace_reads_its_own_token_for_one_shared_account(self, oauth_db):
        from src.services.target import ig_credentials

        ref = f"shared-{uuid.uuid4()}"
        other_ws = _second_workspace(oauth_db)
        self._account_with_token(
            oauth_db, workspace=oauth_db["ws"], ref=ref, token="token-of-ws-one"
        )
        self._account_with_token(
            oauth_db, workspace=other_ws, ref=ref, token="token-of-ws-two"
        )

        first = _run(
            ig_credentials.token_for_account(
                oauth_db["engine"], ref, workspace_id=str(oauth_db["ws"])
            )
        )
        second = _run(
            ig_credentials.token_for_account(
                oauth_db["engine"], ref, workspace_id=str(other_ws)
            )
        )
        assert first == "token-of-ws-one"
        assert second == "token-of-ws-two", (
            "the second workspace was handed the first workspace's token —"
            " the ordering chose across tenants (#1369)"
        )

    def test_the_signature_admits_no_unscoped_read(self, oauth_db):
        """Closed by the signature, so a caller written later cannot reopen
        it by simply not passing a workspace."""
        from src.services.target import ig_credentials

        with pytest.raises(TypeError):
            _run(
                ig_credentials.token_for_account(
                    oauth_db["engine"], f"shared-{uuid.uuid4()}"
                )
            )


class TestTheIsolationLevelIsWhatProductionRuns:
    def test_read_committed(self, oauth_db):
        rows = _exec(
            oauth_db,
            "SELECT current_setting('transaction_isolation'),"
            "       current_setting('default_transaction_isolation')",
            fetch=True,
        )
        assert rows[0] == ("read committed", "read committed")


class TestTheFbLegacyStagingIsGone:
    def test_the_provider_CHECK_ships_without_fb_login_legacy(self, oauth_db):
        """There is no `ck_no_new_fb_legacy` staging, because no
        FB-vintage row can exist in the target. Asserted against the replayed
        constraint itself, because the refresh path below drops a branch on the
        strength of it."""
        src = _exec(
            oauth_db,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = 'ck_credentials_provider'",
            fetch=True,
        )[0][0]
        assert "ig_login" in src and "gdrive" in src
        assert "fb_login_legacy" not in src
        assert (
            _exec(
                oauth_db,
                "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_no_new_fb_legacy'",
                fetch=True,
            )[0][0]
            == 0
        )

    def test_refresh_sends_only_the_IG_shape(self):
        """Only the IG host is reachable in the target: the FB host would
        need `fb_exchange_token` + client id/secret, and IG params sent there
        get Meta error 101. Pinned so nobody adds a host switch for a host
        that cannot appear."""
        params = oauth.refresh_params("tok")
        assert params == {"grant_type": "ig_refresh_token", "access_token": "tok"}
        assert oauth.REFRESH_URL.startswith("https://graph.instagram.com")


class TestStateIssueAndConsume:
    def test_a_live_state_consumes_once_and_returns_its_pinned_context(self, oauth_db):
        ws, user = oauth_db["ws"], oauth_db["user"]
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c, purpose="connect", user_id=user, workspace_id=ws
            ),
        )
        row = _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))
        assert row["purpose"] == "connect"
        assert str(row["workspace_id"]) == str(ws)

    def test_a_rowcount_positive_control_before_asserting_any_refusal(self, oauth_db):
        """House standard: prove the consume CAS moves a row at all, before a
        zero-row result is allowed to mean 'refused'."""
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        assert (
            _exec(
                oauth_db,
                "SELECT consumed_at IS NULL FROM oauth_states WHERE state = %s",
                (state,),
                fetch=True,
            )[0][0]
            is True
        )
        _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))
        assert (
            _exec(
                oauth_db,
                "SELECT consumed_at IS NOT NULL FROM oauth_states WHERE state = %s",
                (state,),
                fetch=True,
            )[0][0]
            is True
        )

    def test_REPLAY_is_refused_BY_NAME(self, oauth_db):
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))
        with pytest.raises(OAuthStateRefused, match="already consumed"):
            _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))

    def test_EXPIRY_is_refused_BY_NAME_and_is_a_different_reason_than_replay(
        self, oauth_db
    ):
        """The two must not collapse into one message: a replay is someone
        re-submitting, an expiry is someone being slow, and an operator reading
        the log needs to tell them apart."""
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        _exec(
            oauth_db,
            "UPDATE oauth_states SET expires_at = now() - interval '1 second'"
            " WHERE state = %s",
            (state,),
        )
        with pytest.raises(OAuthStateRefused, match="expired"):
            _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))

    def test_an_UNKNOWN_state_is_refused_BY_NAME(self, oauth_db):
        with pytest.raises(OAuthStateRefused, match="unknown state"):
            _call(oauth_db, lambda c: oauth_states.consume_state(c, state="nope"))

    def test_CROSS_WORKSPACE_replay_is_refused(self, oauth_db):
        """The row pins the workspace, so a callback cannot be replayed
        into a different one — checked at callback as well as at issue."""
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        other = _second_workspace(oauth_db)
        with pytest.raises(OAuthStateRefused, match="cross-workspace"):
            _call(
                oauth_db,
                lambda c: oauth_states.consume_state(
                    c, state=state, expected_workspace_id=other
                ),
            )

    def test_the_TTL_is_the_900s_seam(self, oauth_db):
        assert oauth_states.STATE_TTL_SECONDS == 900
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        secs = _exec(
            oauth_db,
            "SELECT round(extract(epoch from expires_at - created_at))"
            " FROM oauth_states WHERE state = %s",
            (state,),
            fetch=True,
        )[0][0]
        assert 890 <= secs <= 910, f"TTL landed at {secs}s, expected the 900s seam"


class TestReconnectIsLastIssuedWins:
    """Independently issued rows never consume one another, so both
    callbacks could land: the invalidation happens at ISSUE, and the last
    issued wins."""

    def test_issuing_a_second_reconnect_invalidates_the_first(self, oauth_db):
        target = oauth_db["iga"]
        first = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="reconnect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
                reconnect_target=target,
            ),
        )
        second = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="reconnect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
                reconnect_target=target,
            ),
        )
        with pytest.raises(OAuthStateRefused, match="already consumed"):
            _call(oauth_db, lambda c: oauth_states.consume_state(c, state=first))
        row = _call(oauth_db, lambda c: oauth_states.consume_state(c, state=second))
        assert row["purpose"] == "reconnect"

    def test_at_most_one_live_reconnect_state_per_target_at_any_commit(self, oauth_db):
        target = oauth_db["iga"]
        for _ in range(3):
            _call(
                oauth_db,
                lambda c: oauth_states.issue_state(
                    c,
                    purpose="reconnect",
                    user_id=oauth_db["user"],
                    workspace_id=oauth_db["ws"],
                    reconnect_target=target,
                ),
            )
        live = _exec(
            oauth_db,
            "SELECT count(*) FROM oauth_states"
            " WHERE purpose = 'reconnect' AND reconnect_target = %s"
            "   AND consumed_at IS NULL",
            (str(target),),
            fetch=True,
        )[0][0]
        assert live == 1

    def test_a_reconnect_without_a_target_is_refused(self, oauth_db):
        with pytest.raises(OAuthStateRefused, match="reconnect_target"):
            _call(
                oauth_db,
                lambda c: oauth_states.issue_state(
                    c,
                    purpose="reconnect",
                    user_id=oauth_db["user"],
                    workspace_id=oauth_db["ws"],
                ),
            )


class TestTheCredentialUnderTheRing:
    def test_store_then_load_round_trips_and_never_stores_plaintext(self, oauth_db):
        acct = _new_account(oauth_db)
        cid = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c,
                workspace_id=oauth_db["ws"],
                ig_account_id=acct,
                token="super-secret-token",
            ),
        )
        stored = _exec(
            oauth_db,
            "SELECT encrypted_payload FROM oauth_credentials WHERE id = %s",
            (cid,),
            fetch=True,
        )[0][0]
        assert "super-secret-token" not in stored, "the column holds ciphertext only"
        assert _load(oauth_db, cid) == "super-secret-token"

    def test_storing_twice_for_one_account_is_ONE_row_replaced_in_place(self, oauth_db):
        """The connect callback writes with `store_credential` for connect AND
        reconnect: the second store must land on `uq_credential_per_account`
        as an UPDATE — same id, new payload, `active`, one row — which is the
        partial-index inference only a real database can prove."""
        first = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c,
                workspace_id=oauth_db["ws"],
                ig_account_id=oauth_db["iga"],
                token="first",
            ),
        )
        _exec(
            oauth_db,
            "UPDATE oauth_credentials SET state = 'expired' WHERE id = %s",
            (first,),
        )
        second = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c,
                workspace_id=oauth_db["ws"],
                ig_account_id=oauth_db["iga"],
                token="second",
            ),
        )
        assert second == first
        rows = _exec(
            oauth_db,
            "SELECT id, state, encrypted_payload FROM oauth_credentials"
            " WHERE workspace_id = %s AND ig_account_id = %s AND provider = 'ig_login'",
            (oauth_db["ws"], oauth_db["iga"]),
            fetch=True,
        )
        assert len(rows) == 1 and rows[0][1] == "active"
        assert oauth_states.ring().decrypt(rows[0][2]) == "second"

    def test_a_reconnect_swap_replaces_the_payload_IN_PLACE(self, oauth_db):
        """No window where the account has zero credentials. A
        delete-then-insert would open exactly that window, and nothing else in
        the suite would notice it, so the row id is asserted unchanged."""
        cid = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c,
                workspace_id=oauth_db["ws"],
                ig_account_id=oauth_db["iga"],
                token="old",
            ),
        )
        _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c,
                workspace_id=oauth_db["ws"],
                ig_account_id=oauth_db["iga"],
                token="new",
            ),
        )
        rows = _exec(
            oauth_db,
            "SELECT id::text, state FROM oauth_credentials WHERE ig_account_id = %s",
            (str(oauth_db["iga"]),),
            fetch=True,
        )
        assert [r[0] for r in rows] == [cid], "same row id — no gap, no second row"
        assert rows[0][1] == "active"
        assert _load(oauth_db, cid) == "new"


class TestTheDeadTokenSymptomGate_TheOAuthHalf:
    """Only the credential/account flip is the OAuth flow's. The dispatcher
    declining to mint intents and the publish pipeline recording the fault
    are not, and this class does not reach into either."""

    def _undecryptable(self, oauth_db):
        acct = _new_account(oauth_db)
        cid = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c, workspace_id=oauth_db["ws"], ig_account_id=acct, token="whatever"
            ),
        )
        # A payload no key in the ring can decrypt — the restored-from-backup /
        # key-removed-too-early case.
        _exec(
            oauth_db,
            "UPDATE oauth_credentials SET encrypted_payload = %s WHERE id = %s",
            ("gAAAAABnot-a-real-fernet-token", cid),
        )
        return cid, acct

    def test_an_undecryptable_payload_FAILS_CLOSED_and_flips_both_states(
        self, oauth_db
    ):
        cid, acct = self._undecryptable(oauth_db)

        with pytest.raises(CredentialUndecryptable) as caught:
            _load(oauth_db, cid)

        assert "gAAAAAB" not in str(caught.value), (
            "never log ciphertext. The message carries the "
            "credential id and nothing else."
        )
        assert (
            _exec(
                oauth_db,
                "SELECT state FROM oauth_credentials WHERE id = %s",
                (cid,),
                fetch=True,
            )[0][0]
            == "expired"
        )
        assert (
            _exec(
                oauth_db,
                "SELECT state FROM ig_accounts WHERE id = %s",
                (str(acct),),
                fetch=True,
            )[0][0]
            == "reauth_required"
        )

    def test_it_never_guesses_a_plaintext(self, oauth_db):
        """Paired with the round-trip test above: the ring must decrypt what it
        encrypted AND refuse what it did not. Only having the first would leave
        a fallback-to-plaintext implementation passing."""
        cid, _acct = self._undecryptable(oauth_db)
        with pytest.raises(CredentialUndecryptable):
            _load(oauth_db, cid)

    def test_a_reconnect_swap_restores_active(self, oauth_db):
        """The recovery half: the re-auth path puts the account back."""
        cid, acct = self._undecryptable(oauth_db)
        with pytest.raises(CredentialUndecryptable):
            _load(oauth_db, cid)
        _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c, workspace_id=oauth_db["ws"], ig_account_id=acct, token="fresh"
            ),
        )
        _exec(
            oauth_db,
            "UPDATE ig_accounts SET state = 'active' WHERE id = %s",
            (str(acct),),
        )
        assert _load(oauth_db, cid) == "fresh"
        assert (
            _exec(
                oauth_db,
                "SELECT state FROM oauth_credentials WHERE id = %s",
                (cid,),
                fetch=True,
            )[0][0]
            == "active"
        )


class TestAuthPlaneStateRetention:
    @staticmethod
    def sweep(db, *, limit=500):
        return _exec(
            db,
            "SELECT fn_auth_plane_sweep(interval '30 minutes', interval '30 days', NULL, %s)",
            (limit,),
            fetch=True,
        )[0][0]

    def test_sweeps_preserve_an_in_flight_reconnect_until_expiry(self, oauth_db):
        state = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="reconnect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
                reconnect_target=oauth_db["iga"],
            ),
        )
        _call(oauth_db, lambda c: oauth_states.consume_state(c, state=state))
        _exec(
            oauth_db,
            "UPDATE oauth_states SET consumed_at = now() - interval '1 hour' WHERE state = %s",
            (state,),
        )
        self.sweep(oauth_db)
        query = "SELECT 1 FROM oauth_states WHERE state = %s"
        assert _exec(oauth_db, query, (state,), fetch=True)
        _exec(
            oauth_db,
            "UPDATE oauth_states SET expires_at = now() WHERE state = %s",
            (state,),
        )
        self.sweep(oauth_db)
        assert not _exec(oauth_db, query, (state,), fetch=True)

    def test_it_reaps_expired_and_consumed_but_LEAVES_live_states(self, oauth_db):
        _exec(oauth_db, "DELETE FROM oauth_states")
        live = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        consumed = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        _call(oauth_db, lambda c: oauth_states.consume_state(c, state=consumed))
        stale = _call(
            oauth_db,
            lambda c: oauth_states.issue_state(
                c,
                purpose="connect",
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
            ),
        )
        _exec(
            oauth_db,
            "UPDATE oauth_states SET expires_at = now() - interval '1 hour'"
            " WHERE state = %s",
            (stale,),
        )

        assert self.sweep(oauth_db) == 1
        remaining = {
            r[0] for r in _exec(oauth_db, "SELECT state FROM oauth_states", fetch=True)
        }
        assert remaining == {live, consumed}
        _exec(
            oauth_db,
            "UPDATE oauth_states SET consumed_at = now() - interval '31 minutes' WHERE state = %s",
            (consumed,),
        )
        assert self.sweep(oauth_db) == 1
        assert _exec(oauth_db, "SELECT state FROM oauth_states", fetch=True) == [
            (live,)
        ]

    def test_the_reap_is_bounded(self, oauth_db):
        """An unbounded delete on a table the ingress path writes to is a
        lock-hold nobody scheduled."""
        _exec(oauth_db, "DELETE FROM oauth_states")
        for _ in range(4):
            s = _call(
                oauth_db,
                lambda c: oauth_states.issue_state(
                    c,
                    purpose="connect",
                    user_id=oauth_db["user"],
                    workspace_id=oauth_db["ws"],
                ),
            )
            _call(oauth_db, lambda c: oauth_states.consume_state(c, state=s))
        _exec(
            oauth_db, "UPDATE oauth_states SET consumed_at = now() - interval '1 hour'"
        )
        assert self.sweep(oauth_db, limit=2) == 2
        assert (
            _exec(oauth_db, "SELECT count(*) FROM oauth_states", fetch=True)[0][0] == 2
        )


class TestTheGuardsAreLoadBearing:
    """Drop the DB-enforced guard and confirm the refusal disappears."""

    def test_dropping_ck_oauth_state_context_lets_an_unpinned_connect_through(
        self, oauth_db
    ):
        bad = (
            "INSERT INTO oauth_states (state, provider, purpose, expires_at)"
            " VALUES (%s, 'ig_login', 'connect', now() + interval '5 minutes')"
        )
        with pytest.raises(psycopg2.errors.CheckViolation):
            _exec(oauth_db, bad, (f"s-{uuid.uuid4()}",))

        _exec(
            oauth_db,
            "ALTER TABLE oauth_states DROP CONSTRAINT ck_oauth_state_context",
        )
        try:
            token = f"s-{uuid.uuid4()}"
            _exec(oauth_db, bad, (token,))  # no longer refused
            assert (
                _exec(
                    oauth_db,
                    "SELECT workspace_id IS NULL FROM oauth_states WHERE state = %s",
                    (token,),
                    fetch=True,
                )[0][0]
                is True
            )
            _exec(oauth_db, "DELETE FROM oauth_states WHERE state = %s", (token,))
        finally:
            _exec(
                oauth_db,
                "ALTER TABLE oauth_states ADD CONSTRAINT ck_oauth_state_context CHECK ("
                " CASE purpose"
                "   WHEN 'signin' THEN user_id IS NULL AND workspace_id IS NULL"
                "   WHEN 'link' THEN user_id IS NOT NULL AND workspace_id IS NULL"
                "   ELSE user_id IS NOT NULL AND workspace_id IS NOT NULL END)",
            )


class TestARemovedDestinationStaysRemoved:
    """`disable_account` revokes the credential and disables the row;
    a refresh job minted before the removal must not undo either."""

    def test_a_late_refresh_leaves_a_revoked_credential_revoked(self, oauth_db):
        acct = _new_account(oauth_db)
        cid = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c, workspace_id=oauth_db["ws"], ig_account_id=acct, token="old"
            ),
        )
        captured = _call(oauth_db, lambda conn: _capture(conn, oauth_db, cid))
        _exec(
            oauth_db,
            "UPDATE oauth_credentials SET state = 'revoked' WHERE id = %s",
            (cid,),
        )
        assert not _call(
            oauth_db,
            lambda c: oauth.store_refreshed_credential(
                c,
                workspace_id=str(oauth_db["ws"]),
                credential_id=cid,
                expected_digest=captured.digest,
                token="new",
                expires_at=None,
            ),
        )
        rows = _exec(
            oauth_db,
            "SELECT state, encrypted_payload FROM oauth_credentials WHERE id = %s",
            (cid,),
            fetch=True,
        )
        state, payload = rows[0]
        assert state == "revoked"
        assert oauth_states.ring().decrypt(payload) == "old"
        with pytest.raises(OAuthStateRefused):
            _load(oauth_db, cid)

    def test_mark_dead_leaves_a_disabled_account_disabled(self, oauth_db):
        acct = _new_account(oauth_db)
        cid = _call(
            oauth_db,
            lambda c: oauth.store_credential(
                c, workspace_id=oauth_db["ws"], ig_account_id=acct, token="tok"
            ),
        )
        captured = _call(oauth_db, lambda conn: _capture(conn, oauth_db, cid))
        _exec(
            oauth_db,
            "UPDATE oauth_credentials SET state = 'revoked' WHERE id = %s",
            (cid,),
        )
        _exec(
            oauth_db, "UPDATE ig_accounts SET state = 'disabled' WHERE id = %s", (acct,)
        )
        assert not _call(
            oauth_db,
            lambda c: oauth.mark_dead(
                c,
                workspace_id=str(oauth_db["ws"]),
                credential_id=cid,
                expected_digest=captured.digest,
            ),
        )
        rows = _exec(
            oauth_db,
            "SELECT c.state, a.state FROM oauth_credentials c"
            "  JOIN ig_accounts a ON a.id = c.ig_account_id WHERE c.id = %s",
            (cid,),
            fetch=True,
        )
        assert rows == [("revoked", "disabled")]


class TestTheBindPurposeOnTheRealSchema:
    """oauth_states purpose binding widens `ck_oauth_state_purpose` to `bind`.
    The whole lane on the replayed schema: mint, consume, bind — and the CHECK
    that a bind state pins BOTH a user and a workspace."""

    def test_mint_consume_and_bind_end_to_end(self, oauth_db):
        from src.services.target import bindings, channel_bind
        from src.services.target.start_router import StartContext

        # The door checks the tapper against the minter by linked identity.
        _exec(
            oauth_db,
            "INSERT INTO user_identities (user_id, provider, external_id, display_name)"
            " VALUES (%s, 'telegram', 'tg-1', 'ada') ON CONFLICT DO NOTHING",
            (str(oauth_db["user"]),),
        )
        link = _call(
            oauth_db,
            lambda c: channel_bind.issue_bind_state(
                c,
                user_id=oauth_db["user"],
                workspace_id=oauth_db["ws"],
                bot_username="storydump_app_bot",
            ),
        )
        assert link.startswith("https://t.me/storydump_app_bot?startgroup=bind-")
        state = link.rsplit("bind-", 1)[1]
        ctx = StartContext(
            payload=state,
            telegram_user_id="tg-1",
            chat_id="-1001234567890",
            chat_type="supergroup",
            display_name="ada",
        )
        result = _call(oauth_db, lambda c: channel_bind.handle_bind(c, ctx))
        assert result.handled and result.outcome == "bound", result.outcome
        rows = _exec(
            oauth_db,
            "SELECT channel, external_ref, state FROM channel_bindings WHERE workspace_id = %s",
            (str(oauth_db["ws"]),),
            fetch=True,
        )
        assert rows == [("telegram_group", "-1001234567890", "active")]
        # A second tap of the same link is spent.
        again = _call(oauth_db, lambda c: channel_bind.handle_bind(c, ctx))
        assert not again.handled and again.outcome == "state_refused"
        assert bindings.BOUND == "bound"

    def test_a_bind_state_must_pin_a_workspace(self, oauth_db):
        import psycopg2

        with pytest.raises(psycopg2.errors.CheckViolation):
            _exec(
                oauth_db,
                "INSERT INTO oauth_states (state, user_id, workspace_id, provider, purpose, expires_at)"
                " VALUES ('bind-no-ws', %s, NULL, 'telegram', 'bind', now() + interval '15 minutes')",
                (str(oauth_db["user"]),),
            )

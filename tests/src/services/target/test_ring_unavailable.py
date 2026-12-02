"""A key ring this process cannot build is its configuration's fault, never a
credential's (#1401).

Every door builds the ring BEFORE its `try`, so a missing or malformed
`ENCRYPTION_KEY` raises `oauth_states.RingUnavailable` there. Inside the `try`
it would surface as the same `ValueError` a corrupt row raises, and each door
would record a fact about a credential that is not true: the refresh leg would
flip a live Instagram account to `reauth_required` (and the clock then message
its owner to reconnect), the publish read would hand a healthy destination to
a human as a dead token, the Drive read would flip every source of the
workspace to `error`, and the revoke would audit the grant as undecryptable
and abandon it with the grant still live at Google.

These tests break the ring
for real (`ring_env`, `tests/src/conftest.py`) and hand each door a row that
would otherwise decrypt-fail, so a door that builds the ring back inside its
`try` takes the per-credential branch and fails here. Each has a control: a
corrupt row under a working ring still takes that branch.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from src.services.target import (
    credential_lifecycle,
    drive_credentials,
    ig_credentials,
    ig_login_oauth,
    oauth_states,
    unit_of_work,
)
from src.services.target.instagram_graph import InstagramGraphAdapter
from src.services.target.meta_adapter import MetaRetryableError
from src.services.target.publish_pipeline import _dead_credential
from tests.src.conftest import MALFORMED_KEY, leaks

#: What a door would read for a live credential: active, unexpired, and a
#: payload no ring decrypts — the corrupt-row branch, if the ring gets that far.
CORRUPT = "gAAAAABnot-a-real-fernet-token"
LIVE_ROW = {
    "encrypted_payload": CORRUPT,
    "state": "active",
    "expires_at": None,
    "account_state": "active",
}


def _working_key() -> str:
    return Fernet.generate_key().decode()


class _Conn:
    """A scripted connection: records every statement and commit, answers a
    credential's state and payload (and its workspace) by the statement's head,
    and nothing else (so `mark_dead`'s UPDATE finds no account to flip and
    returns, and a capture finds no `ig_login` row to bind a flip to)."""

    def __init__(self, payload: str = CORRUPT):
        self.statements: list[str] = []
        self.commits = 0
        self._payload = payload

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.statements.append(sql)
        if sql.startswith("SELECT state FROM oauth_credentials"):
            row = ("active",)
        elif sql.startswith("SELECT encrypted_payload, workspace_id::text FROM"):
            row = (self._payload, "ws-1")
        elif sql.startswith("SELECT c.provider, c.state,"):
            row = ("gdrive", "revoked", "digest", self._payload)
        else:
            row = None
        captured = None
        if sql.startswith("SELECT c.ig_account_id::text"):
            captured = {
                "account": "account",
                "source": None,
                "generation": None,
                "authorization": None,
                "digest": "digest",
            }
        return SimpleNamespace(
            first=lambda: row, mappings=lambda: SimpleNamespace(first=lambda: captured)
        )

    async def commit(self):
        self.commits += 1

    def writes(self) -> list[str]:
        return [s for s in self.statements if not s.startswith("SELECT")]


class _Rows:
    """A session answering every read with one mapped row."""

    def __init__(self, row):
        self._row = row

    async def execute(self, *args, **kwargs):
        return SimpleNamespace(
            mappings=lambda: SimpleNamespace(first=lambda: self._row)
        )


def _factory_over(session):
    """`poller_session_factory`'s shape: a factory of sessions, all `session`."""

    @asynccontextmanager
    async def factory():
        yield session

    return lambda engine, workspace_id: factory


def _uow_answering(row):
    """`unit_of_work(...)`'s shape for a read: `begin()` → one mapped row."""

    @asynccontextmanager
    async def begin():
        yield _Rows(row)

    return lambda *args, **kwargs: SimpleNamespace(begin=begin)


def _job():
    return {
        "id": "job-1",
        "workspace_id": "ws-1",
        "payload": {"v": 2, "credential_id": "cred-1", "digest": "digest"},
    }


class TestTheDoor:
    def test_no_key_is_ring_unavailable_naming_the_variable(self, ring_env):
        ring_env()
        with pytest.raises(oauth_states.RingUnavailable, match="ENCRYPTION_KEY"):
            oauth_states.ring()

    def test_no_key_warns_that_a_new_key_cannot_read_what_is_stored(self, ring_env):
        """Both roots print this at a refused boot, and the tempting remedy is
        the damaging one: a generated key boots, then cannot read a stored
        credential — so generating is offered for a first install only."""
        ring_env()
        with pytest.raises(oauth_states.RingUnavailable) as caught:
            oauth_states.ring()
        message = str(caught.value)
        assert "a newly generated key cannot read them" in message
        assert "Only on a first install" in message
        assert message.index("set the key they were encrypted with") < (
            message.lower().index("generate one")
        ), "the safe remedy must come before the offer to generate a key"

    def test_a_blank_key_is_absent_not_malformed(self, ring_env):
        ring_env(key="   ")
        with pytest.raises(oauth_states.RingUnavailable, match="not configured"):
            oauth_states.ring()

    def test_a_malformed_key_is_refused_and_never_echoed(self, ring_env):
        ring_env(key=MALFORMED_KEY)
        with pytest.raises(oauth_states.RingUnavailable) as caught:
            oauth_states.ring()
        assert "Invalid ENCRYPTION_KEY format" in str(caught.value)
        assert not leaks(str(caught.value))

    def test_the_rotation_list_names_itself_and_the_bad_entry(self, ring_env):
        """ENCRYPTION_KEYS overrides ENCRYPTION_KEY, so a refusal that named
        the single key would send the operator to a variable that is fine. The
        position is the one the operator counts: a blank entry is an entry."""
        ring_env(key=_working_key(), keys=f"{_working_key()},,{MALFORMED_KEY}")
        with pytest.raises(oauth_states.RingUnavailable) as caught:
            oauth_states.ring()
        message = str(caught.value)
        assert "Invalid ENCRYPTION_KEYS format: entry 3 of 3" in message
        assert not leaks(message)

    def test_a_rotation_list_of_separators_names_no_key(self, ring_env):
        ring_env(key=_working_key(), keys=" , ")
        with pytest.raises(oauth_states.RingUnavailable, match="ENCRYPTION_KEYS"):
            oauth_states.ring()

    def test_a_blank_rotation_list_is_absent_not_a_shadow(self, ring_env):
        """Saved blank, it is unset — the working ENCRYPTION_KEY is used."""
        ring_env(key=_working_key(), keys="   ")
        keys = oauth_states.ring()
        assert keys.decrypt(keys.encrypt("a token")) == "a token"

    def test_an_undecodable_byte_is_refused_and_nothing_in_the_chain_holds_it(
        self, ring_env
    ):
        """A byte the environment could not decode arrives as a lone surrogate
        and fails to encode. The codec's error quotes it — and, attached as any
        exception's `__context__`, carries the whole key as `.object`, rendered
        or not. Nothing reachable from the refusal may hold either."""
        ring_env(key=MALFORMED_KEY + "\udcff")
        with pytest.raises(oauth_states.RingUnavailable) as caught:
            oauth_states.ring()
        assert "undecodable byte" in str(caught.value)
        chain, exc = [], caught.value
        while exc is not None and exc not in chain:
            chain.append(exc)
            exc = exc.__cause__ or exc.__context__
        for link in chain:
            text = str(link) + repr(link.args)
            assert not isinstance(link, UnicodeError), chain
            assert "udcff" not in text and "\udcff" not in text
            assert not leaks(text)

    def test_a_working_ring_is_built(self, ring_env):
        ring_env(key=_working_key())
        keys = oauth_states.ring()
        assert keys.decrypt(keys.encrypt("a token")) == "a token"


class TestTheRefreshLegFlipsNothing:
    """The fail-closed flip commits BEFORE it raises, so a flip made on a
    missing key survives restoring the key: the account stays
    `reauth_required` and the clock's reauth leg prompts its owner weekly
    until they reconnect."""

    async def test_load_credential_reads_and_flips_nothing(self, ring_env):
        ring_env()
        conn = _Conn()
        with pytest.raises(oauth_states.RingUnavailable):
            await ig_login_oauth.load_credential(
                conn, credential_id="cred-1", captured=None
            )
        assert conn.statements == [] and conn.commits == 0

    async def test_the_refresh_executor_raises_it_and_calls_no_provider(
        self, ring_env, monkeypatch
    ):
        """Raised, the job's own retry budget runs; the credential stays
        `active` and the next refresh after the key is restored goes
        through."""
        ring_env()
        conn = _Conn()
        monkeypatch.setattr(unit_of_work, "poller_session_factory", _factory_over(conn))
        called = []

        async def refresh(token):  # pragma: no cover — must not be reached
            called.append(token)

        deps = SimpleNamespace(engine=object(), refresh=refresh)
        with pytest.raises(oauth_states.RingUnavailable):
            await credential_lifecycle.refresh_credential(deps, object(), _job())
        assert called == []
        assert conn.writes() == [] and conn.commits == 0

    async def test_missing_capture_under_a_working_ring_refuses_the_read(
        self, ring_env
    ):
        ring_env(key=_working_key())
        conn = _Conn()
        with pytest.raises(oauth_states.OAuthStateRefused):
            await ig_login_oauth.load_credential(
                conn, credential_id="cred-1", captured=None
            )
        assert conn.statements == [] and conn.commits == 0


class TestThePublishReadIsNotADeadToken:
    async def test_token_for_account_raises_it_not_a_dead_credential(
        self, ring_env, monkeypatch
    ):
        ring_env()
        monkeypatch.setattr(ig_credentials, "unit_of_work", _uow_answering(LIVE_ROW))
        with pytest.raises(oauth_states.RingUnavailable):
            await ig_credentials.token_for_account(
                object(), "17841400000000001", workspace_id="ws-1"
            )

    async def test_control_a_corrupt_row_under_a_working_ring_is_dead(
        self, ring_env, monkeypatch
    ):
        ring_env(key=_working_key())
        monkeypatch.setattr(ig_credentials, "unit_of_work", _uow_answering(LIVE_ROW))
        with pytest.raises(ig_credentials.IgCredentialDead):
            await ig_credentials.token_for_account(
                object(), "17841400000000001", workspace_id="ws-1"
            )

    async def test_the_adapter_sends_nothing_and_blames_no_account(self):
        """Code 0, as the floor's refusal: nothing left the process. Not 190 —
        the pipeline hands that to a human as a dead credential at once — and
        not untyped: out of `publish` the pipeline reads an untyped exception
        as a lost response, and a story never sent would park as "maybe
        posted"."""

        async def token_for_account(ref, *, workspace_id=None):
            raise oauth_states.RingUnavailable("ENCRYPTION_KEY not configured.")

        def handler(request):  # pragma: no cover — nothing may be sent
            raise AssertionError("a call went out without a token")

        adapter = InstagramGraphAdapter(
            token_for_account=token_for_account,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            resolver=lambda host: ["93.184.216.34"],
        )
        try:
            for effect in (
                lambda: adapter.create_container(
                    "17841400000000001",
                    media_url="u",
                    media_kind="image",
                    workspace_id="ws-1",
                ),
                lambda: adapter.publish(
                    "17841400000000001", "ctr-1", workspace_id="ws-1"
                ),
            ):
                with pytest.raises(MetaRetryableError) as info:
                    await effect()
                assert info.value.code == 0
                assert "key ring" in str(info.value)
                assert not _dead_credential(info.value)
        finally:
            await adapter.aclose()


class TestTheDriveReadIsNotADeadGrant:
    async def test_token_for_workspace_raises_it_not_a_dead_grant(
        self, ring_env, monkeypatch
    ):
        """`DriveCredentialDead` flips every source of the workspace to
        `error` and alerts its owner to reconnect. `RingUnavailable` rides the
        sync's ladder with the sources `active`, and a card's media fetch is
        loud about it rather than resending it as a blip."""
        ring_env()
        monkeypatch.setattr(
            drive_credentials, "poller_session_factory", _factory_over(_Rows(LIVE_ROW))
        )
        with pytest.raises(oauth_states.RingUnavailable):
            await drive_credentials.token_for_workspace(object(), "ws-1")

    async def test_control_a_corrupt_row_under_a_working_ring_is_dead(
        self, ring_env, monkeypatch
    ):
        ring_env(key=_working_key())
        monkeypatch.setattr(
            drive_credentials, "poller_session_factory", _factory_over(_Rows(LIVE_ROW))
        )
        with pytest.raises(drive_credentials.DriveCredentialDead):
            await drive_credentials.token_for_workspace(object(), "ws-1")

    async def test_the_sync_does_not_file_it_as_a_dead_source(self):
        """`media_sync` flips a source to `error` and alerts only for its two
        persistent classes. `RingUnavailable` is a `StorydumpError` like them,
        so a broad catch there would file a ring outage as a dead source: it
        must pass to the lane's ladder with the source untouched."""
        from src.services.target import media_sync

        async def list_changes(config, checkpoint, *, source_id, workspace_id):
            raise oauth_states.RingUnavailable("ENCRYPTION_KEY not configured.")

        def factory():  # pragma: no cover — the fault must not reach a write
            raise AssertionError("the source was written to")

        adapter = SimpleNamespace(list_changes=list_changes)
        with pytest.raises(oauth_states.RingUnavailable):
            await media_sync._call_provider(
                adapter,
                factory,
                _job(),
                config={},
                checkpoint=None,
                source_id="src-1",
                workspace_id="ws-1",
            )

    async def test_a_cards_media_fetch_is_loud_not_a_blip(self, monkeypatch):
        """A blip (`MediaTransient`) from `_card_media_fetch` costs the card its
        picture quietly, at WARNING. A fault that is neither the file's nor the
        network's stays loud and counted, as a dead grant does — so it must
        pass unwrapped."""
        from src.worker import _card_media_fetch

        async def fetch_bytes(config, file_ref, **kwargs):
            raise oauth_states.RingUnavailable("ENCRYPTION_KEY not configured.")

        from src.services.target import unit_of_work
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def session():
            yield _Rows({"provider": "gdrive", "config": {"folder_ref": "root"}})

        monkeypatch.setattr(unit_of_work, "poller_session_factory", lambda *a: session)
        fetch = _card_media_fetch(
            object(), {"gdrive": SimpleNamespace(fetch_bytes=fetch_bytes)}
        )
        with pytest.raises(oauth_states.RingUnavailable):
            await fetch(
                {
                    "kind": "image",
                    "source_id": "src-1",
                    "workspace_id": "ws-1",
                    "ref": "file-1",
                }
            )


class TestTheRevokeIsNotAbandoned:
    async def test_revoke_raises_it_reads_nothing_and_audits_nothing(
        self, ring_env, monkeypatch
    ):
        """RETRYABLE, like a 5xx: the payload is fine and a restored key reads
        it. Audited as undecryptable, the job would succeed and the revocation
        be abandoned for good, with the grant still live at Google."""
        ring_env()
        conn = _Conn()
        monkeypatch.setattr(unit_of_work, "poller_session_factory", _factory_over(conn))
        audits = []

        async def audit(*args):  # pragma: no cover — must not be reached
            audits.append(args)

        async def revoke_token(client, *, token):  # pragma: no cover
            raise AssertionError("Google was called without a readable grant")

        monkeypatch.setattr(credential_lifecycle, "_audit_revoke_failed", audit)
        monkeypatch.setattr(
            credential_lifecycle.google_oidc, "revoke_token", revoke_token
        )
        with pytest.raises(oauth_states.RingUnavailable):
            await credential_lifecycle.revoke_workspace_credentials(
                SimpleNamespace(engine=object()), object(), _job()
            )
        assert audits == [] and not conn.writes()

    async def test_control_a_corrupt_row_under_a_working_ring_is_audited(
        self, ring_env, monkeypatch
    ):
        ring_env(key=_working_key())
        monkeypatch.setattr(
            unit_of_work, "poller_session_factory", _factory_over(_Conn())
        )
        audits = []

        async def audit(factory, job, provider, reason):
            audits.append(reason)

        monkeypatch.setattr(credential_lifecycle, "_audit_revoke_failed", audit)
        outcome = await credential_lifecycle.revoke_workspace_credentials(
            SimpleNamespace(engine=object()), object(), _job()
        )
        assert outcome == "undecryptable" and audits == ["undecryptable"]

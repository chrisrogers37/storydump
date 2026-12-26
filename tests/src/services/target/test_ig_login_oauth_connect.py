"""The Instagram connect leg — what the exchange makes of Meta's answers, and
which state the connect route mints (#1220; #1041).

Driven through the egress seam the way `test_google_drive_oauth.py` drives the
Drive exchange, except that this leg makes THREE provider calls in sequence
(code → short-lived token, short-lived → long-lived, token → profile), so the
fake answers a queue rather than one body. Nothing here touches a database.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from src.services.target import egress
from src.services.target import ig_login_oauth as ig
from src.services.target import oauth_states

REDIRECT = "https://api.test/auth/instagram-login/callback"
APP_ID = "1234567890"
APP_SECRET = "shh"

PERMISSIONS = "instagram_business_basic,instagram_business_content_publish"
BASIC, PUBLISH = PERMISSIONS.split(",")
#: How a refusal words what several answers have in common.
NEITHER = f"without {BASIC}, {PUBLISH}"
ODD = "with an entry that is no name"
SHORT = {
    "data": [
        {
            "permissions": PERMISSIONS,
            "access_token": "IGQVJ-short",
            "user_id": 17841400000000001,
        }
    ]
}
LONG = {"access_token": "IGQVJ-long", "token_type": "bearer", "expires_in": 5184000}
PROFILE = {"user_id": "17841400000000001", "username": "example.brand", "id": "9"}

#: What the requests carry, and Meta's own words: no refusal repeats any of them.
SENT_CODE = "code-sentinel"
SENT_SECRET = "secret-sentinel"
SENT_TOKEN = "IGQVJ-sentinel"
SENT_SHORT = {"data": [{"access_token": SENT_TOKEN, "permissions": PERMISSIONS}]}
META_TEXT = "message-text-sentinel"
#: A refused call's body as Meta shapes it, its message echoing the request.
META_REFUSAL = {
    "error": {
        "message": f"{META_TEXT} {SENT_CODE} {SENT_SECRET} {SENT_TOKEN}",
        "type": "OAuthException",
        "code": 190,
        "error_subcode": 463,
        "fbtrace_id": "AbC123xyz",
    }
}


def queued_egress(monkeypatch, answers):
    """Patch `egress.request` to answer *answers* in order — each a
    ``(status, body)`` — and record every call's shape."""
    calls = []
    queue = list(answers)

    async def fake_request(client, method, url, *, policy=None, **kwargs):
        calls.append({"method": method, "url": url, "policy": policy, **kwargs})
        status, body = queue.pop(0)
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(
            status, content=content, headers={"content-type": "application/json"}
        )

    monkeypatch.setattr(egress, "request", fake_request)
    return calls


async def _exchange(code="c0de#_", client_secret=APP_SECRET):
    async with httpx.AsyncClient() as client:
        return await ig.exchange_code(
            client,
            code=code,
            redirect_uri=REDIRECT,
            client_id=APP_ID,
            client_secret=client_secret,
        )


class TestExchangeCode:
    async def test_three_calls_in_order_and_the_grant_carries_who_it_is_for(
        self, monkeypatch
    ):
        calls = queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (200, PROFILE)])
        before = datetime.now(timezone.utc)
        grant = await _exchange()

        assert [c["method"] for c in calls] == ["POST", "GET", "GET"]
        assert calls[0]["url"] == ig.TOKEN_URL
        # The `#_` suffix Instagram appends to codes is stripped before the
        # exchange.
        assert calls[0]["data"] == {
            "client_id": APP_ID,
            "client_secret": APP_SECRET,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT,
            "code": "c0de",
        }

        assert calls[1]["url"] == ig.LONG_LIVED_URL
        assert calls[1]["params"] == {
            "grant_type": "ig_exchange_token",
            "client_secret": APP_SECRET,
            "access_token": "IGQVJ-short",
        }
        assert calls[2]["url"] == ig.PROFILE_URL
        assert calls[2]["params"] == {"fields": "id,user_id,username"}
        assert calls[2]["headers"]["Authorization"] == f"Bearer {LONG['access_token']}"
        assert grant.access_token == "IGQVJ-long"
        assert grant.ig_user_id == "17841400000000001"
        assert grant.username == "example.brand"
        # The app-scoped id is the profile's own `id`, never the account's.
        assert grant.app_scoped_id == "9"
        assert grant.expires_at is not None and grant.expires_at > before

    @pytest.mark.parametrize(
        "permissions",
        [
            pytest.param(
                "instagram_business_content_publish, extra_permission,"
                " instagram_business_basic,instagram_business_basic",
                id="text",
            ),
            pytest.param(
                [
                    "instagram_business_content_publish",
                    " extra_permission",
                    "instagram_business_basic",
                    "instagram_business_basic",
                ],
                id="list",
            ),
        ],
    )
    @pytest.mark.parametrize("wrapped", [False, True], ids=["flat", "wrapped"])
    async def test_the_permissions_may_be_text_or_a_list_in_any_order_with_extras(
        self, monkeypatch, permissions, wrapped
    ):
        row = {**SHORT["data"][0], "permissions": permissions}
        short = {"data": [row]} if wrapped else row
        calls = queued_egress(monkeypatch, [(200, short), (200, LONG), (200, PROFILE)])
        await _exchange()
        assert len(calls) == 3

    @pytest.mark.parametrize(
        ("fields", "came"),
        [
            ({}, "NoneType"),
            ({"permissions": None}, "NoneType"),
            ({"permissions": ""}, f"str {NEITHER}"),
            ({"permissions": BASIC}, f"str without {PUBLISH}"),
            ({"permissions": PUBLISH}, f"str without {BASIC}"),
            ({"permissions": PERMISSIONS + "_other"}, f"str without {PUBLISH}"),
            ({"permissions": PERMISSIONS.upper()}, f"str {NEITHER}"),
            ({"permissions": PERMISSIONS + ", "}, f"str {ODD}"),
            ({"permissions": PERMISSIONS + ",a b"}, f"str {ODD}"),
            ({"permissions": []}, f"list {NEITHER}"),
            ({"permissions": [BASIC]}, f"list without {PUBLISH}"),
            ({"permissions": [PUBLISH]}, f"list without {BASIC}"),
            ({"permissions": [PERMISSIONS]}, f"list {NEITHER}"),
            ({"permissions": [BASIC, PUBLISH, "a b"]}, f"list {ODD}"),
            ({"permissions": [BASIC, PUBLISH, ""]}, f"list {ODD}"),
            ({"permissions": [BASIC, PUBLISH, None]}, "list with NoneType"),
            ({"permissions": [[BASIC, PUBLISH]]}, "list with list"),
            ({"permissions": 7}, "int"),
            ({"permissions": True}, "bool"),
            ({"permissions": {"granted": PERMISSIONS}}, "dict"),
        ],
    )
    async def test_requires_both_permissions_on_the_issued_grant(
        self, monkeypatch, fields, came
    ):
        """The refusal names the form or what is missing, never what was sent."""
        calls = queued_egress(
            monkeypatch, [(200, {"access_token": SENT_TOKEN, **fields})]
        )
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "permissions_unconfirmed"
        assert info.value.detail == f"permissions came as {came}"
        assert len(calls) == 1

    @pytest.mark.parametrize(
        "body",
        [
            {**SHORT, "permissions": PERMISSIONS},
            {**SHORT, "access_token": SENT_TOKEN},
            {**SHORT["data"][0], "data": []},
            {"data": [{**SHORT["data"][0], **SENT_SHORT}]},
            {**SHORT, **META_REFUSAL},
            {**SHORT["data"][0], "error_type": "OAuthException"},
            {"data": [{**SHORT["data"][0], "error_message": META_TEXT}]},
            {**SHORT["data"][0], "access_token": " \t"},
            {"data": SHORT["data"] * 2},
            {"data": [{"access_token": SENT_TOKEN}, {"permissions": PERMISSIONS}]},
            {"data": [None]},
            {"data": SHORT["data"][0]},
        ],
    )
    async def test_rejects_ambiguous_or_malformed_grant_envelopes(
        self, monkeypatch, body
    ):
        calls = queued_egress(monkeypatch, [(200, body)])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "malformed_response"
        assert META_TEXT not in str(info.value)
        assert len(calls) == 1

    @pytest.mark.parametrize(
        "body",
        [
            {**LONG, "access_token": " \t"},
            {**LONG, **META_REFUSAL},
            {**LONG, **SENT_SHORT},
        ],
    )
    async def test_malformed_long_grant_stops_before_profile(self, monkeypatch, body):
        calls = queued_egress(monkeypatch, [(200, SHORT), (200, body)])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "malformed_response"
        assert META_TEXT not in str(info.value)
        assert len(calls) == 2

    async def test_only_the_literal_fragment_suffix_is_stripped_from_the_code(
        self, monkeypatch
    ):
        """`rstrip("#_")` would also eat a trailing `_` that is part of the
        code and turn a valid grant into an intermittent `exchange_failed`."""
        calls = queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (200, PROFILE)])
        await _exchange("AQBx_")
        assert calls[0]["data"]["code"] == "AQBx_"

    async def test_every_call_goes_through_the_floor_with_a_timeout_class(
        self, monkeypatch
    ):
        calls = queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (200, PROFILE)])
        await _exchange()
        # The one-time code is sent once. The attempts left are for a connection
        # that never opened.
        assert calls[0]["policy"] == egress.EgressPolicy(
            timeout_class="standard", retry_after_send=False, allow_redirects=False
        )
        repeatable = egress.EgressPolicy(timeout_class="standard")
        assert [c["policy"] for c in calls[1:]] == [repeatable, repeatable]

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param({"error_message": "Invalid code"}, id="no-error-object"),
            pytest.param(b"[" * 100_000 + b"]" * 100_000, id="nested-past-the-parser"),
            pytest.param(b'{"error": {"code": Infinity}}', id="an-infinite-code"),
        ],
    )
    async def test_a_refused_code_is_named_exchange_failed(self, monkeypatch, body):
        """A refusal is named whatever its body holds: Meta's fields are read
        without raising, so the callback gets its refusal."""
        queued_egress(monkeypatch, [(400, body)])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "exchange_failed"
        assert "IGQVJ" not in str(info.value)

    async def test_a_short_lived_answer_without_a_token_is_malformed(self, monkeypatch):
        queued_egress(monkeypatch, [(200, {"data": [{"user_id": 1}]})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "malformed_response"

    async def test_a_refused_long_lived_exchange_is_named(self, monkeypatch):
        queued_egress(monkeypatch, [(200, SHORT), (400, {"error": {"message": "no"}})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "long_lived_failed"

    async def test_a_refused_profile_read_is_named(self, monkeypatch):
        queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (401, {})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "profile_failed"

    async def test_a_profile_without_a_user_id_is_malformed(self, monkeypatch):
        queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (200, {"id": "9"})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "malformed_response"

    @pytest.mark.parametrize(
        "granted, call, sent",
        [
            ([], "token endpoint", (SENT_SECRET, SENT_CODE)),
            ([SENT_SHORT], "long-lived exchange", (SENT_SECRET, SENT_TOKEN)),
            (
                [SENT_SHORT, {"access_token": SENT_TOKEN}],
                "profile read",
                (SENT_TOKEN, SENT_TOKEN),
            ),
        ],
    )
    async def test_a_refusal_names_metas_four_fields_and_nothing_else(
        self, monkeypatch, caplog, granted, call, sent
    ):
        """The callback logs the refusal's message: Meta's code, subcode, type
        and trace id, what the call sent redacted from the two text fields,
        and never the code, the secret, a token or Meta's text."""
        caplog.set_level("DEBUG")
        refusal = {
            "error": {
                **META_REFUSAL["error"],
                "type": f"OAuthException {sent[0]}",
                "fbtrace_id": f"trace-for-tests {sent[1]}",
            }
        }
        answers = [(200, body) for body in granted] + [(400, refusal)]
        queued_egress(monkeypatch, answers)
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange(code=f"{SENT_CODE}#_", client_secret=SENT_SECRET)
        assert info.value.detail == (
            f"{call} answered 400; Meta error code=190 subcode=463"
            " type=OAuthException <token> fbtrace_id=trace-for-tests <token>"
        )
        said, exc = [r.getMessage() for r in caplog.records], info.value
        while exc is not None:
            said += [str(exc), repr(exc)]
            exc = exc.__cause__ or exc.__context__
        for sentinel in (SENT_CODE, SENT_SECRET, SENT_TOKEN, META_TEXT):
            assert not [line for line in said if sentinel in line]

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param(b"<html>", id="not-json"),
            pytest.param(b"[" * 100_000 + b"]" * 100_000, id="nested-past-the-parser"),
        ],
    )
    async def test_a_body_that_is_not_json_is_malformed_not_a_crash(
        self, monkeypatch, body
    ):
        queued_egress(monkeypatch, [(200, body)])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _exchange()
        assert info.value.reason == "malformed_response"
        assert info.value.detail == "the endpoint did not answer JSON"

    def test_every_reason_the_leg_can_raise_is_in_the_closed_set(self):
        for reason in (
            "exchange_failed",
            "malformed_response",
            "permissions_unconfirmed",
            "long_lived_failed",
            "profile_failed",
        ):
            assert reason in ig.REASONS

    def test_an_unknown_reason_cannot_be_raised(self):
        with pytest.raises(ValueError):
            ig.IgOAuthRefused("something_else")


async def _identity(token="IGQVJ-long"):
    async with httpx.AsyncClient() as client:
        return await ig.read_identity(
            client, token, policy=egress.EgressPolicy(timeout_class="standard")
        )


class TestReadIdentity:
    """The one `/me` read both the exchange and the reconciliation of older
    credentials make (#1644): who this token is for, the person's
    app-scoped id and the account's own id kept apart."""

    async def test_one_get_through_the_floor_asks_for_both_ids_and_the_handle(
        self, monkeypatch
    ):
        calls = queued_egress(monkeypatch, [(200, PROFILE)])
        identity = await _identity()
        assert len(calls) == 1
        assert (calls[0]["method"], calls[0]["url"]) == ("GET", ig.PROFILE_URL)
        assert calls[0]["params"] == {"fields": "id,user_id,username"}
        assert calls[0]["headers"]["Authorization"] == f"Bearer {LONG['access_token']}"
        assert calls[0]["policy"] is not None
        assert identity == ig.IgIdentity(
            app_scoped_id="9", user_id="17841400000000001", username="example.brand"
        )

    async def test_the_app_scoped_id_is_never_assumed_to_be_the_account_id(
        self, monkeypatch
    ):
        """No `id`: the account id is read, and nothing is inferred from it."""
        queued_egress(monkeypatch, [(200, {"user_id": "17841400000000001"})])
        identity = await _identity()
        assert identity.user_id == "17841400000000001"
        assert identity.app_scoped_id is None
        queued_egress(monkeypatch, [(200, {**PROFILE, "id": PROFILE["user_id"]})])
        same = await _identity()
        assert same.app_scoped_id == same.user_id == "17841400000000001", (
            "equal only because Meta said so, not because one was derived"
        )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("9", "9"),
            ("1" * 64, "1" * 64),
            (123456789012345678, "123456789012345678"),
            ("1" * 65, None),
            ("", None),
            (" 12", None),
            ("12 ", None),
            ("12a", None),
            ("-5", None),
            (-5, None),
            ("٣٤٥", None),
            (True, None),
            (1.5, None),
            ([9], None),
            ({"id": 9}, None),
            (None, None),
        ],
        ids=lambda v: repr(v)[:24],
    )
    async def test_an_id_that_is_not_digits_is_none(self, monkeypatch, raw, expected):
        queued_egress(monkeypatch, [(200, {**PROFILE, "id": raw})])
        assert (await _identity()).app_scoped_id == expected

    async def test_a_profile_without_a_user_id_is_malformed(self, monkeypatch):
        queued_egress(monkeypatch, [(200, {"id": "9", "username": "example.brand"})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _identity()
        assert info.value.reason == "malformed_response"

    async def test_a_refused_read_is_named_and_never_carries_the_token(
        self, monkeypatch
    ):
        queued_egress(monkeypatch, [(401, {"error": {"message": "IGQVJ-long"}})])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _identity()
        assert info.value.reason == "profile_failed"
        assert "IGQVJ" not in str(info.value)

    async def test_a_body_that_is_not_an_object_is_malformed(self, monkeypatch):
        queued_egress(monkeypatch, [(200, [PROFILE])])
        with pytest.raises(ig.IgOAuthRefused) as info:
            await _identity()
        assert info.value.reason == "malformed_response"


class TestTheGrantCarriesTheIdentity:
    async def test_the_exchange_keeps_the_two_ids_apart(self, monkeypatch):
        queued_egress(monkeypatch, [(200, SHORT), (200, LONG), (200, PROFILE)])
        grant = await _exchange()
        assert (grant.ig_user_id, grant.app_scoped_id) == ("17841400000000001", "9")

    async def test_an_exchange_whose_profile_has_no_usable_id_still_grants(
        self, monkeypatch
    ):
        """The exchange does not judge the id: a deployment without the past-posts source
        connects as usual, and the callback that needs the id is the
        one that refuses."""
        queued_egress(
            monkeypatch, [(200, SHORT), (200, LONG), (200, {**PROFILE, "id": "x"})]
        )
        grant = await _exchange()
        assert grant.app_scoped_id is None
        assert grant.ig_user_id == "17841400000000001"

    def test_a_grant_built_without_an_app_scoped_id_has_none(self):
        grant = ig.IgGrant("tok", None, "17841400000000001", "example.brand")
        assert grant.app_scoped_id is None


class TestAuthorizationUrl:
    def test_asks_instagram_for_the_two_scopes_with_the_state(self):
        url = ig.authorization_url("st4te", redirect_uri=REDIRECT, client_id=APP_ID)
        parts = urlsplit(url)
        q = parse_qs(parts.query)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == ig.AUTHORIZE_URL
        assert parts.netloc == "api.instagram.com"
        assert q["state"] == ["st4te"]
        assert q["client_id"] == [APP_ID]
        assert q["redirect_uri"] == [REDIRECT]
        assert q["response_type"] == ["code"]
        assert set(q["scope"][0].split(",")) == set(ig.REQUIRED_SCOPES)

    def test_the_path_keeps_its_trailing_slash(self):
        """Without the slash an iPhone hands the page to the Instagram app,
        which cannot finish the login: its app-link file leaves only
        `/oauth/authorize/*` to the browser."""
        url = ig.authorization_url("st4te", redirect_uri=REDIRECT, client_id=APP_ID)
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc, parts.path) == (
            "https",
            "api.instagram.com",
            "/oauth/authorize/",
        )
        assert set(parse_qs(parts.query)) == {
            "client_id",
            "redirect_uri",
            "scope",
            "response_type",
            "state",
        }


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _Conn:
    def __init__(self, value):
        self._value = value
        self.params = None

    async def execute(self, statement, params=None):
        self.params = params
        return _ScalarResult(self._value)


class _CapturingConn:
    def __init__(self):
        self.statements = []

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params))

        class _R:
            def scalar_one(self_inner):
                return "cred-1"

        return _R()


class TestStoreCredentialIsAnUpsert:
    """One write for connect AND reconnect (a reconnect replaces the payload
    in place, same row id). The property itself is proven against a real
    database by `tests/scripts/test_l6_ig_login_oauth.py`; this pins the SQL
    shape that makes it so,
    including the partial index's predicate Postgres needs to infer it."""

    async def test_the_insert_carries_the_in_place_replacement(self, monkeypatch):
        class _Ring:
            def encrypt(self, token):
                return f"enc({token})"

        monkeypatch.setattr(ig, "ring", lambda: _Ring())
        conn = _CapturingConn()
        cid = await ig.store_credential(
            conn, workspace_id="ws", ig_account_id="acct", token="t0k"
        )
        assert cid == "cred-1"
        ((sql, params),) = conn.statements
        assert "ON CONFLICT (workspace_id, ig_account_id, provider)" in sql
        # Armed for the refresh leg, but NOT immediately: Meta refuses to
        # refresh a token younger than 24h, and an immediate refresh would be
        # a definitive 400 that marks a brand-new credential dead.
        assert f"now() + interval '{ig.FIRST_REFRESH_INTERVAL}'" in sql
        assert "next_refresh_at = now()," not in sql and "now(), 'active'" not in sql

        assert "WHERE ig_account_id IS NOT NULL" in sql
        assert "DO UPDATE SET encrypted_payload = EXCLUDED.encrypted_payload" in sql
        assert "state = 'active'" in sql
        assert params["payload"] == "enc(t0k)" and "t0k" not in sql

    def test_the_first_refresh_clears_metas_minimum_age_and_matches_the_05_cadence(
        self,
    ):
        assert ig.FIRST_REFRESH_INTERVAL == "7 days"


class TestConnectPurpose:
    """Which state the connect route mints — the same three-way answer the Drive
    route gets from `google_drive_oauth.connect_purpose`."""

    async def test_an_account_that_is_not_this_workspaces_is_none(self):
        assert (
            await ig.connect_purpose(_Conn(None), workspace_id="ws", ig_account_id="a")
            is None
        )

    async def test_a_never_credentialed_account_connects(self):
        assert (
            await ig.connect_purpose(_Conn(False), workspace_id="ws", ig_account_id="a")
            == "connect"
        )

    async def test_a_credentialed_account_reconnects(self):
        assert (
            await ig.connect_purpose(_Conn(True), workspace_id="ws", ig_account_id="a")
            == "reconnect"
        )

    async def test_the_query_binds_both_keys(self):
        conn = _Conn(False)
        await ig.connect_purpose(conn, workspace_id="ws-1", ig_account_id="acct-1")
        assert conn.params["ws"] == "ws-1" and conn.params["acct"] == "acct-1"
        assert conn.params["provider"] == ig.PROVIDER


class _RetireConn:
    """Records the statement and params, and answers with a rowcount."""

    def __init__(self, rowcount=0):
        self.statements = []
        self._rowcount = rowcount

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params))

        class _R:
            rowcount = self._rowcount

        return _R()


class TestRetireLiveStates:
    """A new start, disconnect or membership removal retires matching
    states in one statement, never an unselective one."""

    async def test_liveness_is_always_in_the_where_and_provider_when_given(self):
        conn = _RetireConn()
        await oauth_states.retire_live_states(conn, provider="telegram", user_id="u-1")
        ((sql, params),) = conn.statements
        assert sql.startswith("UPDATE oauth_states SET consumed_at = now() WHERE ")
        assert "provider = :provider" in sql and "consumed_at IS NULL" in sql
        assert params == {"provider": "telegram", "uid": "u-1"}

    async def test_the_selectors_given_are_anded(self):
        """Every selector given narrows the one statement: its WHERE is the
        conjunction of liveness and each selector, in a fixed order."""
        conn = _RetireConn()
        await oauth_states.retire_live_states(
            conn,
            provider="ig_login",
            purpose="reconnect",
            user_id="u-1",
            workspace_id="ws-1",
            reconnect_target="acct-1",
        )
        ((sql, params),) = conn.statements
        assert sql == (
            "UPDATE oauth_states SET consumed_at = coalesce(consumed_at, now()), "
            "expires_at = least(expires_at, clock_timestamp())"
            " WHERE (consumed_at IS NULL OR expires_at > clock_timestamp())"
            " AND provider = :provider AND purpose = :purpose AND user_id = :uid"
            " AND workspace_id = :ws AND reconnect_target = :target"
        )
        assert params == {
            "provider": "ig_login",
            "purpose": "reconnect",
            "uid": "u-1",
            "ws": "ws-1",
            "target": "acct-1",
        }

    async def test_a_removal_selects_by_user_and_workspace_across_providers(self):
        conn = _RetireConn()
        await oauth_states.retire_live_states(conn, user_id="u-1", workspace_id="ws-1")
        ((sql, params),) = conn.statements
        assert "consumed_at IS NULL" in sql and "provider" not in sql
        assert "user_id = :uid" in sql and "workspace_id = :ws" in sql
        assert params == {"uid": "u-1", "ws": "ws-1"}

    @pytest.mark.parametrize(
        "kwargs",
        [
            {},
            {"provider": "telegram"},
            {"purpose": "link"},
            {"provider": "telegram", "purpose": "link"},
        ],
        ids=["nothing", "provider_only", "purpose_only", "provider_and_purpose"],
    )
    async def test_a_call_without_a_user_workspace_or_target_is_refused(self, kwargs):
        conn = _RetireConn()
        with pytest.raises(ValueError, match="a user, a workspace or a reconnect"):
            await oauth_states.retire_live_states(conn, **kwargs)
        assert conn.statements == []

    @pytest.mark.parametrize(
        "kwargs,fragment,params",
        [
            (
                {"purpose": "link", "user_id": "u-1"},
                "user_id = :uid",
                {"provider": "telegram", "purpose": "link", "uid": "u-1"},
            ),
            (
                {"purpose": "bind", "workspace_id": "ws-1"},
                "workspace_id = :ws",
                {"provider": "telegram", "purpose": "bind", "ws": "ws-1"},
            ),
            (
                {"reconnect_target": "acct-1"},
                "reconnect_target = :target",
                {"provider": "telegram", "target": "acct-1"},
            ),
        ],
        ids=["link-by-user", "bind-by-workspace", "reconnect-by-target"],
    )
    async def test_each_selector_adds_its_own_predicate(self, kwargs, fragment, params):
        conn = _RetireConn()
        await oauth_states.retire_live_states(conn, provider="telegram", **kwargs)
        ((sql, bound),) = conn.statements
        assert fragment in sql
        assert bound == params

    async def test_the_ids_are_coerced_to_str(self):
        import uuid

        target = uuid.uuid4()
        conn = _RetireConn()
        await oauth_states.retire_live_states(
            conn, provider="ig_login", reconnect_target=target
        )
        assert conn.statements[0][1]["target"] == str(target)

    @pytest.mark.parametrize("rowcount", [0, 1, 3])
    async def test_the_count_of_retired_rows_is_returned(self, rowcount):
        conn = _RetireConn(rowcount)
        assert (
            await oauth_states.retire_live_states(
                conn, provider="telegram", user_id="u-1"
            )
            == rowcount
        )

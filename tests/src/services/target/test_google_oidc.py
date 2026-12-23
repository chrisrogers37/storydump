"""Google sign-in — the three legs, unit-gated at zero network cost.

The claim checks are the load-bearing half: OIDC Core §3.1.3.7's `iss`,
`aud`, `exp`, `nonce` and `sub` each refused by name, and the email only
carried when Google marked it verified (identity keys on `sub`; the
email is metadata). The exchange is driven through the egress seam so the
request shape — endpoint, grant type, redirect URI — is pinned without a
provider call.
"""

from __future__ import annotations

import base64
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from src.services.target import google_oidc as oidc
from src.services.target.egress import EgressPolicy
from tests.src.api.conftest import unsigned_id_token
from tests.src.services.target.conftest import capture_egress

CLIENT_ID = "cid.apps.googleusercontent.com"
STATE = "state-abc"


def _claims(**over) -> dict:
    """The default claim set as a dict — the shared builder's token, decoded."""
    defaults = {
        "aud": CLIENT_ID,
        "sub": "1234567890",
        "email": "Person@Example.com",
        "name": "Person",
    }
    return oidc.decode_id_token(unsigned_id_token(STATE, **{**defaults, **over}))


class TestAuthorizationUrl:
    def test_carries_state_and_a_derived_nonce(self):
        url = oidc.authorization_url(
            client_id=CLIENT_ID,
            redirect_uri="https://api.test/auth/google/callback",
            state=STATE,
        )
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.netloc == "accounts.google.com"
        q = parse_qs(parts.query)
        assert q["response_type"] == ["code"]
        assert q["client_id"] == [CLIENT_ID]
        assert q["redirect_uri"] == ["https://api.test/auth/google/callback"]
        assert q["state"] == [STATE]
        assert q["nonce"] == [oidc.nonce_for(STATE)]
        assert set(q["scope"][0].split()) == {"openid", "email", "profile"}
        # Exactly these: the Drive leg's PKCE challenge is not
        # sign-in's, which keeps its OIDC nonce.
        assert set(q) == {
            "response_type",
            "client_id",
            "redirect_uri",
            "scope",
            "state",
            "nonce",
            "prompt",
        }

    def test_nonce_is_a_pure_function_of_the_state(self):
        assert oidc.nonce_for(STATE) == oidc.nonce_for(STATE)
        assert oidc.nonce_for(STATE) != oidc.nonce_for(STATE + "x")


class TestVerifyIdToken:
    def test_accepts_a_good_token_and_lowercases_the_verified_email(self):
        who = oidc.verify_id_token(
            _claims(), client_id=CLIENT_ID, nonce=oidc.nonce_for(STATE)
        )
        assert who.sub == "1234567890"
        assert who.email == "person@example.com"
        assert who.display_name == "Person"

    @pytest.mark.parametrize(
        "email,hd,verified,authority",
        [
            ("Person@Gmail.com", None, True, True),
            ("person@other.test", "example.com", True, True),
            ("person@other.test", None, True, False),
            ("person@other.test", "", True, False),
            ("person@other.test", True, True, False),
            ("person@gmail.com.other.test", None, True, False),
            ("person@gmail.com", None, False, False),
            ("person@other.test", "other.test", False, False),
        ],
    )
    def test_mailbox_authority(self, email, hd, verified, authority):
        who = oidc.verify_id_token(
            _claims(email=email, hd=hd, email_verified=verified),
            client_id=CLIENT_ID,
            nonce=oidc.nonce_for(STATE),
        )
        assert who.email_authoritative is authority
        assert who.email == (email.lower() if verified else None)

    def test_both_issuer_spellings_are_google(self):
        for iss in ("https://accounts.google.com", "accounts.google.com"):
            oidc.verify_id_token(
                _claims(iss=iss), client_id=CLIENT_ID, nonce=oidc.nonce_for(STATE)
            )

    def test_unverified_email_is_dropped_not_trusted(self):
        who = oidc.verify_id_token(
            _claims(email_verified=False),
            client_id=CLIENT_ID,
            nonce=oidc.nonce_for(STATE),
        )
        assert who.email is None
        assert who.sub == "1234567890"

    def test_audience_may_be_a_list(self):
        who = oidc.verify_id_token(
            _claims(aud=["other", CLIENT_ID]),
            client_id=CLIENT_ID,
            nonce=oidc.nonce_for(STATE),
        )
        assert who.sub

    @pytest.mark.parametrize(
        "over, reason",
        [
            ({"iss": "https://evil.example"}, "issuer"),
            ({"aud": "someone-else"}, "audience"),
            ({"exp": lambda now: now - 3600}, "expired"),
            ({"iat": lambda now: now + 3600}, "future"),
            ({"nonce": "not-ours"}, "nonce"),
            ({"nonce": None}, "nonce"),
            ({"sub": ""}, "subject"),
            ({"sub": None}, "subject"),
        ],
    )
    def test_each_claim_is_refused_by_name(self, over, reason):
        # Times are read when the case runs, not when pytest collects it: a
        # suite that reaches this an hour after collection would otherwise send
        # an `iat` that is no longer in the future.
        now = int(time.time())
        over = {k: v(now) if callable(v) else v for k, v in over.items()}
        with pytest.raises(oidc.OidcRefused) as exc:
            oidc.verify_id_token(
                _claims(**over), client_id=CLIENT_ID, nonce=oidc.nonce_for(STATE)
            )
        assert exc.value.reason == reason

    def test_skew_tolerance_is_bounded(self):
        now = 1_000_000
        oidc.verify_id_token(
            _claims(exp=now - oidc.CLOCK_SKEW_SECONDS + 1, iat=now - 10),
            client_id=CLIENT_ID,
            nonce=oidc.nonce_for(STATE),
            now=now,
        )
        with pytest.raises(oidc.OidcRefused):
            oidc.verify_id_token(
                _claims(exp=now - oidc.CLOCK_SKEW_SECONDS - 1, iat=now - 10),
                client_id=CLIENT_ID,
                nonce=oidc.nonce_for(STATE),
                now=now,
            )


class TestDecodeIdToken:
    def test_round_trips_the_payload(self):
        assert oidc.decode_id_token(unsigned_id_token(STATE, sub="x"))["sub"] == "x"

    @pytest.mark.parametrize(
        "token",
        [
            "",
            "a.b",
            "a.b.c.d",
            "a.!!!.c",
            "a." + base64.urlsafe_b64encode(b"[1]").decode() + ".c",
        ],
    )
    def test_malformed_is_refused(self, token):
        with pytest.raises(oidc.OidcRefused) as exc:
            oidc.decode_id_token(token)
        assert exc.value.reason == "malformed_id_token"


class TestExchangeCode:
    """Driven through the egress seam (`capture_egress`): the request shape is
    the contract, and it is pinned HERE for both Google legs — the Drive
    exchange posts through the same `code_grant`."""

    async def test_posts_the_code_grant_to_the_token_endpoint(self, monkeypatch):
        seen = capture_egress(monkeypatch, body={"id_token": "tok"})
        got = await oidc.exchange_code(
            None,
            code="c0de",
            redirect_uri="https://api.test/auth/google/callback",
            client_id=CLIENT_ID,
            client_secret="s3cret",
        )
        assert got == "tok"
        assert (seen["method"], seen["url"]) == ("POST", oidc.TOKEN_URL)
        assert seen["data"]["grant_type"] == "authorization_code"
        assert seen["data"]["code"] == "c0de"
        assert seen["data"]["redirect_uri"] == "https://api.test/auth/google/callback"
        # One code, one send. The attempts left are for a connection that never
        # opened.
        assert seen["policy"] == EgressPolicy(
            timeout_class="standard", retry_after_send=False, allow_redirects=False
        )
        # Exactly these five: the verifier the Drive leg sends
        # never rides sign-in's grant.
        assert set(seen["data"]) == {
            "code",
            "client_id",
            "client_secret",
            "redirect_uri",
            "grant_type",
        }

    async def test_token_endpoint_error_is_refused_by_name(self, monkeypatch):
        capture_egress(monkeypatch, status=400, body={"error": "invalid_grant"})
        with pytest.raises(oidc.OidcRefused) as exc:
            await oidc.exchange_code(
                None, code="c", redirect_uri="r", client_id="i", client_secret="s"
            )
        assert exc.value.reason == "exchange_failed"

    async def test_a_response_without_an_id_token_is_refused(self, monkeypatch):
        capture_egress(monkeypatch, body={"access_token": "only"})
        with pytest.raises(oidc.OidcRefused) as exc:
            await oidc.exchange_code(
                None, code="c", redirect_uri="r", client_id="i", client_secret="s"
            )
        assert exc.value.reason == "no_id_token"

    def test_the_token_host_needs_no_allowlist_widening(self):
        from src.services.target.egress import DEFAULT_ALLOWED_HOSTS

        assert urlsplit(oidc.TOKEN_URL).hostname in DEFAULT_ALLOWED_HOSTS


class TestRevokeToken:
    """#1083. The outbound half of a disconnect: telling Google, not just us.

    Best-effort lives in the CALLER; this reports and refuses to interpret.
    """

    async def test_it_posts_the_token_to_googles_revocation_endpoint(self, monkeypatch):
        seen = capture_egress(monkeypatch, status=200)
        status = await oidc.revoke_token(None, token="rt-123")
        assert status == 200
        assert seen["method"] == "POST"
        assert seen["url"] == oidc.REVOKE_URL

    async def test_the_token_rides_the_body_never_the_query_string(self, monkeypatch):
        """A URL is what reaches proxy logs and error reports; a form body is not."""
        seen = capture_egress(monkeypatch, status=200)
        await oidc.revoke_token(None, token="rt-secret")
        assert seen["data"] == {"token": "rt-secret"}
        assert "rt-secret" not in seen["url"]
        assert "params" not in seen

    async def test_it_goes_through_the_egress_floor(self, monkeypatch):
        """Hand-written through the floor, never a library. If this
        ever stops being true, `verify_id_token`'s claims-not-signature argument
        stops holding too — it rests on this transport having been floored."""
        seen = capture_egress(monkeypatch, status=200)
        await oidc.revoke_token(None, token="t")
        assert seen["policy"] is not None

    @pytest.mark.parametrize("status", [200, 400, 429, 500])
    async def test_it_reports_the_status_and_interprets_nothing(
        self, monkeypatch, status
    ):
        """Deliberately not a bool. 400 means the grant was ALREADY invalid —
        the outcome a revoke wanted — so only the caller can say whether an
        answer is a failure, and it needs to know which answer it got."""
        capture_egress(monkeypatch, status=status)
        assert await oidc.revoke_token(None, token="t") == status

    def test_the_revoke_host_needs_no_allowlist_widening(self):
        from src.services.target.egress import DEFAULT_ALLOWED_HOSTS

        assert urlsplit(oidc.REVOKE_URL).hostname in DEFAULT_ALLOWED_HOSTS

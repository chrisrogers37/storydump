"""The deauthorize route hands the revocation a verified app identity, the
subject and the payload's own order evidence (#1644).

The revocation itself (the mapping door, the per-workspace transactions, the
ordering rule, the epoch writer) is proven against PostgreSQL under the API's
role in `tests/scripts/test_past_posts_lifecycle_gate.py`. Here the seam is
patched and what crosses it is asserted exactly: which app signed the request
is decided by the setting that verified it, never by the secret's value.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging

import pytest
from fastapi.testclient import TestClient

from src.config.settings import settings
from src.services.target import past_posts_lifecycle, meta_callbacks

SUBJECT = "1234567890"
ISSUED = 1_760_000_000
_ABSENT = object()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def signed_request(secret: str, issued_at=_ABSENT) -> str:
    """A `signed_request` the way Meta builds one: the ENCODED payload signed."""
    payload = {"algorithm": "HMAC-SHA256", "user_id": SUBJECT}
    if issued_at is not _ABSENT:
        payload["issued_at"] = issued_at
    encoded = _b64url(json.dumps(payload).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256)
    return f"{_b64url(sig.digest())}.{encoded}"


@pytest.fixture
def legacy(monkeypatch):
    """Read-only account-reference hints for counts-only reconciliation."""
    seen = {"resolved": [], "conns": []}
    matched = [meta_callbacks.AccountRef("acct-1", "ws-1")]

    async def resolve(conn, subject):
        seen["conns"].append(conn)
        seen["resolved"].append(subject)
        return matched

    monkeypatch.setattr(meta_callbacks, "resolve_ig_accounts", resolve)
    seen["matched"] = matched
    return seen


@pytest.fixture
def revocations(monkeypatch, legacy):
    """Every call the route makes to the revocation, with its arguments."""
    seen = []

    async def revoke(engine, *, app_identity, subject, issued_at=None):
        seen.append(
            {
                "engine": engine,
                "app_identity": app_identity,
                "subject": subject,
                "issued_at": issued_at,
            }
        )
        return past_posts_lifecycle.SubjectRevocation(
            workspaces=2, revoked=1, held=1, excluded=3
        )

    monkeypatch.setattr(past_posts_lifecycle, "revoke_subject_authorizations", revoke)
    return seen


def arm(monkeypatch, *, instagram=None, facebook=None, app_id=None):
    monkeypatch.setattr(settings, "INSTAGRAM_APP_SECRET", instagram, raising=False)
    monkeypatch.setattr(settings, "FACEBOOK_APP_SECRET", facebook, raising=False)
    monkeypatch.setattr(settings, "INSTAGRAM_APP_ID", app_id, raising=False)


def post(app, secret, issued_at=_ABSENT):
    return TestClient(app).post(
        "/webhooks/meta/deauthorize",
        data={"signed_request": signed_request(secret, issued_at)},
    )


class TestTheAppIsTheSettingThatVerified:
    def test_the_instagram_secret_names_the_configured_app(
        self, monkeypatch, app, engine, revocations
    ):
        arm(monkeypatch, instagram="ig-secret", facebook="fb-secret", app_id="4242")
        r = post(app, "ig-secret", issued_at=ISSUED)
        assert (r.status_code, r.json()) == (200, {"status": "ok"})
        assert revocations == [
            {
                "engine": engine,
                "app_identity": "instagram:4242",
                "subject": SUBJECT,
                "issued_at": ISSUED,
            }
        ]

    def test_a_rotated_instagram_secret_still_names_the_same_app(
        self, monkeypatch, app, revocations
    ):
        arm(monkeypatch, instagram="ig-secret-rotated", app_id="4242")
        assert post(app, "ig-secret-rotated", issued_at=ISSUED).status_code == 200
        assert [c["app_identity"] for c in revocations] == ["instagram:4242"]

    def test_the_legacy_secret_is_the_legacy_app_whatever_the_id(
        self, monkeypatch, app, revocations
    ):
        """Facebook and Instagram never alias: a subject the legacy app signed
        is never looked up as the Instagram app's."""
        arm(monkeypatch, instagram="ig-secret", facebook="fb-secret", app_id="4242")
        assert post(app, "fb-secret", issued_at=ISSUED).status_code == 200
        assert [c["app_identity"] for c in revocations] == ["facebook:legacy"]

    def test_a_secret_both_settings_hold_is_never_the_instagram_app(
        self, monkeypatch, app, revocations
    ):
        """The signature cannot say which app signed, so a request the legacy
        Facebook app may have signed is not looked up as Instagram's."""
        arm(monkeypatch, instagram="shared", facebook="shared", app_id="4242")
        assert post(app, "shared", issued_at=ISSUED).status_code == 200
        assert [c["app_identity"] for c in revocations] == ["facebook:legacy"]

    @pytest.mark.parametrize("app_id", [None, "", "  ", "42a", "1" * 33])
    def test_an_unset_or_malformed_app_id_is_unconfigured(
        self, monkeypatch, app, revocations, app_id
    ):
        arm(monkeypatch, instagram="ig-secret", app_id=app_id)
        assert post(app, "ig-secret", issued_at=ISSUED).status_code == 200
        assert [c["app_identity"] for c in revocations] == ["instagram:unconfigured"]

    def test_a_padded_app_id_is_the_same_app(self, monkeypatch, app, revocations):
        arm(monkeypatch, instagram="ig-secret", app_id=" 4242 ")
        assert post(app, "ig-secret", issued_at=ISSUED).status_code == 200
        assert [c["app_identity"] for c in revocations] == ["instagram:4242"]


class TestTheOrderEvidenceRidesThroughUnjudged:
    """The route passes the verified payload's `issued_at` as it came; the
    revocation decides what counts (an integer timestamp, judged by the
    database's clock)."""

    @pytest.mark.parametrize("value", [ISSUED, "1760000000", True, 1.5, None])
    def test_the_value_crosses_as_sent(self, monkeypatch, app, revocations, value):
        arm(monkeypatch, instagram="ig-secret", app_id="4242")
        assert post(app, "ig-secret", issued_at=value).status_code == 200
        assert revocations[0]["issued_at"] == value
        assert type(revocations[0]["issued_at"]) is type(value)

    def test_an_absent_value_is_none(self, monkeypatch, app, revocations):
        arm(monkeypatch, instagram="ig-secret", app_id="4242")
        assert post(app, "ig-secret").status_code == 200
        assert revocations[0]["issued_at"] is None


class TestNothingUnverifiedReachesTheRevocation:
    def test_a_wrong_secret_is_the_one_400_and_revokes_nothing(
        self, monkeypatch, app, revocations
    ):
        arm(monkeypatch, instagram="ig-secret", app_id="4242")
        r = post(app, "another-secret", issued_at=ISSUED)
        assert (r.status_code, r.json()) == (400, {"detail": "invalid signed_request"})
        assert revocations == []

    def test_control_the_right_secret_does_reach_it(
        self, monkeypatch, app, revocations
    ):
        arm(monkeypatch, instagram="ig-secret", app_id="4242")
        assert post(app, "ig-secret", issued_at=ISSUED).status_code == 200
        assert len(revocations) == 1


@pytest.fixture
def deauthorize_lines():
    """The app logger does not propagate (`src/utils/logger.py`); a handler on
    it records the route's own line."""
    from src.utils.logger import logger as app_logger

    records: list[str] = []

    class _Grab(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Grab(level=logging.INFO)
    previous = app_logger.level
    if previous > logging.INFO:
        app_logger.setLevel(logging.INFO)
    app_logger.addHandler(handler)
    try:
        yield lambda: [m for m in records if m.startswith("meta deauthorize:")]
    finally:
        app_logger.removeHandler(handler)
        app_logger.setLevel(previous)


def test_the_line_reports_each_count_and_no_identifier(
    monkeypatch, app, revocations, deauthorize_lines
):
    arm(monkeypatch, instagram="ig-secret", app_id="4242")
    assert post(app, "ig-secret", issued_at=ISSUED).status_code == 200
    mapped_line, legacy_line = deauthorize_lines()
    assert mapped_line == (
        "meta deauthorize: 2 workspace(s) mapped, 1 authorization(s) revoked,"
        " 1 left as ambiguous, 3 newer left alone"
    )
    assert legacy_line.startswith(
        "meta deauthorize: reconciliation required, 1 unmapped reference match(es)"
    )
    assert all(SUBJECT not in line for line in (mapped_line, legacy_line))


@pytest.fixture
def unmapped(monkeypatch):
    """The past-posts-aware revocation, asked and finding no mapping for the
    subject, as it does for every request while the past-posts source is not live."""
    seen = []

    async def revoke(engine, *, app_identity, subject, issued_at=None):
        seen.append((app_identity, subject, issued_at))
        return past_posts_lifecycle.SubjectRevocation(
            workspaces=0, revoked=0, held=0, excluded=0
        )

    monkeypatch.setattr(past_posts_lifecycle, "revoke_subject_authorizations", revoke)
    return seen


@pytest.mark.parametrize("signer", ["ig-secret", "fb-secret"])
def test_unmapped_requests_leave_a_private_reconciliation_reference(
    monkeypatch, app, unmapped, legacy, deauthorize_lines, signer
):
    arm(monkeypatch, instagram="ig-secret", facebook="fb-secret", app_id="4242")
    for _ in range(2):
        response = post(app, signer, issued_at=ISSUED)
        assert (response.status_code, response.json()) == (200, {"status": "ok"})
    first, replay = deauthorize_lines()
    assert first == replay
    assert "reconciliation required, 1 unmapped reference match(es)" in first
    assert SUBJECT not in first and signer not in first
    assert len(first.rsplit(" ", 1)[1]) == 32


def test_a_request_with_no_matching_account_still_records_the_unresolved_request(
    monkeypatch, app, unmapped, legacy, deauthorize_lines
):
    arm(monkeypatch, instagram="ig-secret", app_id="4242")
    legacy["matched"].clear()
    assert post(app, "ig-secret").json() == {"status": "ok"}
    assert (
        "reconciliation required, 0 unmapped reference match(es)"
        in deauthorize_lines()[0]
    )


def test_a_request_no_secret_signed_runs_neither_path(
    monkeypatch, app, unmapped, legacy
):
    arm(monkeypatch, instagram="ig-secret", app_id="4242")
    r = post(app, "another-secret", issued_at=ISSUED)
    assert (r.status_code, r.json()) == (400, {"detail": "invalid signed_request"})
    assert unmapped == [] and legacy["resolved"] == []


class TestAppIdentity:
    """`meta_callbacks.app_identity` directly: the setting decides, the value
    never does."""

    def test_any_setting_but_the_instagram_one_is_the_legacy_app(self, monkeypatch):
        arm(monkeypatch, app_id="4242")
        assert meta_callbacks.app_identity("FACEBOOK_APP_SECRET") == "facebook:legacy"

    def test_the_instagram_setting_is_the_configured_app(self, monkeypatch):
        arm(monkeypatch, app_id="4242")
        assert meta_callbacks.app_identity("INSTAGRAM_APP_SECRET") == "instagram:4242"

    def test_the_skew_is_five_minutes(self):
        assert meta_callbacks.ORDERING_SKEW_SECONDS == 300

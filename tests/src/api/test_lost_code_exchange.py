"""A Google code exchange whose answer is lost lands the person on the same
"try again" page as one Google refused, on both callbacks."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from src.api.routes import auth
from src.services.target import egress
from tests.src.api.conftest import FRONT

WS = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    "path, row, page",
    [
        ("/auth/google/callback", {}, "reason=exchange_failed"),
        (
            "/auth/google-drive/callback",
            {"workspace_id": WS, "reconnect_target": WS},
            "reason=exchange_failed&flow=drive",
        ),
    ],
    ids=["sign-in", "drive"],
)
def test_a_lost_answer_lands_on_the_try_again_page(
    client, google_configured, monkeypatch, path, row, page
):
    lost = AsyncMock(side_effect=egress.EgressAnswerLost("no answer"))
    monkeypatch.setattr(egress, "request", lost)
    # The consumed state row, as the preamble both callbacks share returns it.
    monkeypatch.setattr(auth, "_consume_callback", AsyncMock(return_value=row))
    monkeypatch.setattr(auth, "code_verifier_of", lambda row: "verifier")
    resp = client.get(f"{path}?state=st&code=c0de", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{FRONT}/auth/error?{page}"

"""Fictional receipts, grants and provider turns. No external I/O."""

from contextlib import asynccontextmanager, nullcontext
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from src.services.target import owner_media as media
from src.services.target.instagram_catalog import TombstoneKeys
from src.services.target.media_adapters import MediaTerminalError

GRANT = media.connections.Selection(
    "connection",
    1,
    "member",
    "workspace",
    "ws_demo",
    frozenset({"stories:history", "stories:media"}),
    media.connections.Client("client", "mcp", "resource"),
    "session",
    3,
    "sd5",
)
URL = media.history.review_link(GRANT.workspace_ref, "story")
CAPTURE = media.admission.SourceReadCapture(
    "workspace", "source", media.PROVIDER, 2, "generation", "credential", "345"
)
STORY = dict(
    id="story",
    state="posted",
    published_via="api",
    publish_step="effect_confirmed",
    from_state="publishing",
    actor_kind="system",
)


@pytest.fixture
def access(monkeypatch):
    image = BytesIO()
    Image.new("RGB", (8, 8)).save(image, format="JPEG")
    keys = TombstoneKeys(2, {1: b"x" * 32, 2: b"y" * 32})
    fake = SimpleNamespace(
        engine=object(),
        active=False,
        calls=[],
        data=image.getvalue(),
        scalar=AsyncMock(return_value=True),
        _unexpired=AsyncMock(return_value=True),
        _locked=AsyncMock(
            return_value=dict(
                id="connection",
                generation=1,
                user_id="member",
                workspace_id="workspace",
                workspace_ref="ws_demo",
                scopes=GRANT.scopes,
                session_id="session",
                epoch=3,
                client_id="client",
                audience="mcp",
                resource="resource",
                contract="sd5",
                approved_at=1,
                access_until=5,
                expires_at=6,
            )
        ),
        check_window=AsyncMock(return_value=None),
        receipt=dict(
            ig_media_id="123",
            provider_account_ref="345",
            media_item_id="item",
            source_id="source",
        ),
        tombstone=None,
        after_graph=lambda: None,
        after_download=lambda: None,
    )

    @asynccontextmanager
    async def transaction():
        assert not fake.active
        fake.active = True
        try:
            yield fake
        finally:
            fake.active = False

    def tenant(actor, ws):
        assert actor == media.sessions.Session("session", "member")
        assert ws == GRANT.workspace_id
        return transaction()

    async def row(tx, query, **args):
        assert tx.active and args["ws"] == GRANT.workspace_id
        if query == media._RECEIPT:
            assert args["id"] == "story"
            return fake.receipt
        assert "instagram_item_tombstones" in query and args["item"] == "item"
        assert args["versions"] == [1, 2]
        assert args["digests"] == [
            keys.digest(v, fake.receipt["ig_media_id"]) for v in (1, 2)
        ]
        return fake.tombstone

    async def prepare(capture, provide):
        assert not fake.active and capture == CAPTURE
        guard = await provide(
            "source",
            workspace_id="workspace",
            access=SimpleNamespace(captured_authorization=capture, account_ref="345"),
        )

        async def fetch(mid, **kwargs):
            assert not fake.active and mid == "123"
            assert kwargs == dict(
                source_id="source", workspace_id="workspace", selected_asset_id=mid
            )
            for step in ("graph", "download"):
                ticket = await guard.before_dispatch()
                assert not fake.active
                fake.calls.append(step)
                await guard.after_return(ticket)
                getattr(fake, f"after_{step}")()
            return fake.data

        return SimpleNamespace(fetch_preview=fetch)

    fake._tenant = tenant
    fake.ports = SimpleNamespace(
        prepare_adapter=AsyncMock(side_effect=prepare),
        capability=object(),
        tombstone_keys=keys,
    )
    fake.past_posts_preview = SimpleNamespace(
        ports=fake.ports, slot=lambda ws: nullcontext(True)
    )
    fake.stories = AsyncMock(return_value=[STORY])
    fake.capture = AsyncMock(return_value=CAPTURE)
    monkeypatch.setattr(media.history, "recent_rows", fake.stories)
    monkeypatch.setattr(media.readers, "row", row)
    monkeypatch.setattr(media.connections, "_lock_person", AsyncMock(return_value=3))
    monkeypatch.setattr(media.connections, "_check_time", AsyncMock(return_value=7))
    monkeypatch.setattr(media.source_state, "lock_workspace_sources", AsyncMock())
    monkeypatch.setattr(media.admission, "capture_source_read", fake.capture)
    monkeypatch.setattr(
        media.admission,
        "unit_of_work",
        lambda *a, **kw: SimpleNamespace(begin=transaction),
    )
    return fake


@pytest.mark.parametrize("contract", ["sd5", "sd6"])
async def test_only_published_id_under_current_authority(access, contract):
    access._locked.return_value["contract"] = contract
    grant = replace(GRANT, contract=contract)
    comment = b"private description"
    access.data = (
        access.data[:2]
        + b"\xff\xfe"
        + (len(comment) + 2).to_bytes(2, "big")
        + comment
        + access.data[2:]
    )
    result = await media.preview(access, grant, URL)
    assert comment not in result.data and media.pictures.preview_jpeg(result.data)
    async with access._tenant(
        media.sessions.Session("session", "member"), "workspace"
    ) as tx:
        assert await result.current(tx, grant, access.past_posts_preview)
    assert access.calls == ["graph", "download"]
    assert all(
        call.kwargs["floor"] == "owner" for call in access._locked.await_args_list
    )
    assert access.stories.await_count == 2
    access.stories.assert_awaited_with(access, "workspace", offset=0, limit=199)
    # Admission and final check, plus both sides of each remote call.
    assert access.capture.await_count == 6
    assert all(
        call.kwargs["capability"] is access.ports.capability
        for call in access.capture.await_args_list
    )


@pytest.mark.parametrize(
    "grant",
    [
        replace(GRANT, scopes=frozenset({"stories:history"})),
        replace(GRANT, scopes=frozenset({"stories:media"})),
        replace(GRANT, contract="sd4"),
    ],
)
async def test_both_explicit_scopes_required(access, grant):
    with pytest.raises(PermissionError):
        await media.preview(access, grant, URL)
    access._locked.assert_not_awaited()
    access.ports.prepare_adapter.assert_not_awaited()


@pytest.mark.parametrize(
    "url",
    [
        media.history.review_link("ws_other", "story"),
        media.history.review_link("ws_demo", "other"),
        URL + "?extra",
        "https://example.invalid/123",
        "123",
    ],
)
async def test_no_foreign_or_user_supplied_locator(access, url):
    with pytest.raises(LookupError):
        await media.preview(access, GRANT, url)
    access.ports.prepare_adapter.assert_not_awaited()


async def test_lookahead_row_cannot_supply_a_preview(access):
    access.stories.return_value = [dict(id="other")] * 199 + [STORY]
    with pytest.raises(LookupError):
        await media.preview(access, GRANT, URL)
    access.ports.prepare_adapter.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        dict(published_via="manual"),
        dict(published_via="dry_run"),
        dict(actor_kind="user", from_state="review_required"),
        dict(actor_kind=None),
        dict(state="publishing_ambiguous"),
        dict(publish_step="publish_called"),
    ],
)
async def test_history_evidence_must_be_instagram_confirmation(access, change):
    access.stories.return_value = [STORY | change]
    assert await media.preview(access, GRANT, URL) is None
    access.ports.prepare_adapter.assert_not_awaited()


@pytest.mark.parametrize(
    "mid", [None, "", "123\n", "１２３", "https://example.invalid/123", "8" * 65]
)
async def test_invalid_provider_id_never_leaves_the_service(access, mid):
    access.receipt["ig_media_id"] = mid
    assert await media.preview(access, GRANT, URL) is None
    access.ports.prepare_adapter.assert_not_awaited()


@pytest.mark.parametrize(
    "reason",
    [
        "missing",
        "redacted",
        "wrong_account",
        "wrong_provider",
        "off",
        "no_keys",
        "disabled",
        "busy",
    ],
)
async def test_ineligible_or_unavailable_never_fetches(access, reason):
    if reason == "missing":
        access.receipt = None
    elif reason == "redacted":
        access.tombstone = {"found": 1}
    elif reason == "wrong_account":
        access.receipt["provider_account_ref"] = "456"
    elif reason == "wrong_provider":
        access.capture.return_value = replace(CAPTURE, provider="gdrive")
    elif reason == "off":
        access.capture.side_effect = media.admission.SourceReadRefused(
            "source_off", "source"
        )
    elif reason == "no_keys":
        access.ports.tombstone_keys = None
    elif reason == "disabled":
        access.past_posts_preview = None
    else:
        access.past_posts_preview.slot = lambda ws: nullcontext(False)
    assert await media.preview(access, GRANT, URL) is None
    access.ports.prepare_adapter.assert_not_awaited()


async def test_consent_withdrawal_stops_next_request(access):
    # Withdrawal after the download is covered at HTTP handoff with PostgreSQL.
    access.after_graph = lambda: setattr(access._locked, "return_value", None)
    with pytest.raises(PermissionError):
        await media.preview(access, GRANT, URL)
    assert access.calls == ["graph"]


@pytest.mark.parametrize("change", ["rotation", "expired", "role", "rls", "handoff"])
async def test_expired_or_different_authority_is_refused(access, change):
    if change == "rotation":
        access._locked.return_value["generation"] += 1
    elif change == "expired":
        access._unexpired.return_value = False
    elif change == "role":
        access._locked.side_effect = media.TenantResolutionError("insufficient_role")
    elif change == "rls":
        access.scalar.return_value = False
    else:
        access.check_window.return_value = 0
    with pytest.raises(PermissionError):
        await media.preview(access, GRANT, URL)
    access.ports.prepare_adapter.assert_not_awaited()


async def test_source_generation_change_between_requests_stops_download(access):
    access.after_graph = lambda: setattr(
        access.capture, "return_value", replace(CAPTURE, generation_id="new")
    )
    assert await media.preview(access, GRANT, URL) is None
    assert access.calls == ["graph"]


@pytest.mark.parametrize("change", ["epoch", "tombstone", "receipt"])
async def test_fence_discards_decoded_picture(access, change):
    def revoke():
        if change == "epoch":
            access.capture.return_value = replace(CAPTURE, source_use_epoch=3)
        elif change == "tombstone":
            access.tombstone = {"found": 1}
        else:
            access.receipt["ig_media_id"] = "789"

    access.after_download = revoke
    result = await media.preview(access, GRANT, URL)
    async with access._tenant(
        media.sessions.Session("session", "member"), "workspace"
    ) as tx:
        assert not await result.current(tx, GRANT, access.past_posts_preview)
    assert access.calls == ["graph", "download"]


@pytest.mark.parametrize("failure", [TimeoutError(), MediaTerminalError("unavailable")])
async def test_provider_refusal_or_timeout_returns_no_bytes(access, failure):
    access.ports.prepare_adapter.side_effect = failure
    assert await media.preview(access, GRANT, URL) is None


@pytest.mark.parametrize("invalid", ["oversize", "truncated", "trailing"])
async def test_invalid_preview_is_withheld(access, invalid):
    if invalid == "oversize":
        access.data += bytes(media.PREVIEW_MAX_BYTES) + b"\xff\xd9"
    elif invalid == "trailing":
        access.data += b"trailing data"
    else:
        access.data = access.data[:20] + b"\xff\xd9"
    assert await media.preview(access, GRANT, URL) is None

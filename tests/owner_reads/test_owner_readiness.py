"""Synthetic setup facts through the same planner and readiness table as the mix."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from src.services.target import owner_readiness as setup
from src.services.target.instagram_sources import PastPostsCapability


NOW = datetime(2026, 12, 30, tzinfo=UTC)
WS = {"id": "private-workspace"}
DRIVE = dict(
    provider="gdrive",
    source_id="private-source",
    origin_account_id=None,
    ratio=1,
    state="active",
    last_sync_success_at=NOW,
    next_sync_at=None,
    sync_checkpoint={"whole": True},
)
ACCOUNT = dict(
    account_id="private-account",
    credential_status="active",
    state="active",
    handle_only=False,
    assignable=["private-source"],
)


@pytest.fixture
def snapshot(monkeypatch):
    tx = SimpleNamespace(is_active=True)
    session = SimpleNamespace(
        sync_session=SimpleNamespace(
            get_transaction=lambda: tx, get_nested_transaction=lambda: None
        ),
        info={"past_posts_capability": PastPostsCapability(True)},
        accounts=[ACCOUNT.copy()],
        sources=[DRIVE.copy()],
        progress=AsyncMock(
            return_value=dict(connected=True, observed=7, partial=False)
        ),
        legacy=False,
        drive="active",
        candidates=0,
        exclusions={},
    )
    monkeypatch.setattr(setup.instagram_sync, "status", session.progress)

    async def row(executor, sql, **params):
        if "FROM oauth_credentials" in sql:
            assert params == {"ws": WS["id"], "provider": "gdrive"}
            return {"status": executor.drive, "connected_at": None}
        assert params == {"ws": WS["id"]} and "FROM workspaces" in sql
        if executor.legacy:
            return dict.fromkeys(setup.versioned_mix.MARKER.split(",")) | dict(
                evaluated_at=NOW, repost_ttl_days=None, converted=False
            )
        return dict(
            evaluated_at=NOW,
            repost_ttl_days=None,
            source_mix_policy_version=1,
            source_mix_conversion_version=1,
            converted=True,
        )

    async def rows(executor, sql, **params):
        assert params["ws"] == WS["id"]
        assert "FOR UPDATE" not in sql and "FOR SHARE" not in sql
        if sql == setup._SOURCES:
            return [r.copy() for r in executor.sources]
        if "AS assignable" in sql:
            assert "a.handle" not in sql and "a.display_name" not in sql
            return executor.accounts
        if "m.source_id = ANY" in sql:
            return [
                dict(source_id=sid, n=executor.candidates) for sid in params["sources"]
            ]
        if "WITH candidates AS" in sql:
            assert "max(media_item_id" not in sql and "UNION ALL" not in sql
            assert "c.source_id = ANY(CAST(:folders AS uuid[]))" in sql
            assert params["folders"] == [DRIVE["source_id"]]
            return [
                dict(
                    source_id=DRIVE["source_id"],
                    n=executor.candidates,
                    verified=0,
                    exclusions=executor.exclusions,
                    example=None,
                )
            ]
        assert "s.state = 'active'" in sql
        return [r for r in executor.sources if r["state"] == "active"]

    monkeypatch.setattr(setup.readers, "row", row)
    monkeypatch.setattr(setup.readers, "rows", rows)
    return session


@pytest.mark.parametrize(
    "accounts, sources, state, remedy",
    [
        ([], [], "empty", setup.Remedy.CONNECT),
        ([ACCOUNT], [], "blocked", setup.Remedy.ADD_SOURCE),
        ([ACCOUNT | dict(state="moved")], [], "inactive", None),
        ([ACCOUNT], [DRIVE | dict(ratio=0)], "off", None),
        (
            [ACCOUNT],
            [DRIVE | dict(state="paused")],
            "blocked",
            setup.Remedy.CHECK_DRIVE,
        ),
        ([ACCOUNT], [DRIVE | dict(state="error")], "blocked", setup.Remedy.RETRY),
        (
            [ACCOUNT],
            [DRIVE | dict(last_sync_success_at=None)],
            "unknown",
            setup.Remedy.COVERAGE,
        ),
    ],
)
async def test_setup_states(snapshot, accounts, sources, state, remedy):
    snapshot.accounts, snapshot.sources = accounts, sources
    result = await setup.workspace_readiness(snapshot, WS, None)
    assert result.state == state
    assert result.remedies == ([remedy] if remedy else [])


async def test_connectivity_and_supply_are_different_counts(snapshot):
    snapshot.candidates = 1
    snapshot.accounts.extend(
        [
            ACCOUNT | dict(account_id="other", credential_status="expired"),
            ACCOUNT | dict(account_id="third", handle_only=True),
            ACCOUNT | dict(account_id="fourth", state="moved"),
        ]
    )
    accounts = await setup.account_summary(snapshot, WS, None)
    assert (
        accounts.connected,
        accounts.needs_connection,
        accounts.needs_reconnect,
        accounts.inactive,
    ) == (1, 1, 1, 1)
    assert accounts.total == 4 and accounts.ready == 1 and accounts.incomplete == 2
    result = await setup.workspace_readiness(snapshot, WS, None)
    assert (result.state, result.active, result.ready, result.incomplete) == (
        "partial",
        3,
        1,
        2,
    )
    assert result.remedies == [setup.Remedy.CONNECT, setup.Remedy.RECONNECT]
    for summary in (accounts, result, await setup.source_summary(snapshot, WS, None)):
        assert "private-" not in summary.model_dump_json()
        with pytest.raises(ValidationError):
            type(summary).model_validate(
                summary.model_dump() | {"name": "private-name"}
            )
        with pytest.raises(ValidationError):
            type(summary).model_validate(
                summary.model_dump() | {"remedies": ["raw error"]}
            )


@pytest.mark.parametrize("state", ["expired", "revoked", "none"])
async def test_cached_items_do_not_prove_drive_access(snapshot, state):
    snapshot.drive = state
    snapshot.candidates = 1
    result = await setup.source_summary(snapshot, WS, None)
    assert result.unavailable == 1 and result.remedies == [setup.Remedy.CHECK_DRIVE]
    setup_state = await setup.workspace_readiness(snapshot, WS, None)
    assert setup_state.ready == 0 and setup_state.state == "blocked"
    assert setup_state.remedies == [setup.Remedy.CHECK_DRIVE]


async def test_stale_drive_and_partial_walk_do_not_prove_zero(snapshot):
    source = snapshot.sources[0]
    source.update(
        last_sync_success_at=NOW - timedelta(days=2),
        next_sync_at=NOW + timedelta(hours=1),
    )
    result = await setup.source_summary(snapshot, WS, None)
    assert result.stale == 1 and result.unobserved == 0
    assert (await setup.workspace_readiness(snapshot, WS, None)).state == "unknown"
    source.update(next_sync_at=NOW, sync_checkpoint={"partial": True})
    result = await setup.source_summary(snapshot, WS, None)
    assert result.stale == 0 and result.partial_coverage == 1
    snapshot.candidates = 1
    result = await setup.workspace_readiness(snapshot, WS, None)
    assert (
        result.ready == 1 and result.partial_coverage == 1 and result.state == "partial"
    )


async def test_past_posts_use_only_current_observations_and_trusted_activation(
    snapshot,
):
    snapshot.sources[0].update(
        provider="instagram_past_posts", origin_account_id=ACCOUNT["account_id"]
    )
    progress = snapshot.progress.return_value
    progress.update(awaiting_reobservation=3, observed=0, indexing=True, partial=True)
    result = await setup.source_summary(snapshot, WS, None)
    assert (
        result.stale == 1 and result.unobserved == 1 and result.observed_posts is None
    )
    assert result.remedies == [setup.Remedy.WAIT]
    assert (await setup.workspace_readiness(snapshot, WS, None)).unknown == 1
    progress.update(observed=4, indexing=False, partial=False)
    result = await setup.source_summary(snapshot, WS, None)
    assert result.observed_posts == 4 and result.stale == 1
    progress.update(awaiting_reobservation=0)
    snapshot.exclusions = {"too_recent": 4}
    assert (await setup.workspace_readiness(snapshot, WS, None)).remedies == [
        setup.Remedy.REVIEW_POLICY
    ]
    snapshot.candidates = 1
    assert (await setup.workspace_readiness(snapshot, WS, None)).state == "ready"
    snapshot.info.clear()
    result = await setup.source_summary(snapshot, WS, None)
    assert result.observed_posts is None and result.unavailable == 1
    result = await setup.workspace_readiness(
        snapshot, WS, {"past_posts_capability": True}
    )
    assert result.ready == 0 and result.remedies == [setup.Remedy.UNAVAILABLE]
    assert snapshot.progress.await_args.kwargs["capability"] is None


async def test_unreadable_checkpoint_never_discloses_progress(snapshot):
    snapshot.sources[0].update(
        provider="instagram_past_posts", origin_account_id=ACCOUNT["account_id"]
    )
    snapshot.progress.side_effect = setup.instagram_sync.PastPostsCheckpointRefused()
    result = await setup.source_summary(snapshot, WS, None)
    assert result.observed_posts is None and result.partial_coverage == 1
    assert result.remedies == [setup.Remedy.RETRY]


async def test_refuse_incomplete_or_oversized_inputs(snapshot):
    snapshot.sources[0]["ratio"] = None
    with pytest.raises(ValueError):
        await setup.workspace_readiness(snapshot, WS, None)
    snapshot.sources = [DRIVE] * (setup.category_mix.MAX_SOURCES + 1)
    with pytest.raises(ValueError):
        await setup.source_summary(snapshot, WS, None)
    snapshot.sources = []
    snapshot.accounts = [ACCOUNT] * (setup.vocabulary.LIST_LIMIT_MAX + 1)
    with pytest.raises(ValueError):
        await setup.account_summary(snapshot, WS, None)


async def test_unknown_observations_are_not_a_zero_in_a_total(snapshot):
    history = DRIVE | dict(
        provider="instagram_past_posts", origin_account_id=ACCOUNT["account_id"]
    )
    snapshot.sources = [
        history,
        history | dict(source_id="another", origin_account_id="other"),
    ]
    snapshot.progress.side_effect = [
        dict(connected=True, observed=4, partial=False),
        dict(connected=True, observed=0, partial=True),
    ]
    result = await setup.source_summary(snapshot, WS, None)
    assert result.total == 2 and result.unobserved == 1
    assert result.observed_posts is None


async def test_legacy_automatic_drive_and_explicit_off(snapshot):
    snapshot.legacy = True
    snapshot.candidates = 1
    snapshot.sources[0]["ratio"] = None
    assert (await setup.workspace_readiness(snapshot, WS, None)).state == "ready"
    snapshot.sources[0]["ratio"] = 0
    assert (await setup.workspace_readiness(snapshot, WS, None)).state == "off"

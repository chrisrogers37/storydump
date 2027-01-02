"""One explicitly requested, uncached preview of a confirmed Instagram Story.

The review link selects a recent intent. Only the publish receipt can supply a
provider ID. The original library item can veto a read after deletion but can
never supply the picture, an ID to fetch or a fallback URL.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    egress,
    owner_connections as connections,
    owner_inspection as history,
    owner_reads as reads,
    past_posts_preview as pictures,
    readers,
    sessions,
    source_read_admission as admission,
    source_state,
)
from src.services.target.instagram_past_posts_adapter import PREVIEW_MAX_BYTES, PROVIDER
from src.services.target.instagram_sources import PastPostsRefused
from src.services.target.media_adapters import MEDIA_FAILURES

_RLS = text(
    "SELECT row_security_active('public.audit_events')"
    " AND row_security_active('public.ig_accounts')"
    " AND row_security_active('public.media_items')"
    " AND row_security_active('public.media_sources')"
    " AND row_security_active('public.media_source_destinations')"
    " AND row_security_active('public.category_post_case_mix')"
    " AND row_security_active('public.oauth_credentials')"
    " AND row_security_active('public.instagram_past_posts_generations')"
    " AND row_security_active('public.instagram_intent_provenance')"
    " AND row_security_active('public.instagram_item_tombstones')"
)


@asynccontextmanager
async def _owner(
    access, grant, *, lock_sources=False, browser=None, review_expires=None
):
    actor = sessions.Session(grant.session_id, grant.user_id)
    ws = grant.workspace_id
    async with access._tenant(actor, ws) as tx:
        if not await tx.scalar(_RLS):
            raise PermissionError
        if browser is not None:
            if browser.user_id != grant.user_id:
                raise PermissionError
            for principal in sorted({actor, browser}, key=lambda s: s.id):
                await connections._lock_session(tx, principal)
            await connections._check_time(tx, browser)
        if lock_sources:
            # As for owner_actions, take the source prefix before membership's
            # workspace SHARE. Two readers must never both need to upgrade.
            if await connections._lock_person(tx, actor) != grant.epoch:
                raise PermissionError
            await source_state.lock_workspace_sources(tx, workspace_id=ws)
        row = await access._locked(tx, actor, ws, grant.ref, floor="owner")
        if (
            not row
            or row["approved_at"] is None
            or connections._selection(row) != grant
            or not await access._unexpired(tx, grant.ref)
        ):
            raise PermissionError
        yield tx
        end = await connections._check_time(tx, actor)
        if browser is not None:
            end = min(end, await connections._check_time(tx, browser))
        if review_expires is not None:
            end = min(end, review_expires)
        deadline = await access.check_window(
            tx,
            row,
            issuing=False,
            expires=min(
                row["access_until"],
                row["expires_at"],
                end,
            ),
        )
    connections.require_handoff(deadline)


# An erased destination loses its provider reference and receipt. A Story
# sourced from Instagram also needs its original, unredacted capture.
_RECEIPT = """
    SELECT i.ig_media_id, i.provider_account_ref, i.media_item_id, s.id AS source_id
      FROM post_intents i
      JOIN ig_accounts a ON a.workspace_id=i.workspace_id AND a.id=i.ig_account_id
           AND a.provider_account_ref=i.provider_account_ref AND a.state='active'
      JOIN media_sources s ON s.workspace_id=a.workspace_id AND s.origin_ig_account_id=a.id
           AND s.provider='instagram_past_posts'
      JOIN media_items m ON m.workspace_id=i.workspace_id AND m.id=i.media_item_id
     WHERE i.workspace_id=:ws AND i.id=:id AND i.state='posted'
       AND NOT m.source_projection_redacted AND m.state <> 'removed'
       AND (m.source_data_generation_id IS NULL OR EXISTS (
           SELECT 1 FROM instagram_intent_provenance p
           JOIN instagram_past_posts_generations g
             ON g.workspace_id=p.workspace_id AND g.source_id=p.source_id
            AND g.id=p.capture_generation_id
           WHERE p.workspace_id=i.workspace_id AND p.intent_id=i.id
             AND p.source_id=s.id AND g.lifecycle IN ('active','superseded')
       ))
"""


async def _subject(access, grant, url, ports):
    async with _owner(access, grant, lock_sources=ports is not None) as tx:
        return await _subject_in(tx, grant, url, ports)


async def _subject_in(tx, grant, url, ports):
    ws = grant.workspace_id
    rows = await history.recent_rows(tx, ws, offset=0, limit=reads.HORIZON)
    story = next(
        (
            row
            for row in rows[: reads.HORIZON]
            if history.review_link(grant.workspace_ref, row["id"]) == url
        ),
        None,
    )
    if story is None:
        raise LookupError
    if (
        history._evidence(story) != history.Evidence.PROVIDER
        or ports is None
        or ports.tombstone_keys is None
    ):
        return None
    row = await readers.row(tx, _RECEIPT, ws=ws, id=story["id"])
    if not row:
        return None
    mid = row["ig_media_id"]
    if not isinstance(mid, str) or not re.fullmatch("[0-9]{1,64}", mid):
        return None
    capture = await admission.capture_source_read(
        tx,
        workspace_id=ws,
        source_id=str(row["source_id"]),
        capability=ports.capability,
    )
    if (
        capture.provider != PROVIDER
        or capture.account_ref != row["provider_account_ref"]
    ):
        return None
    # Unknown retained versions cannot prove absence. Check both the
    # original item and the published media ID under every retained key.
    keys = ports.tombstone_keys
    if await readers.row(
        tx,
        """SELECT 1 FROM instagram_item_tombstones
            WHERE workspace_id=:ws AND (media_item_id=:item
               OR key_version <> ALL(CAST(:versions AS integer[]))
               OR parent_hmac = ANY(CAST(:digests AS text[]))) LIMIT 1""",
        ws=ws,
        item=row["media_item_id"],
        versions=list(keys.keys),
        digests=[keys.digest(version, mid) for version in keys.keys],
    ):
        return None
    return capture, mid


@dataclass(frozen=True, repr=False)
class PostedPreview:
    data: bytes
    review_url: str
    subject: tuple[admission.SourceReadCapture, str]

    async def current(self, tx, grant, service):
        # Called under the final delivery locks. Never fetch here.
        if not service or not await tx.scalar(_RLS):
            return False
        try:
            return (
                await _subject_in(tx, grant, self.review_url, service.ports)
                == self.subject
            )
        except (LookupError, admission.SourceReadRefused):
            return False


def _requests(access, grant, ports):
    source = admission.admission_provider(
        access.engine,
        capability=ports.capability,
        lock_timeout=pictures.PREVIEW_LOCK_TIMEOUT,
    )

    async def provide(*args, **kwargs):
        guard = await source(*args, **kwargs)

        class Request:
            async def before_dispatch(self):
                # A separate Graph lookup or download needs fresh consent too.
                async with _owner(access, grant):
                    pass
                return await guard.before_dispatch()

            async def after_return(self, ticket):
                await guard.after_return(ticket)

        return Request()

    return provide


async def preview(access, grant, review_url: str) -> PostedPreview | None:
    """Refuse authority or link errors explicitly. Unavailable pictures stay absent."""
    if grant.contract not in ("sd5", "sd6") or not grant.scopes.issuperset(
        {reads.HISTORY_SCOPE, "stories:media"}
    ):
        raise PermissionError
    service = access.past_posts_preview
    ports = service.ports if service else None
    try:
        with service.slot(grant.workspace_id) if service else nullcontext(True) as held:
            if not held:
                return None
            subject = await _subject(access, grant, review_url, ports)
            if subject is None:
                return None
            capture, mid = subject
            adapter = await ports.prepare_adapter(
                capture, _requests(access, grant, ports)
            )
            data = await adapter.fetch_preview(
                mid,
                selected_asset_id=mid,
                source_id=capture.source_id,
                workspace_id=capture.workspace_id,
            )
            if (
                not isinstance(data, bytes)
                or len(data) > PREVIEW_MAX_BYTES
                or not data.endswith(b"\xff\xd9")
            ):
                return None
            async with asyncio.timeout(pictures.PREVIEW_DECODE_SECONDS):
                clean = await asyncio.to_thread(pictures.pixels_only_jpeg, data)
            if clean:
                return PostedPreview(clean, review_url, subject)
    except TenantResolutionError:
        raise PermissionError from None
    except (
        admission.SourceReadRefused,
        PastPostsRefused,
        egress.EgressRefused,
        egress.EgressBudgetExhausted,
        egress.ResponseTooLarge,
        DBAPIError,
        TimeoutError,
        *MEDIA_FAILURES,
    ):
        return None
    return None

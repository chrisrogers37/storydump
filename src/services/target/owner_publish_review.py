"""One reviewed photo. Provider calls never occur inside a tenant transaction."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from datetime import datetime
from dataclasses import dataclass

from sqlalchemy import text

from src.services.target import (
    drive_credentials,
    google_drive_adapter,
    owner_connections as connections,
    owner_media,
    owner_targets,
    workspaces,
    past_posts_preview as pictures,
    readers,
    source_state,
)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class Subject:
    workspace_id: str
    item: dict
    destination: dict
    label: str
    revision: str

    def proposal(self, media_hash):
        if not isinstance(media_hash, str) or not re.fullmatch(
            "[a-f0-9]{64}", media_hash
        ):
            raise ValueError
        row = self.item
        who = self.destination
        dry = row["dry_run_mode"]
        args = {
            "account_id": str(who["id"]),
            "item_id": str(row["item_id"]),
            "source_id": str(row["source_id"]),
            "account_hash": digest(who["provider_account_ref"]),
            "file_hash": digest(row["provider_file_ref"]),
            "media_sha256": media_hash,
            "dry_run": dry,
        }
        if "intent_id" in row:
            args["intent_id"] = str(row["intent_id"])
        new = "intent_id" not in row
        return {
            "kind": "publish_now" if new else "approve",
            "args": args,
            "revision": self.revision,
            "publishing": True,
            "target": self.label,
            "before": "New planned Story"
            if new
            else "Awaiting approval since " + row["entered_state_at"].isoformat(),
            "after": "Queue a dry run. Nothing will be posted."
            if dry
            else "Queue this photo for immediate Instagram publication.",
            "effects": (
                "One photo, no caption, link or repeat. "
                + (
                    "This planned Story is outside the daily cadence. "
                    if row.get("origin", "planned") == "planned"
                    else "Cadence limits apply. "
                )
                + "Provider limits and serialization apply. Withdrawal does not cancel admitted work. "
                "Queued means admitted. Check the receipt before any further action."
            ),
        }


async def resolve(tx, grant, params):
    if "stories:publish" not in grant.scopes:
        raise PermissionError
    await source_state.lock_all_workspace_sources(tx, workspace_id=grant.workspace_id)
    await readers.rows(
        tx,
        "SELECT id FROM oauth_credentials WHERE workspace_id=:ws ORDER BY id FOR UPDATE",
        ws=grant.workspace_id,
    )
    if set(params) == {"target"}:
        row = await owner_targets.resolve(tx, grant, "approvals", params["target"])
        account_id = row["account_id"]
    elif set(params) == {"account", "item"}:
        account = await owner_targets.resolve(tx, grant, "accounts", params["account"])
        account_id = account["id"]
        row = await owner_targets.resolve(tx, grant, "items", params["item"])
    else:
        raise ValueError
    who = await readers.row(
        tx,
        """
        SELECT a.id,a.handle,a.provider_account_ref,a.updated_at,ig.id AS login
          FROM ig_accounts a JOIN oauth_credentials ig ON ig.workspace_id=a.workspace_id
           AND ig.ig_account_id=a.id AND ig.provider='ig_login'
         WHERE a.workspace_id=:ws AND a.id=:aid AND a.state='active'
           AND ig.state='active' AND (ig.expires_at IS NULL OR ig.expires_at>clock_timestamp())
         FOR UPDATE OF a,ig
    """,
        ws=grant.workspace_id,
        aid=account_id,
    )
    if (
        not who
        or not who["provider_account_ref"]
        or not row["provider_file_ref"]
        or row["is_paused"]
        or not (row["api_publishing_enabled"] or row["dry_run_mode"])
    ):
        raise ValueError
    # Require a recognizable destination. Never infer it from position.
    handle = who["handle"] or ""
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.]{0,29}", handle):
        raise ValueError
    revision = digest(json.dumps([dict(row), dict(who)], sort_keys=True, default=str))
    return Subject(
        grant.workspace_id,
        dict(row),
        dict(who),
        f"Photo {workspaces.library_code(row['item_id'])} for @{handle}",
        revision,
    )


@dataclass(frozen=True, repr=False)
class _Admission:
    access: object
    grant: connections.Selection
    subject: Subject
    params: dict | None = None
    member_revision: str | None = None
    change_ref: str | None = None
    browser: object | None = None
    expires: datetime | None = None

    async def before_dispatch(self):
        from src.services.target import owner_actions as actions

        async with owner_media._owner(
            self.access,
            self.grant,
            lock_sources=True,
            browser=self.browser,
            review_expires=self.expires,
        ) as tx:
            if self.change_ref:
                current, *_ = await _pending(tx, self.grant, self.change_ref)
            else:
                await actions._bind(tx, self.grant.ref)
                if self.member_revision != await actions._member_revision(
                    tx, actions._origin(self.grant), self.grant.workspace_id
                ):
                    raise PermissionError
                current = await resolve(tx, self.grant, self.params)
            if current.revision != self.subject.revision:
                raise PermissionError
        return self.subject.revision

    async def after_return(self, ticket):
        if ticket != self.subject.revision:
            raise PermissionError
        await self.before_dispatch()


async def _fetch(engine, subject, admission):
    item = subject.item
    source_token = drive_credentials.provider_from_engine(engine)

    async def token(*args, **kwargs):
        await admission.before_dispatch()
        return await source_token(*args, **kwargs)

    adapter = google_drive_adapter.GoogleDriveAdapter(
        token_provider=token, admission=admission
    )
    data, _, mime = await adapter.fetch_bytes(
        item["config"],
        item["provider_file_ref"],
        source_id=str(item["source_id"]),
        workspace_id=subject.workspace_id,
        max_bytes=pictures.PREVIEW_MAX_BYTES,
    )
    if mime != "image/jpeg":
        raise ValueError
    return data


async def _photo(admission):
    data = await _fetch(admission.access.engine, admission.subject, admission)
    if not isinstance(data, bytes) or not data.endswith(b"\xff\xd9"):
        raise ValueError
    async with asyncio.timeout(pictures.PREVIEW_DECODE_SECONDS):
        clean = await asyncio.to_thread(pictures.pixels_only_jpeg, data)
    if not clean:
        raise ValueError
    return hashlib.sha256(data).hexdigest(), clean


async def prepare(access, grant, params):
    """Select with fresh authority, then bind the digest on returning to the writer."""
    from src.services.target import owner_actions as actions

    async with owner_media._owner(access, grant, lock_sources=True) as tx:
        await actions._bind(tx, grant.ref)
        subject = await resolve(tx, grant, params)
        revision = await actions._member_revision(
            tx, actions._origin(grant), grant.workspace_id
        )
    media_hash, _ = await _photo(
        _Admission(access, grant, subject, params=params, member_revision=revision)
    )
    return {
        **params,
        "media_hash": media_hash,
        # One proof per exact pending request. Never expose the file's digest
        # or let an image shown for a different destination authorize this one.
        "proof": secrets.token_hex(32),
        "revision": subject.revision,
        "member_revision": revision,
    }


async def proposal(tx, grant, params):
    from src.services.target import owner_actions as actions

    selectors = {
        k: v
        for k, v in params.items()
        if k not in ("media_hash", "revision", "member_revision", "proof")
    }
    subject = await resolve(tx, grant, selectors)
    if subject.revision != params.get("revision") or params.get(
        "member_revision"
    ) != await actions._member_revision(tx, actions._origin(grant), grant.workspace_id):
        raise ValueError
    return subject.proposal(params.get("media_hash"))


async def _pending(tx, grant, ref):
    from src.services.target import owner_actions as actions

    await actions._bind(tx, grant.ref)
    row = await actions._change(tx, grant, ref, lock=True)
    if (
        row["operation"] != "preview_publish"
        or row["state"] != "pending"
        or row["generation"] != grant.generation
        or row["expires_at"] <= await tx.scalar(text("SELECT clock_timestamp()"))
    ):
        raise LookupError
    params = row["params"]
    revision = await actions._member_revision(
        tx, actions._origin(grant), grant.workspace_id
    )
    if row["proposal"].get("member_revision") != revision:
        raise PermissionError
    subject = await resolve(
        tx,
        grant,
        {k: v for k, v in params.items() if k in ("target", "item", "account")},
    )
    if subject.revision != row["proposal"]["revision"] or row[
        "expires_at"
    ] <= await tx.scalar(text("SELECT clock_timestamp()")):
        raise LookupError
    return (
        subject,
        row["proposal"]["args"]["media_sha256"],
        row["expires_at"],
        params["proof"],
    )


@dataclass(frozen=True, repr=False)
class ProposedImage:
    change_ref: str
    review_code: str
    data: bytes
    expires_at: datetime

    async def current(self, tx, grant, service):
        try:
            _, _, expires, expected = await _pending(tx, grant, self.change_ref)
            return (
                expires == self.expires_at
                and expected == self.review_code
                and "stories:review-media" in grant.scopes
            )
        except (ValueError, LookupError):
            return False


async def image(access, grant, change_ref, *, actor=None):
    if actor is None and "stories:review-media" not in grant.scopes:
        raise PermissionError
    async with owner_media._owner(
        access, grant, lock_sources=True, browser=actor
    ) as tx:
        subject, expected, expires, proof = await _pending(tx, grant, change_ref)
    actual, picture = await _photo(
        _Admission(
            access,
            grant,
            subject,
            change_ref=change_ref,
            browser=actor,
            expires=expires,
        )
    )
    if actual != expected:
        return None
    return ProposedImage(change_ref, proof, picture, expires)


async def browser_image(access, actor, workspace_id, connection_ref, change_ref):
    from src.services.target import owner_actions as actions

    async with access._tenant(actor, workspace_id) as tx:
        await actions._bind(tx, connection_ref)
        grant = connections._selection(
            await actions._connection(tx, actor, workspace_id, connection_ref)
        )
    result = await image(access, grant, change_ref, actor=actor)
    if not result:
        raise LookupError
    async with owner_media._owner(
        access, grant, lock_sources=True, browser=actor
    ) as tx:
        _, _, expires, proof = await _pending(tx, grant, change_ref)
        if result.review_code != proof:
            raise LookupError
        row = await actions._connection(tx, actor, workspace_id, connection_ref)
        end, _ = await actions._deadline(access, tx, row, grant, browser=actor)
        deadline = await access.check_window(
            tx, row, issuing=False, expires=min(expires, end)
        )
    connections.require_handoff(deadline)
    return result, deadline

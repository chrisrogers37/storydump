"""A reviewed Drive image, bound to one intent until that intent ends.

The admission service calls bind_publication in the transaction that approved
the Story. Neither a command argument nor a job payload carries the pin. The
worker checks the same locked facts and the bytes handed to transit. Its
checkpoints bind the resulting upload and container to that same decision.
"""

from __future__ import annotations

import hashlib
import json
import re

from src.services.target import readers


class PublicationChanged(ValueError):
    """Current evidence cannot establish the publication the owner reviewed."""


def _digest(*values) -> str:
    data = json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


# Called under the canonical source/workspace/account/item/intent locks.
# Drive refreshes its hourly access token on demand. Only the grant's state
# determines availability. Instagram needs a current, unexpired login.
_SUBJECT = """
SELECT i.id, i.workspace_id, i.ig_account_id, i.media_item_id, m.source_id,
       a.provider_account_ref, m.provider_file_ref, s.config AS source_config,
       w.dry_run_mode, i.state, i.publish_step, i.transit_asset_ref,
       i.ig_container_id, i.owner_publication,
       jsonb_build_array(
           i.workspace_id, i.id, i.ig_account_id, i.provider_account_ref,
           i.media_item_id, m.source_id, m.provider_file_ref, m.content_hash,
           m.media_kind, m.mime_type, s.config, s.source_use_epoch,
           drive.id, drive.granted_by_user_id, ig.id, mapping.authorization_id,
           w.api_publishing_enabled, w.dry_run_mode, w.approval_mode,
           s.approval_mode, i.approval_mode, i.approval_rule, i.origin,
           extract(epoch FROM i.schedule_slot_at), i.repeat_unit,
           i.repeat_every, i.repeat_days, i.repeat_at,
           coalesce(a.posts_per_day,w.posts_per_day), coalesce(a.tz,w.tz),
           w.repost_ttl_days
       )::text AS reviewed
  FROM post_intents i
  JOIN workspaces w ON w.id=i.workspace_id
  JOIN ig_accounts a ON a.workspace_id=w.id AND a.id=i.ig_account_id
  JOIN media_items m ON m.workspace_id=w.id AND m.id=i.media_item_id
  JOIN media_sources s ON s.workspace_id=w.id AND s.id=m.source_id
  JOIN oauth_credentials drive ON drive.workspace_id=w.id AND drive.provider='gdrive'
  JOIN oauth_credentials ig ON ig.workspace_id=w.id AND ig.ig_account_id=a.id
       AND ig.provider='ig_login'
  LEFT JOIN meta_identity_mappings mapping ON mapping.workspace_id=w.id
       AND mapping.credential_id=ig.id AND mapping.is_current
 WHERE i.workspace_id=:ws AND i.id=:intent AND i.state IN ('approved','publishing')
   AND w.state='active' AND NOT w.is_paused AND NOT i.cancel_requested
   AND (w.api_publishing_enabled OR w.dry_run_mode)
   AND a.state='active' AND a.provider_account_ref=i.provider_account_ref
   AND (mapping.authorization_id IS NULL OR mapping.account_ref=a.provider_account_ref)
   AND ig.state='active' AND (ig.expires_at IS NULL OR ig.expires_at>clock_timestamp())
   AND drive.state='active' AND s.provider='gdrive' AND s.state='active'
   AND NOT coalesce((s.config->>'removed')::boolean,false)
   AND m.state='available' AND NOT m.source_projection_redacted
   AND m.media_kind='image' AND m.link_url IS NULL
"""


async def bind_publication(
    session,
    *,
    workspace_id: str,
    intent_id: str,
    account_id: str,
    item_id: str,
    source_id: str,
    provider_account_ref: str,
    provider_file_ref: str,
    media_sha256: str,
    dry_run: bool,
) -> None:
    """Bind a fresh approval, or raise so admission rolls back the job too."""
    params = {"ws": str(workspace_id), "intent": str(intent_id)}
    row = await readers.row(session, _SUBJECT, **params)
    if (
        not row
        or row["state"] != "approved"
        or row["publish_step"] != "none"
        or row["owner_publication"] is not None
        or row["transit_asset_ref"] is not None
        or row["ig_container_id"] is not None
        or row["dry_run_mode"] is not dry_run
        or str(row["ig_account_id"]) != str(account_id)
        or str(row["media_item_id"]) != str(item_id)
        or str(row["source_id"]) != str(source_id)
        or not isinstance(provider_account_ref, str)
        or not provider_account_ref.strip()
        or row["provider_account_ref"] != provider_account_ref
        or not isinstance(provider_file_ref, str)
        or not provider_file_ref.strip()
        or row["provider_file_ref"] != provider_file_ref
        or not isinstance(media_sha256, str)
        or not re.fullmatch("[0-9a-f]{64}", media_sha256)
    ):
        raise PublicationChanged
    target = _digest(row["reviewed"])
    # Scope even the image digest to one decision. A copy of the same file
    # in another workspace cannot be correlated through this column.
    pin = {"v": 1, "target": target, "image": _digest(target, media_sha256)}
    bound = await readers.row(
        session,
        "UPDATE post_intents SET owner_publication=CAST(:pin AS jsonb)"
        " WHERE workspace_id=:ws AND id=:intent AND state='approved'"
        " AND publish_step='none' AND owner_publication IS NULL RETURNING id",
        **params,
        pin=json.dumps(pin),
    )
    if not bound:
        raise PublicationChanged


def verify_media(pin: dict, media: bytes) -> None:
    """Only the exact immutable download may cross the upload boundary."""
    if (
        type(media) is not bytes
        or not media
        or _digest(pin["target"], hashlib.sha256(media).hexdigest()) != pin["image"]
    ):
        raise PublicationChanged


def checkpoint(pin, stage: str, ref: str, destination: str) -> dict | None:
    """Return the pin to save atomically with the successful provider step."""
    if pin is None:
        return None
    if not isinstance(pin, dict) or type(ref) is not str or not ref.strip():
        raise PublicationChanged
    parent = pin.get("transit" if stage == "container" else "image")
    if not parent or not pin.get("target"):
        raise PublicationChanged
    return {**pin, stage: _digest(pin["target"], parent, stage, destination, ref)}


def verify_checkpoints(pin: dict, intent: dict) -> None:
    """A status poll may settle a past effect even after the source has gone.
    It must still address the exact reviewed account and container."""
    step = intent["publish_step"]
    for stage, key, required in (
        ("transit", "transit_asset_ref", step != "none"),
        ("container", "ig_container_id", step not in ("none", "transit_uploaded")),
    ):
        ref = intent[key]
        if required:
            if checkpoint(pin, stage, ref, intent["provider_account_ref"]) != pin:
                raise PublicationChanged
        elif stage in pin or ref is not None:
            raise PublicationChanged


async def verify_publication(session, *, job: dict, intent: dict, pin: dict) -> None:
    """Re-read under the caller's locks before each new effect."""
    row = await readers.row(
        session, _SUBJECT, ws=str(job["workspace_id"]), intent=str(intent["id"])
    )
    payload = job["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if (
        not row
        or not isinstance(pin, dict)
        or pin.get("v") != 1
        or pin != row["owner_publication"]
        or pin.get("target") != _digest(row["reviewed"])
        or not re.fullmatch("[0-9a-f]{64}", str(pin.get("image")))
        or payload.get("dry_run") is not row["dry_run_mode"]
        or (row["dry_run_mode"] and row["publish_step"] != "none")
        or job.get("serialization_key") != f"ig:{row['provider_account_ref']}"
        or intent.get("provider") != "gdrive"
        or intent.get("media_kind") != "image"
        or any(
            intent[key] != row[key]
            for key in (
                "workspace_id",
                "ig_account_id",
                "media_item_id",
                "source_id",
                "provider_account_ref",
                "provider_file_ref",
                "source_config",
                "transit_asset_ref",
                "ig_container_id",
            )
        )
    ):
        raise PublicationChanged
    verify_checkpoints(pin, row)

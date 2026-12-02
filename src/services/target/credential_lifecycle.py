"""The credential lifecycle executors.

Two executors and one provider door. `refresh_credential` consumes the clock's
weekly mints: load the token, ask the provider for a fresh one, swap in place.
`reauth_prompt` consumes `fn_clock_tick`'s reauthentication mints: tell the human, through
the workspace's own bindings, that posting for an account is paused until they
reconnect. Between them, a credential cannot die silently.

## Transaction discipline

A database transaction never spans a provider call. The refresh executor is
three phases — load+commit, provider call, write+commit — each phase on its
own transaction from :func:`unit_of_work.poller_session_factory` (the same shape
`deliver_outbox` uses: the lane's session is for the job row; the work rides
tenant-GUC'd sessions of its own). The egress floor enforces this structurally:
a provider call inside an open UoW transaction raises, so getting this wrong
here is loud, not latent.

## The failure taxonomy routes three ways

- **Definitive auth-class rejection** (:class:`RefreshRejected` — the provider
  ANSWERED and the answer is "this credential is bad"): `mark_dead` performs
  both flips in one transaction — credential → ``expired``, account →
  ``reauth_required``. No inline prompt mint: the `fn_clock_tick` is the single
  producer of `reauth_prompt` jobs and picks the account up on its next tick
  (marker NULL = immediately eligible), so prompting has exactly one door.
  The flips run under the account's source prefix and are bound to what the
  token was issued under: a rejection that outlived a
  reauthorization flips nothing. Every 400, 401 or 403 is this answer, a body
  with no readable code included, unless its error code is in
  `_TEMPORARY_CODES`.
- **Transient** (network faults, 429, 5xx, and a 400, 401 or 403 carrying one
  of Meta's temporary codes — no answer about the credential): raise, and
  the lane's ladder retries with the attempt consumed. Never `mark_dead` on a
  fault: transient classes must not take the liveness edge.
- **Undecryptable** (the ring cannot read the stored payload):
  :func:`ig_login_oauth.load_credential` already performed and committed the
  dead flips before raising — through the same wrapper, bound to the same
  capture, as a rejection (`past_posts_lifecycle.credential_rejected`) — so the
  job's work is therefore DONE: the executor returns success rather than
  retrying a payload that cannot become readable.

A ring this process cannot BUILD (`oauth_states.RingUnavailable`) takes none
of the three: it raises before the payload is read, into the retry budget like
a transient, and nothing flips — the payload is fine and the fixed key reads it.

The token never appears in any raise, log, or error detail, on any path.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import text

from src.exceptions.base import StorydumpError
from src.services.target import (
    past_posts_lifecycle,
    audit,
    credential_removal,
    egress,
    google_drive_oauth,
    google_oidc,
    meta_adapter,
    outbox,
    unit_of_work,
)
from src.services.target import ig_login_oauth as oauth
from src.services.target import oauth_states

logger = logging.getLogger(__name__)


class RefreshRejected(StorydumpError):
    """The provider definitively rejected the credential (auth-class answer).

    Carries the HTTP status and Meta's error fields as
    `meta_adapter.error_fields` reads them (`meta_error`) — never the token,
    and nothing else from the response body (a provider error body can echo
    request parameters back).
    """

    def __init__(
        self, status_code: int, meta_error: str = meta_adapter.ERROR_FIELDS_UNREAD
    ):
        self.status_code = status_code
        self.meta_error = meta_error
        super().__init__(f"provider rejected the credential (HTTP {status_code})")


class RefreshTransient(StorydumpError):
    """No answer about the credential: a 429 or 5xx, or a 400, 401 or 403
    carrying one of Meta's temporary codes. The lane's ladder owns the retry."""

    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"transient refresh failure (HTTP {status_code})")


#: Auth-class statuses on the refresh endpoint. 400 is included deliberately:
#: the request shape is fixed (two params built by `refresh_params`), so a 400
#: here is about the token unless Meta says it is throttling or down. A refusal
#: on any of them is final unless its error code is in `_TEMPORARY_CODES`, and
#: then it is transient, as a 429 and a 5xx are.
_REJECTED_STATUSES = frozenset({400, 401, 403})

#: Meta's temporary error codes, which its error-handling guide says to wait
#: out and retry: 1 (API Unknown), 2 (API Service), 4 (API Too Many Calls),
#: 17 (API User Too Many Calls) and 341 (Application limit reached). None is
#: about the token.
_TEMPORARY_CODES = frozenset({1, 2, 4, 17, 341})


async def ig_refresh(
    token: str, *, client: Optional[httpx.AsyncClient] = None
) -> tuple[str, Optional[datetime]]:
    """The real refresh door: `graph.instagram.com/refresh_access_token`.

    Returns ``(new_token, expires_at)``. A per-call client is deliberate —
    refreshes run at a weekly cadence per credential, so pooling would manage
    a connection that is nearly always idle. *client* exists for tests.
    """
    params = oauth.refresh_params(token)
    policy = egress.EgressPolicy(timeout_class="fast")
    if client is not None:
        resp = await egress.request(
            client, "GET", oauth.REFRESH_URL, policy=policy, params=params
        )
    else:
        async with httpx.AsyncClient() as own:
            resp = await egress.request(
                own, "GET", oauth.REFRESH_URL, policy=policy, params=params
            )
    if resp.status_code == 200:
        body = resp.json()
        new_token = body.get("access_token")
        if not new_token:
            # A 200 with no token is not an answer; retry, never mark dead.
            raise RefreshTransient(200)
        expires_at = None
        if body.get("expires_in") is not None:
            expires_at = datetime.now(timezone.utc) + timedelta(
                seconds=int(body["expires_in"])
            )
        return new_token, expires_at
    if resp.status_code in _REJECTED_STATUSES:
        if meta_adapter.error_code(resp) in _TEMPORARY_CODES:
            raise RefreshTransient(resp.status_code)
        meta = meta_adapter.error_fields(resp, secrets=(token,))
        raise RefreshRejected(resp.status_code, meta)
    raise RefreshTransient(resp.status_code)


#: Google answers 200 for a revoked grant and 400 for one that was already
#: invalid. The SECOND IS THE OUTCOME WE WANTED — a user who disconnects twice,
#: or whose token Google already dropped, ends in exactly the state the revoke
#: was for. Collapsing them into "failed" would event a false alarm on the
#: commonest repeat path.
_REVOKE_SETTLED = frozenset({200, 400})


async def revoke_workspace_credentials(deps, session, job) -> str:
    """Dispatch removal using the stored provider and the grant bound at removal.

    An old job naming only a reusable credential id cannot establish which
    grant the user removed. Hold it for reconciliation without reading a token.
    A bound Google job retries provider failures with its original digest.
    """
    payload = job.get("payload") or {}
    credential_id = str(payload["credential_id"])
    workspace_id = str(job["workspace_id"])
    factory = unit_of_work.poller_session_factory(deps.engine, workspace_id)
    async with factory() as s:
        row = (
            await s.execute(
                text(
                    "SELECT c.provider, c.state, "
                    f"{oauth_states.CIPHERTEXT_DIGEST_SQL} AS digest, c.encrypted_payload"
                    " FROM oauth_credentials c WHERE c.id = :cid AND c.workspace_id = :ws"
                ),
                {"cid": credential_id, "ws": workspace_id},
            )
        ).first()
    if row is None:
        return "absent"
    provider, state, digest, encrypted = row
    if payload.get("v") != 2 or not payload.get("digest"):
        await _audit_revoke_failed(factory, job, provider, "unbound_legacy_grant")
        logger.warning(
            "provider withdrawal requires reconciliation for legacy job %s", job["id"]
        )
        return "unbound_legacy_grant"
    if state != "revoked" or digest != payload["digest"]:
        await _audit_revoke_failed(factory, job, provider, "grant_changed")
        return "stale"
    if provider == oauth.PROVIDER:
        async with factory() as s:
            await credential_removal.record_meta_withdrawal(
                s, workspace_id=workspace_id, credential_id=credential_id, digest=digest
            )
            await s.commit()
        return "manual_withdrawal_required"
    if provider != google_drive_oauth.PROVIDER:
        await _audit_revoke_failed(factory, job, provider, "unknown_provider")
        return "unknown_provider"
    keys = oauth_states.ring()
    try:
        refresh_token = google_drive_oauth.decode_payload(
            keys.decrypt(encrypted)
        ).refresh_token
    except Exception:
        # Deliberately not logging the exception: it can carry ciphertext.
        await _audit_revoke_failed(factory, job, provider, "undecryptable")
        logger.warning(
            "revoke_workspace_credentials %s: credential %s undecryptable —"
            " audited and abandoned, the Google grant may still be live",
            job["id"],
            credential_id,
        )
        return "undecryptable"

    async with httpx.AsyncClient() as client:
        status = await google_oidc.revoke_token(client, token=refresh_token)

    if status in _REVOKE_SETTLED:
        return "revoked" if status == 200 else "already_invalid"

    raise RevokeRetryable(status)


class RevokeRetryable(StorydumpError):
    """Google answered something that might succeed later. Carries the status
    only — never the token, never the body."""

    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"google revoke answered {status_code}")


async def _audit_revoke_failed(factory, job, provider: str, reason: str) -> None:
    """The `revoke_failed` record. Its own transaction,
    so the record survives whatever the caller does next.

    The commit is what makes that true, and it is this helper's to make:
    `poller_session_factory` applies the GUCs and yields, so closing the
    session rolls back, and `audit.record` writes "in the CALLER's
    transaction" by contract. Without it the row is written and discarded --
    and this is the only trace of a revoke that failed, on a branch that
    deliberately lets the job SUCCEED.
    """
    async with factory() as s:
        await audit.record(
            s,
            workspace_id=str(job["workspace_id"]),
            entity_kind="oauth_credential",
            entity_id_sql=":cid",
            from_state=None,
            to_state=None,
            detail={
                "event": "revoke_failed",
                "reason": reason,
                "provider": provider,
                "job_id": str(job["id"]),
            },
            cid=str(job["payload"]["credential_id"]),
        )
        await s.commit()


async def refresh_credential(deps, session, job) -> str:
    """Executor for the clock's `refresh_credential` mints.

    A routine refresh swaps the token in place and keeps its authorization, so
    a past-posts source keeps its generation and epoch. A rejection is bound to what the
    token was issued under, captured before the token is read
    (`past_posts_lifecycle.credential_rejected`): after a reauthorization it
    flips nothing (`stale`).
    """
    payload = job.get("payload") or {}
    credential_id = str(payload["credential_id"])
    workspace_id = str(job["workspace_id"])
    factory = unit_of_work.poller_session_factory(deps.engine, workspace_id)

    # The source read — load, own transaction, committed before any provider talk.
    try:
        async with factory() as s:
            # A credential revoked since this job was minted — a removed
            # destination's — is left exactly as it is: no provider call, no
            # flip. The clock mints only for `active` credentials, so this is
            # the one-tick window between a mint and a removal.
            state = await oauth.credential_state(s, credential_id=credential_id)
            if state is not None and state != "active":
                logger.info(
                    "refresh_credential %s: credential %s is %s — nothing to refresh",
                    job["id"],
                    credential_id,
                    state,
                )
                return "stale"
            # Loading the token checks the capture again in case another worker
            # refreshed or replaced it between these reads.
            captured = await past_posts_lifecycle.capture_credential(
                s, workspace_id=workspace_id, credential_id=credential_id
            )
            if captured is None:
                return "missing"
            token = await oauth.load_credential(
                s, credential_id=credential_id, captured=captured
            )
    except oauth.CredentialUndecryptable:
        # The read already handled the captured grant under the account's
        # source prefix. Retrying cannot make this payload readable.
        logger.warning(
            "refresh_credential %s: captured credential %s was unreadable",
            job["id"],
            credential_id,
        )
        return "undecryptable"
    except oauth_states.OAuthStateRefused:
        logger.info(
            "refresh_credential %s: credential %s changed before the token was read",
            job["id"],
            credential_id,
        )
        return "stale"

    # The provider call — the provider call, outside any transaction (floor-enforced).
    try:
        new_token, expires_at = await deps.refresh(token)
    except RefreshRejected as exc:
        # The liveness checkpoint — the liveness edge: both flips, one transaction, under
        # the account's source prefix. The `fn_clock_tick` mints the reauth
        # prompt on its next tick.
        async with factory() as s:
            outcome = await past_posts_lifecycle.credential_rejected(
                s,
                workspace_id=workspace_id,
                credential_id=credential_id,
                captured=captured,
            )
            await s.commit()
        if outcome == "stale":
            logger.info(
                "refresh_credential %s: credential %s rejected (HTTP %s) after"
                " the captured grant changed",
                job["id"],
                credential_id,
                exc.status_code,
            )
            return "stale"
        logger.warning(
            "refresh_credential %s: credential %s definitively rejected"
            " (HTTP %s; %s) — marked dead, account flipped to reauth_required",
            job["id"],
            credential_id,
            exc.status_code,
            exc.meta_error,
        )
        return "rejected"

    # The token checkpoint — swap in place (same row id, no zero-credential
    # window). The next tick's mint re-arms next_refresh_at.
    async with factory() as s:
        swapped = await oauth.store_refreshed_credential(
            s,
            workspace_id=workspace_id,
            credential_id=credential_id,
            expected_digest=captured.digest,
            token=new_token,
            expires_at=expires_at,
        )
        await s.commit()
    return "refreshed" if swapped else "stale"


async def reauth_prompt(deps, session, job) -> str:
    """Executor for `fn_clock_tick`'s reauthentication mints.

    Enqueues one `notification` outbox row per push binding. No provider call
    happens here — the sender delivers; this executor only writes rows, so a
    single transaction covers the check and the enqueue together.
    """
    from src.services.target import prompts

    payload = job.get("payload") or {}
    account_id = str(payload["ig_account_id"])
    factory = unit_of_work.poller_session_factory(deps.engine, str(job["workspace_id"]))

    async with factory() as s:
        row = (
            (
                await s.execute(
                    text(
                        "SELECT state, workspace_id, provider_account_ref"
                        " FROM ig_accounts WHERE id = :a"
                    ),
                    {"a": account_id},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            logger.warning(
                "reauth_prompt %s: account %s has no row", job["id"], account_id
            )
            return "missing"
        if row["state"] != "reauth_required":
            # Reconnected (or moved on) between mint and execution — a stale
            # prompt must not fire. Success: the state machine already won.
            return "stale"
        bindings = await prompts.push_bindings(s, str(row["workspace_id"]))
        if not bindings:
            # No surface to say it on. The marker was stamped at mint, so the
            # cadence re-prompts next week — by then a binding may exist.
            logger.warning(
                "reauth_prompt %s: workspace %s has no push binding — nothing enqueued",
                job["id"],
                row["workspace_id"],
            )
            return "no-surface"
        body = (
            f"⚠️ Instagram connection for {row['provider_account_ref']} needs"
            " re-authorization. Posting for this account is paused until you"
            " reconnect it from the dashboard."
        )
        await outbox.fanout_notification(
            s, workspace_id=str(row["workspace_id"]), bindings=bindings, text=body
        )
        await s.commit()
    return "prompted"

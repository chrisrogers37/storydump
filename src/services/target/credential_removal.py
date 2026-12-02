"""The provider obligation recorded when a credential is disabled locally."""

from src.services.target import audit, jobs, vocabulary


async def record_meta_withdrawal(
    session, *, workspace_id: str, credential_id: str, digest: str
) -> None:
    """Meta app withdrawal can affect the same account in another workspace."""
    await audit.record(
        session,
        workspace_id=workspace_id,
        entity_kind="oauth_credential",
        entity_id_sql=":cid",
        from_state="revoked",
        to_state="revoked",
        detail={
            "event": "manual_withdrawal_required",
            "provider": vocabulary.PROVIDER_IG_LOGIN,
            "grant_digest": digest,
        },
        cid=credential_id,
    )


async def enqueue_google_revoke(
    session, *, workspace_id: str, credential_id: str, digest: str
):
    """A second disconnect after a reconnect owns a different queued job."""
    await jobs.enqueue(
        session,
        kind="revoke_workspace_credentials",
        workspace_id=workspace_id,
        lane="bulk",
        serialization_key=f"revoke:{credential_id}:{digest}",
        payload={"v": 2, "credential_id": credential_id, "digest": digest},
        unless_pending=True,
    )

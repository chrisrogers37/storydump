"""The provider obligation recorded when a credential is disabled locally."""

from src.services.target import audit


async def record_manual_withdrawal(
    session, *, workspace_id: str, credential_id: str, digest: str, provider: str
) -> None:
    """Record that withdrawing the provider grant may affect other workspaces."""
    await audit.record(
        session,
        workspace_id=workspace_id,
        entity_kind="oauth_credential",
        entity_id_sql=":cid",
        from_state="revoked",
        to_state="revoked",
        detail={
            "event": "manual_withdrawal_required",
            "provider": provider,
            "grant_digest": digest,
        },
        cid=credential_id,
    )

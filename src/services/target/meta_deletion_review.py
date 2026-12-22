"""Schema-owner operation. No runtime adapter or provider calls."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from src.services.target import past_posts_lifecycle


async def erase_reviewed(
    engine: AsyncEngine,
    *,
    receipt: UUID,
    target: UUID,
    case: UUID,
    reviewed_scopes: list[UUID],
) -> str:
    """One transaction for the retained-data decision and any source retirement.

    The SQL function owns all authorization checks and locks. Only it can ask
    for a retirement. Run the same membership and allocation path as account
    removal, then recheck the authorization before erasing it. A refusal rolls
    back retirement and all its mix changes as well.
    """
    params = dict(
        receipt=receipt, target=target, case=case, reviewed_scopes=reviewed_scopes
    )
    erase = text(
        "SELECT fn_meta_erase(:receipt,:target,:case,CAST(:reviewed_scopes AS uuid[]))"
    )
    async with engine.begin() as conn:
        await conn.execute(text("SET LOCAL app.actor_kind = 'migration'"))
        result = (await conn.execute(erase, params)).scalar_one()
        if result != "retire_source":
            return result
        workspace, account = (
            await conn.execute(
                text(
                    "SELECT workspace_id,ig_account_id FROM meta_deletion_receipt_scopes"
                    " WHERE receipt_id=:receipt AND scope_id=:target"
                ),
                params,
            )
        ).one()
        await past_posts_lifecycle.remove_account_past_posts(
            conn, workspace_id=str(workspace), ig_account_id=str(account)
        )
        result = (await conn.execute(erase, params)).scalar_one()
        if result != "erased_current":
            raise RuntimeError("erasure incomplete after source retirement")
        return result

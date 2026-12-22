"""Whether Library items can be scheduled on one account now, and why not.

The answer is the schedule command's own: the candidate relation
`command_executors.schedule_item` asks (`source_policy.CANDIDATE_SQL`), read
here for a page of items. It is advice to a person choosing, never a permission.
The command asks again under its own locks, and a story's rules are checked once
more when it is due.
"""

from __future__ import annotations

from typing import Optional, Sequence

from src.services.target import intent_ledger, readers, source_policy

#: What the relation has no row for: an item of another workspace's, or one that
#: is gone. The command refuses either as `not_found`.
_NOT_FOUND = {
    "suitable": False,
    "reason": "not_found",
    "blocking_locks": [],
    "warning_locks": [],
}


async def for_account(
    executor, *, workspace_id: str, ig_account_id: str, media_item_ids: Sequence[str]
) -> Optional[list[dict]]:
    """One answer per item, in the order asked, or None when the account is not
    one of this workspace's that a story can be planned onto.

    ``reason`` is the relation's code, None when the item can be scheduled.
    ``in_the_way`` names the locks on it, and ``overridable`` says whether they
    are all that stops it and the command offers to go past them.

    The relation scans the workspace's items even when asked about one, so a
    page is one call cut to its items, not a call per item."""
    account = await readers.row(
        executor,
        "SELECT a.id FROM ig_accounts a WHERE a.workspace_id = :ws AND a.id = :acct"
        f" AND {intent_ledger.LIVE_ACCOUNT}",
        ws=workspace_id,
        acct=ig_account_id,
    )
    if account is None:
        return None
    context = await source_policy.display_context(executor, workspace_id=workspace_id)
    verdicts = await readers.rows(
        executor,
        f"SELECT v.* FROM ({source_policy.CANDIDATE_SQL}) v"
        " WHERE v.media_item_id = ANY(CAST(:items AS uuid[]))",
        **context.binds(),
        acct=ig_account_id,
        sid=None,
        media=None,
        intent=None,
        items=list(media_item_ids),
    )
    by_item = {str(verdict["media_item_id"]): verdict for verdict in verdicts}
    return [_answer(item, by_item.get(item, _NOT_FOUND)) for item in media_item_ids]


def _answer(item: str, verdict: dict) -> dict:
    blocking = verdict["blocking_locks"]
    return {
        "id": item,
        "eligible": verdict["suitable"],
        "reason": verdict["reason"],
        "in_the_way": [*blocking, *verdict["warning_locks"]],
        "overridable": verdict["reason"] == "locked" and not blocking,
    }

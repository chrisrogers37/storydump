"""Whether Library items can be scheduled on one account now, and why not.

The answer is the schedule command's own: the candidate relation
`command_executors.schedule_item` asks (`source_policy.CANDIDATE_SQL`). It is read
here for a page of items (:func:`for_account`), and by `workspaces.library_page`
to list only what the command would take. It is advice to a person choosing,
never a permission. The command asks again under its own locks, and a story's
rules are checked once more when it is due.
"""

from __future__ import annotations

from typing import Optional, Sequence

from src.services.target import intent_ledger, readers, source_policy

#: One answer. ``reason`` is the relation's code, None when the item can be
#: scheduled. ``in_the_way`` names the locks on it, and ``overridable`` says
#: whether they are all that stops it and the command offers to go past them.
ANSWER_FIELDS = ("eligible", "reason", "in_the_way", "overridable")

#: The answer on every item the relation has a row for, bound by :func:`binds`.
ANSWERS_SQL = (
    "SELECT v.media_item_id, v.suitable AS eligible, v.reason,"
    " v.blocking_locks || v.warning_locks AS in_the_way,"
    " v.reason IS NOT DISTINCT FROM 'locked' AND v.blocking_locks = '{}' AS overridable"
    f" FROM ({source_policy.CANDIDATE_SQL}) v"
)

#: What the relation has no row for: an item of another workspace's, or one that
#: is gone. The command refuses either as `not_found`.
_NOT_FOUND = dict(zip(ANSWER_FIELDS, (False, "not_found", [], False)))


async def binds(
    executor, *, workspace_id: str, ig_account_id: str, source_id=None
) -> Optional[dict]:
    """What :data:`ANSWERS_SQL` binds for one account, or None when the account is
    not one of this workspace's that a story can be planned onto. It refuses
    before it takes `source_policy.display_context`'s locks."""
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
    return dict(
        context.binds(), acct=ig_account_id, sid=source_id, media=None, intent=None
    )


async def for_account(
    executor, *, workspace_id: str, ig_account_id: str, media_item_ids: Sequence[str]
) -> Optional[list[dict]]:
    """One answer per item, in the order asked, or None when no story can be
    planned onto the account (:func:`binds`).

    The relation scans the workspace's items even when asked about one, so a
    page is one call cut to its items, not a call per item."""
    bound = await binds(
        executor, workspace_id=workspace_id, ig_account_id=ig_account_id
    )
    if bound is None:
        return None
    rows = await readers.rows(
        executor,
        f"SELECT a.* FROM ({ANSWERS_SQL}) a"
        " WHERE a.media_item_id = ANY(CAST(:items AS uuid[]))",
        **bound,
        items=list(media_item_ids),
    )
    answers = {str(row.pop("media_item_id")): row for row in rows}
    return [{"id": item, **answers.get(item, _NOT_FOUND)} for item in media_item_ids]

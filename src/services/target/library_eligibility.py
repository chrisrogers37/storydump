"""Whether Library items can be scheduled on one account now, and why not.

The answer is the schedule command's own: the candidate relation
`command_executors.schedule_item` asks (`source_policy.CANDIDATE_SQL`). It is read
here for a page of items (:func:`for_account`), and by `workspaces.library_page`
to list only what the command would take. It is advice to a person choosing,
never a permission. The command asks again under its own locks, and a story's
rules are checked once more when it is due.

Beside the answer each item carries what is recorded of its use on the
account (:data:`USE_FIELDS`), which decides nothing about eligibility.
"""

from __future__ import annotations

from typing import Optional, Sequence

from src.services.target import intent_ledger, readers, source_policy

#: One answer. ``reason`` is the relation's code, None when the item can be
#: scheduled. ``in_the_way`` names the locks on it, and ``overridable`` says
#: whether they are all that stops it and the command offers to go past them.
ANSWER_FIELDS = ("eligible", "reason", "in_the_way", "overridable")

#: An item's use on the account. ``last_used_at`` is when its newest story went
#: out there, or None. ``never_used`` says that no use of it is recorded there
#: and that the record has no gap.
USE_FIELDS = ("last_used_at", "never_used")

#: :data:`USE_FIELDS` of the item row `m`, over :func:`use_join`. `times_posted`
#: counts every use, so where it is not the number of posted stories, some use
#: has no account to its name and nothing says "never".
USE_COLUMNS = (
    "used.last_used_at,"
    " used.here IS NOT TRUE AND m.times_posted = COALESCE(used.posted, 0)"
    " AS never_used"
)

#: The answer on every item the relation has a row for, bound by :func:`binds`.
ANSWERS_SQL = (
    "SELECT v.media_item_id, v.suitable AS eligible, v.reason,"
    " v.blocking_locks || v.warning_locks AS in_the_way,"
    " v.reason IS NOT DISTINCT FROM 'locked' AND v.blocking_locks = '{}' AS overridable"
    f" FROM ({source_policy.CANDIDATE_SQL}) v"
)

#: What the relation has no row for: an item of another workspace's, or one that
#: is gone. The command refuses either as `not_found`.
_NOT_FOUND = dict(
    zip(ANSWER_FIELDS + USE_FIELDS, (False, "not_found", [], False, None, False))
)


def use_join(items: str) -> str:
    """The join :data:`USE_COLUMNS` reads: the stories of *items*, a uuid[]
    expression, that went out or may have, grouped once. MATERIALIZED, so that no
    plan goes through the workspace's stories again for every item.

    Two kinds date nothing and still deny "never": a dry run, which nobody saw, and
    a story that was given up in review, whose debit stands
    (`publish_cap.resolve_cancel`)."""
    return (
        " LEFT JOIN (WITH uses AS MATERIALIZED (SELECT i.media_item_id,"
        " count(*) FILTER (WHERE i.state = 'posted') AS posted,"
        " bool_or(i.ig_account_id = :acct) AS here,"
        " max(i.entered_state_at) FILTER (WHERE i.ig_account_id = :acct"
        " AND i.state = 'posted' AND i.published_via <> 'dry_run') AS last_used_at"
        " FROM post_intents i"
        f" WHERE i.workspace_id = :ws AND i.media_item_id = ANY({items})"
        " AND (i.state = 'posted'"
        " OR i.cap_consumed_on IS NOT NULL AND i.cap_refunded_at IS NULL)"
        " GROUP BY i.media_item_id) SELECT * FROM uses) used"
        " ON used.media_item_id = m.id"
    )


async def binds(
    executor, *, workspace_id: str, ig_account_id: str, source_id=None
) -> Optional[dict]:
    """What :data:`ANSWERS_SQL` and :func:`use_join` bind for one account, or None
    when the account is not one of this workspace's that a story can be planned
    onto. It refuses before it takes `source_policy.display_context`'s locks."""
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
    """One answer per item, with its use on the account, in the order asked, or
    None when no story can be planned onto the account (:func:`binds`).

    The relation scans the workspace's items even when asked about one, so a
    page is one call cut to its items, not a call per item."""
    bound = await binds(
        executor, workspace_id=workspace_id, ig_account_id=ig_account_id
    )
    if bound is None:
        return None
    ids = "CAST(:items AS uuid[])"
    rows = await readers.rows(
        executor,
        f"SELECT a.*, {USE_COLUMNS} FROM ({ANSWERS_SQL}) a"
        " JOIN media_items m ON m.workspace_id = :ws AND m.id = a.media_item_id"
        f"{use_join(ids)}"
        f" WHERE a.media_item_id = ANY({ids})",
        **bound,
        items=list(media_item_ids),
    )
    answers = {str(row.pop("media_item_id")): row for row in rows}
    return [{"id": item, **answers.get(item, _NOT_FOUND)} for item in media_item_ids]

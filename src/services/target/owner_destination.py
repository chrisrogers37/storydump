"""Reviewed handle-only destinations. A provider account always requires private consent."""

import re

from src.services.target import (
    commands,
    owner_change_contract as changes,
    owner_targets,
    provisioning,
    readers,
    source_state,
    upcoming,
)
from src.services.target.owner_inspection import utc_slot
from src.services.target.owner_proposals import _revision


async def prepare(tx, grant, params):
    if not {changes.REVIEW, changes.DESTINATIONS} <= grant.scopes:
        raise PermissionError
    if params.keys() != {"handle", "schedule"} or params["schedule"] not in (
        "start",
        "park",
    ):
        raise ValueError("Choose a handle and a schedule")
    raw = params["handle"]
    if not isinstance(raw, str) or not re.fullmatch(changes.HANDLE, raw):
        raise ValueError("Use one handle")
    handle = provisioning.handle_from(raw)
    start = params["schedule"] == "start"
    if start and changes.PUBLISHING not in grant.scopes:
        raise PermissionError
    ws = grant.workspace_id
    await source_state.lock_all_workspace_sources(tx, workspace_id=ws)
    if await readers.row(
        tx,
        """SELECT 1 FROM ig_accounts WHERE workspace_id=:ws AND state<>'moved'
        AND (lower(ltrim(handle,'@'))=lower(:handle) OR provider_account_ref=:ref) LIMIT 1""",
        ws=ws,
        handle=handle,
        ref=provisioning.manual_ref_for(handle),
    ):
        raise ValueError("This handle already has a destination")
    defaults = await readers.row(
        tx,
        """SELECT tz,posts_per_day,posting_hours_start,posting_hours_end,
        is_paused,dry_run_mode,api_publishing_enabled,updated_at FROM workspaces WHERE id=:ws AND state='active'""",
        ws=ws,
    )
    if not defaults:
        raise PermissionError
    first = None
    after = "Add a handle only. No automatic schedule."
    effects = "No Instagram login, credential or ownership check. Members can see the handle. "
    if start:
        row = await readers.row(
            tx, f"SELECT {upcoming.first_slot_sql('now()')} AS slot", ws=ws, acct=None
        )
        first = utc_slot(row["slot"])
        after = f"Start at {owner_targets.slot(row['slot'], defaults['tz'])}. Inherit {defaults['posts_per_day']} per day."
        effects += (
            "Connected Telegram groups can receive approval requests or notices even if no media is ready. "
            "Dry runs need no login. Automatic posting rules can apply after Instagram connects. "
            "Check the Queue. Creating the destination does not post a Story."
        )
        if defaults["is_paused"]:
            effects += " Workspace paused."
        if defaults["dry_run_mode"]:
            effects += " Dry run on."
    else:
        effects += (
            "This destination has no first slot. Adding it again or connecting Instagram later will not start automatic scheduling. "
            "Members may still plan Stories manually."
        )
    return dict(
        kind="create_destination",
        args=dict(handle=handle, schedule=start),
        first_slot=first,
        revision=_revision(defaults, first),
        target="@" + handle,
        before="No destination with this handle.",
        after=after,
        effects=effects,
        publishing=start,
    )


async def apply(tx, grant, proposal):
    args = proposal["args"]
    if not {changes.REVIEW, changes.DESTINATIONS} <= grant.scopes or (
        args["schedule"] and changes.PUBLISHING not in grant.scopes
    ):
        raise PermissionError
    ws = grant.workspace_id
    try:
        account, created = await provisioning.create_destination(
            tx, workspace_id=ws, **args
        )
    except provisioning.ProvisioningRefused:
        raise commands.CommandRefused("invalid_args") from None
    # The ordinary resource is an upsert. An existing row is never the
    # reviewed creation, so roll any such update back with the decision.
    row = await readers.row(
        tx,
        """SELECT handle,provider_account_ref,next_slot_at FROM ig_accounts
       WHERE workspace_id=:ws AND id=:id AND state='active' AND tz IS NULL AND posts_per_day IS NULL
       AND posting_hours_start IS NULL AND posting_hours_end IS NULL
       AND NOT EXISTS (SELECT FROM oauth_credentials WHERE workspace_id=:ws AND ig_account_id=:id)""",
        ws=ws,
        id=account,
    )
    if (
        not created
        or not row
        or row["handle"] != args["handle"]
        or row["provider_account_ref"] != provisioning.manual_ref_for(args["handle"])
        or (utc_slot(row["next_slot_at"]) if row["next_slot_at"] is not None else None)
        != proposal["first_slot"]
    ):
        raise commands.CommandRefused("invalid_args")
    return commands.CommandResult("executed", {})

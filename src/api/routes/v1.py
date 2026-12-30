"""The `/api/v1` surface: reads as resources, writes as the closed vocabulary.

The router's shape:

- **Reads are resources** because the web surface is *pull* — it
  reads ledger state, it does not receive interaction requests. Every read is
  workspace-keyed in the URL and passes the ONE gate
  (`tenant_resolution.authorize_member`) before touching a row; a workspace
  the caller is not a member of answers **404, never 403** (no
  existence oracle — the same 404 a workspace that does not exist gets).
- **Writes are the closed vocabulary made literal**: one route,
  ``POST /workspaces/{ws}/commands/{command}``, whose path segment the port
  validates against `commands.VOCABULARY`. The route table therefore cannot
  drift from the vocabulary, and the Telegram adapter builds the same
  `Command` objects, admits each delivery in its own route (`webhooks.py`)
  and runs them through `commands.execute`. ``create_workspace`` — the one
  command with no workspace yet — has its own route.
- **The order is the port's** (`commands.ingest`: refuse cold → admit →
  execute, one transaction). What this adapter owns is the shape of its key —
  the ``Idempotency-Key`` header, admitted into `command_dedup` keyed on
  ``(web, session id, key)`` — and the status each outcome renders: a true
  replay is ``200 {"outcome": "replayed"}`` without running anything; the
  same key with a different body is 409; a refusal anywhere rolled the dedup
  row back with everything else, so a retry re-executes.

The tenant-less reads (``/me``, ``/workspaces``) run on a raw connection: the
unit of work is unconstructible without a tenant by design, and these are
user-plane reads — the membership list goes through the
`fn_memberships_for_caller()` door (`fn_memberships_for_caller`), which reads the caller
from `app.actor_user_id` and answers under the production role.
"""

from __future__ import annotations

import asyncio
import re
import json
import uuid
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from src.api.principal import (
    Principal,
    current_principal,
    refuse_token_write,
    require_engine,
    require_own_workspace,
    require_session,
)
from src.api import google_client, instagram_client
from src.api import principal as principal_mod
from src.config.settings import settings
from src.exceptions.base import StorydumpError
from src.services.target.drive_adapter import (
    DriveLostResponse,
    DriveRetryableError,
    DriveTerminalError,
)
from src.services.target import (
    bindings,
    category_mix,
    channel_bind,
    commands,
    connect_choice,
    content_runway,
    drive_credentials,
    google_drive_adapter,
    google_drive_oauth,
    identity,
    identity_link,
    ig_login_oauth,
    instagram_past_posts_adapter,
    invitations,
    library_eligibility,
    media_sync,
    provisioning,
    source_policy,
    upcoming,
    workspaces,
    vocabulary,
)
from src.services.target.commands import Command, CommandResult
from src.services.target.oauth_states import STATE_TTL_SECONDS, issue_state
from src.services.target.work_loop import WorkerConfig
from sqlalchemy import text


#: Telegram's username shape for a BOT: 5-32 characters of letters, digits and
#: underscores, ending in "bot" (case-insensitive). Both Telegram routes refuse
#: a `TARGET_TELEGRAM_BOT_USERNAME` outside it rather than minting a link to a
#: bot that cannot exist.
TELEGRAM_BOT_USERNAME_RE = re.compile(r"(?i)[a-z][a-z0-9_]{1,28}bot")


def _target_bot_username() -> str:
    """The bot the deep links name, validated once for both Telegram routes."""
    # A username, not a handle: an operator who pastes `@storydump_app_bot`
    # must not mint `t.me/@…`, which Telegram cannot open.
    bot_username = (settings.TARGET_TELEGRAM_BOT_USERNAME or "").strip().lstrip("@")
    if not bot_username:
        raise HTTPException(
            status_code=503,
            detail="telegram linking not configured: set TARGET_TELEGRAM_BOT_USERNAME",
        )
    # …and a username with Telegram's shape. A stray trailing character mints
    # a link the site refuses as a different bot, with nothing on either side
    # saying why. Refuse the setting's shape here, naming the setting and the
    # value, so the mistake is visible where it was made.
    if not TELEGRAM_BOT_USERNAME_RE.fullmatch(bot_username):
        raise HTTPException(
            status_code=503,
            detail=(
                "TARGET_TELEGRAM_BOT_USERNAME is not a Telegram bot username:"
                f" {bot_username!r} (5-32 letters, digits or underscores,"
                " ending in 'bot')"
            ),
        )
    return bot_username


router = APIRouter(tags=["v1"])

#: `command_dedup.channel` for this adapter (`webhook_ingress.CHANNELS`).
CHANNEL = principal_mod.WEB_CHANNEL
#: Required on every command. The client owns the value — the web front end
#: mints it as ``<command>:<intent_id>`` in its route handler, so a repeated
#: click replays rather than re-executes; the server owns nothing but the
#: dedup row.
IDEMPOTENCY_HEADER = vocabulary.IDEMPOTENCY_HEADER
IDEMPOTENCY_KEY_MAX = vocabulary.IDEMPOTENCY_KEY_MAX
#: Every list is bounded. The clamp is a Query constraint, so an
#: out-of-range value is a 422 rather than silently narrowed.
LIST_LIMIT_DEFAULT = vocabulary.LIST_LIMIT_DEFAULT
LIST_LIMIT_MAX = vocabulary.LIST_LIMIT_MAX


# --- seams ---------------------------------------------------------------


async def _collection(
    request: Request, ws: uuid.UUID, principal: Principal, reader, name: str
):
    async with principal_mod.member_session(request, str(ws), principal) as session:
        items = await reader(session, workspace_id=str(ws))
    return {name: items}


def _idempotency_key(request: Request) -> str:
    key = request.headers.get(IDEMPOTENCY_HEADER, "").strip()
    if not key:
        raise HTTPException(
            status_code=400,
            detail=f"{IDEMPOTENCY_HEADER} header is required on every command",
        )
    if len(key) > IDEMPOTENCY_KEY_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"{IDEMPOTENCY_HEADER} exceeds {IDEMPOTENCY_KEY_MAX} characters",
        )
    return key


async def _dispatch(
    request: Request,
    principal: Principal,
    *,
    tenant: str,
    kind: str,
    workspace_id: Optional[str],
    extra: Optional[dict[str, Any]] = None,
) -> CommandResult:
    """Key, body, one unit of work on *tenant*, then the port's `ingest`.

    The key is checked before the body is read, so a keyless request buffers
    nothing. The dedup fingerprint is taken over the raw body — never over
    *extra*, which is what this adapter adds (the pre-assigned workspace id).
    """
    if principal.is_token:
        _refuse_token_write(principal, tenant)
    key = _idempotency_key(request)
    body = await principal_mod.json_object(request)
    command = Command(
        kind=kind,
        workspace_id=workspace_id,
        actor_user_id=principal.user_id,
        channel=principal.channel,
        args={**body, **(extra or {})},
    )
    async with principal_mod.open_tenant(request, tenant, principal) as session:
        if kind == "create_workspace" and hasattr(session, "info"):
            session.info["mix_conversion_evidence"] = getattr(
                request.app.state, "mix_conversion_evidence", None
            )
        result = await commands.ingest(
            session,
            command,
            external_ref=key,
            principal=principal.dedup_principal,
            payload=body,
        )
        if principal.is_token:
            await _audit_cli_command(
                session,
                workspace_id=tenant,
                command=command,
                principal=principal,
                external_ref=key,
                result=result,
            )
    if result.after_commit is not None:
        # The unit of work has committed (a failed commit raised above): the
        # work runs on no transaction, and replaces the keys it answers.
        result.data.update(
            await result.after_commit.run(
                request.app.state.email, require_engine(request)
            )
        )
    return result


def _refuse_token_write(principal: Principal, workspace_id: str) -> None:
    """The write rule for tokens, decided before the key or body is read: a
    service identity never writes and never addresses another
    workspace; a ``readonly`` person-bound token never writes either. A
    person-bound ``operator`` token proceeds as the person — the membership
    gate inside the port is the authorization, unchanged. The workspace check
    is this route's; the rest is `refuse_token_write`, which the admission
    route shares."""
    if principal.is_service_identity:
        require_own_workspace(principal, workspace_id)
    refuse_token_write(principal)


#: The direct audit row a token's command leaves beside the port's own:
#: the actor GUCs name the person, this row names the token and the command's
#: idempotency reference. Both rows share the transaction's ``now()``, so
#: they pair on (entity, created_at, channel) — the trigger row cannot carry
#: a label, and there is no label GUC.
_CLI_COMMAND_AUDIT = text(
    "INSERT INTO audit_events"
    "  (workspace_id, entity_kind, entity_id, from_state, to_state,"
    "   actor_kind, actor_user_id, channel, detail)"
    " VALUES (CAST(:ws AS uuid), :entity_kind, CAST(:entity_id AS uuid), NULL, NULL,"
    "   current_setting('app.actor_kind'),"
    "   NULLIF(current_setting('app.actor_user_id', true), '')::uuid,"
    "   NULLIF(current_setting('app.channel', true), ''), CAST(:detail AS jsonb))"
)


async def _audit_cli_command(
    session,
    *,
    workspace_id: str,
    command: Command,
    principal: Principal,
    external_ref: str,
    result: CommandResult,
) -> None:
    """Write the `cli_command` row in the command's own transaction — after
    `ingest`, so a replay or a refusal leaves no row (`ingest` raised). The
    entity is the story the PORT acted on (the result names it), never the
    caller's claim: a body may name any uuid, and a row attached to a story
    the command never touched would be a lie the ledger cannot detect."""
    intent_id = result.data.get("intent_id") if isinstance(result.data, dict) else None
    entity_kind, entity_id = "workspace", workspace_id
    if isinstance(intent_id, str):
        try:
            entity_kind, entity_id = "post_intent", str(uuid.UUID(intent_id))
        except ValueError:
            pass
    detail = {
        "v": 1,
        "event": "cli_command",
        "kind": command.kind,
        "token_id": principal.token_id,
        "token_name": principal.token_name,
        "external_ref": external_ref,
    }
    await session.execute(
        _CLI_COMMAND_AUDIT,
        {
            "ws": workspace_id,
            "entity_kind": entity_kind,
            "entity_id": entity_id,
            "detail": json.dumps(detail, separators=(",", ":")),
        },
    )


def _render(result: CommandResult, *, status: Optional[int] = None) -> JSONResponse:
    code = status or (202 if result.outcome == "enqueued" else 200)
    return JSONResponse(
        status_code=code,
        content=jsonable_encoder({"outcome": result.outcome, **result.data}),
    )


# --- tenant-less: the principal's own view -------------------------------


@router.get("/me")
async def me(request: Request, principal: Principal = Depends(require_session)):
    """The user, their identities, and their memberships (through the
    memberships door, `fn_memberships_for_caller`). A user with zero workspaces is the normal first
    state on the greenfield, not an error.

    ``ops`` says whether they are one of the deployment's operators
    (`Settings.is_ops`): the person's own fact, which the site reads to
    show its owner area at all. It opens nothing: every owner route is still
    gated by `require_ops`."""
    engine = require_engine(request)
    async with engine.connect() as conn:
        user = await identity.get_user(conn, user_id=principal.user_id)
        memberships = await workspaces.list_for_user(conn, user_id=principal.user_id)
    if user is None:
        raise principal_mod.not_found()
    return {
        "user": user,
        "workspaces": memberships,
        "ops": settings.is_ops(principal.user_id),
    }


@router.post("/me/telegram/link")
async def telegram_link(
    request: Request, principal: Principal = Depends(require_session)
):
    """The link a signed-in user opens to attach their Telegram identity
    (only from an authenticated session; the row pins the
    user). The bot's `/start` door names that user's account and offers
    Confirm; only the Confirm, pressed by the person the offer was made to in
    their own private chat with the bot, attaches their identity to exactly
    that user. The service half is `identity_link`; this route is its
    web half.

    Tenant-less, like `/me`: an identity belongs to a user, not a workspace.
    One transaction — the state row commits before the link is handed back,
    so a tap can never arrive ahead of the row it consumes. The link is good
    for `STATE_TTL_SECONDS`; a second click mints a fresh one and retires the
    user's earlier live link, leaving one live link per user.
    """
    bot_username = _target_bot_username()
    engine = require_engine(request)
    async with engine.begin() as conn:
        link = await identity_link.issue_link_state(
            conn, user_id=principal.user_id, bot_username=bot_username
        )
    return {"link": link, "expires_in_seconds": STATE_TTL_SECONDS}


@router.delete("/me/telegram")
async def telegram_unlink(
    request: Request, principal: Principal = Depends(require_session)
):
    """The signed-in user removes their own Telegram identity (`fn_identity_unlink`).
    Tenant-less, like the link it reverses. Idempotent: with nothing
    linked the answer is `not_linked`, still 200. The one refusal is
    `last_identity` (409) — the Telegram identity is the account's only one,
    and removing it would leave no way to sign in. Memberships stay; that
    Telegram account's taps and group messages count for nobody until the
    person links again.
    """
    engine = require_engine(request)
    async with engine.begin() as conn:
        outcome = await identity.unlink_telegram(conn, user_id=principal.user_id)
    if outcome == "last_identity":
        raise provisioning.ProvisioningRefused(
            "last_identity", "the account's only identity stays linked"
        )
    return {"outcome": outcome}


@router.get("/me/invitations")
async def my_invitations(
    request: Request, principal: Principal = Depends(require_session)
):
    """The invitations addressed to the signed-in person that they could still
    accept, shown to someone who signed in without the link.
    Tenant-less, like `/me`: they are not yet a member of these workspaces. The
    token stays the only way in: this lists, it never accepts.

    `resend` says whether "Email me the link again" can send here. Without a
    sender or a web origin it can only answer `not_configured`, so the panel
    asks the inviter for the link instead of offering the button."""
    engine = require_engine(request)
    async with engine.connect() as conn:
        listed = await invitations.list_for_invitee(conn, user_id=principal.user_id)
    return {
        "invitations": listed,
        "resend": request.app.state.email is not None and bool(settings.web_app_origin),
    }


@router.post("/me/invitations/{invitation_id}/resend")
async def resend_my_invitation(
    invitation_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    """ "Email me the link again": a fresh link for one of the
    person's invitations, emailed to its address once the rotation commits.
    Answers `delivery`, never the link, and the old link stops working. An
    invitation not addressed to them, no longer pending, or unknown is one
    404, `not_acceptable`."""
    return await invitations.reissue(
        require_engine(request),
        request.app.state.email,
        user_id=principal.user_id,
        invitation_id=str(invitation_id),
        web_app_origin=settings.web_app_origin,
    )


@router.post("/workspaces/{ws}/telegram/bind-link")
async def telegram_group_bind_link(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """The admin's one-shot link that binds a Telegram group to THIS workspace.
    Opens Telegram's group picker; the
    `/start` door does the rest. Admin floor: where a workspace's cards go is
    an admin act. One live link per workspace."""
    bot_username = _target_bot_username()
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        # The link only works for the admin who minted it, proven by their
        # linked Telegram identity — so an admin who has not linked would be
        # sent into a flow that can only refuse. Say so here instead.
        if (
            await identity.identity_for_user(
                session, user_id=principal.user_id, provider=channel_bind.PROVIDER
            )
            is None
        ):
            raise provisioning.ProvisioningRefused(
                "link_telegram_first", "link your own Telegram account first"
            )
        link = await channel_bind.issue_bind_state(
            session,
            user_id=principal.user_id,
            workspace_id=str(ws),
            bot_username=bot_username,
        )
    return {"link": link, "expires_in_seconds": STATE_TTL_SECONDS}


@router.get("/workspaces")
async def list_workspaces(
    request: Request, principal: Principal = Depends(require_session)
):
    engine = require_engine(request)
    async with engine.connect() as conn:
        memberships = await workspaces.list_for_user(conn, user_id=principal.user_id)
    return {"workspaces": memberships}


@router.post("/workspaces", status_code=201)
async def create_workspace(
    request: Request, principal: Principal = Depends(require_session)
):
    """`create_workspace`: workspace + owner membership in ONE transaction.

    The id is pre-assigned HERE and never client-supplied: the unit of work
    needs a tenant to exist at all, and `p_tenant_workspaces` keys on the
    row's own id, so the claim must precede the insert.
    """
    workspace_id = str(uuid.uuid4())
    result = await _dispatch(
        request,
        principal,
        tenant=workspace_id,
        kind="create_workspace",
        workspace_id=None,
        extra={"workspace_id": workspace_id},
    )
    return _render(result, status=201)


# --- workspace-scoped reads ---------------------------------------------


@router.get("/workspaces/{ws}")
async def get_workspace(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    async with principal_mod.member_session(request, str(ws), principal) as session:
        row = await workspaces.get_workspace(session, workspace_id=str(ws))
    if row is None:
        raise principal_mod.not_found()
    return row


@router.get("/workspaces/{ws}/members")
async def list_members(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    return await _collection(request, ws, principal, workspaces.list_members, "members")


@router.get("/workspaces/{ws}/accounts")
async def list_accounts(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    return await _collection(
        request, ws, principal, workspaces.list_accounts, "accounts"
    )


@router.get("/workspaces/{ws}/sources")
async def list_sources(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    return await _collection(request, ws, principal, workspaces.list_sources, "sources")


@router.get("/workspaces/{ws}/sources/{source}/policy")
async def get_source_policy(
    ws: uuid.UUID,
    source: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    async with principal_mod.member_session(request, str(ws), principal) as session:
        return await source_policy.get_policy(
            session,
            workspace_id=str(ws),
            source_id=str(source),
            capability=getattr(request.app.state, "past_posts_capability", None),
        )


@router.put("/workspaces/{ws}/sources/{source}/policy")
async def put_source_policy(
    ws: uuid.UUID,
    source: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    # The body is read before the unit of work opens, so a client that is slow to
    # send it holds no pooled connection while it does (`put_category_mix`'s rule).
    try:
        body = await principal_mod.json_object(request)
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        raise source_policy.PolicyRefused("invalid_source_policy") from exc
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        return await source_policy.put_policy(
            session,
            workspace_id=str(ws),
            source_id=str(source),
            body=body,
            capability=getattr(request.app.state, "past_posts_capability", None),
        )


@router.get("/workspaces/{ws}/bindings")
async def list_bindings(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    return await _collection(
        request, ws, principal, workspaces.list_bindings, "bindings"
    )


@router.delete("/workspaces/{ws}/bindings/{binding_id}")
async def remove_binding(
    ws: uuid.UUID,
    binding_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    """Remove a Telegram group from the workspace — a REVOKE,
    never a delete (`bindings.revoke_for_workspace`): the row is kept, the
    cards still queued for it are superseded, and a fresh bind link brings the
    group back. Cards already posted stay in the group, and the bot is not
    made to leave it. Admin floor, like binding one."""
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        revoked = await bindings.revoke_for_workspace(
            session, workspace_id=str(ws), binding_id=str(binding_id)
        )
    if not revoked:
        raise principal_mod.not_found()
    return {"binding_id": str(binding_id), "state": "revoked"}


@router.get("/workspaces/{ws}/invitations")
async def list_invitations(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """The pending invitations, each with its invitee's address, so minting's
    floor (`commands.ROLE_FLOOR["invite_member"]`), and whether another can be
    sent now (`invitations.inviting_open`)."""
    async with principal_mod.floor_session(
        request, str(ws), principal, commands.ROLE_FLOOR["invite_member"]
    ) as session:
        items = await workspaces.list_invitations(session, workspace_id=str(ws))
        inviting_open = await invitations.inviting_open(session)
    return {"invitations": items, "inviting_open": inviting_open}


def _states(state: Optional[str]) -> list[str]:
    """``?state=a,b,c`` → the closed set's members, or a 422 naming the typo."""
    if not state:
        return []
    wanted = [s.strip() for s in state.split(",") if s.strip()]
    unknown = [s for s in wanted if s not in workspaces.INTENT_STATES]
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"unknown intent state(s): {unknown}"
        )
    return wanted


#: The widest local-date range a read takes.
RANGE_MAX_DAYS = vocabulary.RANGE_MAX_DAYS

#: The most intents one day of `GET …/intents/days` carries.
PER_DAY_MAX = 10


def _check_date_range(from_: Optional[date], to: Optional[date]) -> None:
    """``?from=&to=``, the workspace's local days ``[from, to)``: both or
    neither, ``to`` after ``from``, at most :data:`RANGE_MAX_DAYS` apart."""
    if (from_ is None) != (to is None):
        raise HTTPException(status_code=422, detail="from and to come together")
    # A difference, not from + 45 days: that sum overflows near year 9999.
    if from_ is not None and not 0 < (to - from_).days <= RANGE_MAX_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"to must be after from and within {RANGE_MAX_DAYS} days of it",
        )


@router.get("/workspaces/{ws}/intents")
async def list_intents(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(current_principal),
    state: Optional[str] = Query(None),
    origin: Optional[str] = Query(None),
    order: str = Query("asc"),
    limit: int = Query(LIST_LIMIT_DEFAULT, ge=1, le=LIST_LIMIT_MAX),
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = Query(None),
    account: Optional[uuid.UUID] = Query(None),
):
    """The ledger read model — reading pending approvals from the ledger
    is ``?state=awaiting_approval``; a history tab is
    ``?state=posted,skipped,rejected`` (one call, several states); what is
    coming is ``?origin=planned&state=scheduled``, and the latest misses
    ``?origin=planned&state=expired&order=desc``; one day of the calendar is
    ``?from=2026-10-03&to=2026-10-04``, local days in the workspace's zone; one
    account's stories are ``?account=<id>``. A token reads it too (the CLI's
    ``planned``), as it reads the ops views."""
    states = _states(state)
    if origin is not None and origin not in workspaces.INTENT_ORIGINS:
        raise HTTPException(status_code=422, detail=f"unknown origin: {origin!r}")
    if order not in ("asc", "desc"):
        raise HTTPException(status_code=422, detail=f"order is asc or desc: {order!r}")
    _check_date_range(from_, to)
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await workspaces.list_intents(
            session,
            workspace_id=str(ws),
            states=states,
            origin=origin,
            newest_first=order == "desc",
            limit=limit,
            from_date=from_,
            to_date=to,
            ig_account_id=account and str(account),
        )
    return {"intents": rows, "limit": limit}


@router.get("/workspaces/{ws}/intents/days")
async def intent_days(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    state: Optional[str] = Query(None),
    from_: date = Query(..., alias="from"),
    to: date = Query(...),
    per_day: int = Query(3, ge=1, le=PER_DAY_MAX),
    account: Optional[uuid.UUID] = Query(None),
):
    """The calendar's month: for each local day in ``[from, to)`` that
    holds an intent in ``state``, how many it holds and its ``per_day`` newest
    — ``?state=posted&from=2026-09-29&to=2026-11-02``. ``state`` is required: a
    count of every state at once is not a question the calendar asks.
    ``account`` counts and names one account's stories alone. The web's read
    alone: a token is refused, as on every route outside its allowlist."""
    states = _states(state)
    if not states:
        raise HTTPException(status_code=422, detail="state is required")
    _check_date_range(from_, to)
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        days = await workspaces.intent_days(
            session,
            workspace_id=str(ws),
            states=states,
            from_date=from_,
            to_date=to,
            per_day=per_day,
            ig_account_id=account and str(account),
        )
    return {"days": days, "per_day": per_day}


@router.get("/workspaces/{ws}/media")
async def list_media(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    state: Optional[str] = Query(None),
    never_posted: bool = Query(False),
    limit: int = Query(LIST_LIMIT_DEFAULT, ge=1, le=LIST_LIMIT_MAX),
):
    """The media pool: the workspace's library, whether or not an
    intent exists for an item."""
    if state is not None and state not in workspaces.MEDIA_STATES:
        raise HTTPException(status_code=422, detail=f"unknown media state {state!r}")
    async with principal_mod.member_session(request, str(ws), principal) as session:
        rows = await workspaces.list_media(
            session,
            workspace_id=str(ws),
            state=state,
            never_posted=never_posted,
            limit=limit,
        )
    return {"media": rows, "limit": limit}


LIBRARY_READ_SECONDS = 1.0
LIBRARY_PAGE_MAX = 24
# Clients should submit stored labels verbatim. Labels beyond this query budget
# remain visible and browsable without an exact category filter.
_LIBRARY_CATEGORY_MAX = 4096
_LIBRARY_DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


class LibraryReadTimedOut(StorydumpError):
    """A Library read ran past LIBRARY_READ_SECONDS: load, as a pool wait is,
    which the app answers with a 503 to retry."""


@asynccontextmanager
async def _library_session(request: Request, ws: uuid.UUID, principal: Principal):
    """A member's session for one Library read, within LIBRARY_READ_SECONDS."""
    try:
        async with asyncio.timeout(LIBRARY_READ_SECONDS):
            async with principal_mod.member_session(
                request, str(ws), principal
            ) as session:
                yield session
    except TimeoutError:
        raise LibraryReadTimedOut from None


def _library_cursor_refused() -> provisioning.ProvisioningRefused:
    """The Library can't continue from the cursor it was sent, as one kept from
    another search. The filters still stand. A function, like `not_found`."""
    return provisioning.ProvisioningRefused(
        "invalid_library_cursor", "start again without this cursor"
    )


@router.get("/workspaces/{ws}/library")
async def library_page(
    ws: uuid.UUID,
    request: Request,
    response: Response,
    principal: Principal = Depends(require_session),
    provider: Optional[Literal["gdrive", "instagram_past_posts"]] = Query(None),
    source: Optional[uuid.UUID] = Query(None),
    kind: Optional[Literal["image", "video"]] = Query(None),
    category: Optional[str] = Query(
        None,
        min_length=1,
        max_length=_LIBRARY_CATEGORY_MAX,
        description="Exact stored label, up to 4096 Unicode code points, without truncation.",
    ),
    date_mode: Optional[Literal["original", "added", "unknown"]] = Query(
        None, alias="date"
    ),
    from_: Optional[str] = Query(None, alias="from", pattern=_LIBRARY_DATE_PATTERN),
    to: Optional[str] = Query(None, pattern=_LIBRARY_DATE_PATTERN),
    use: Optional[
        Literal["workspace_unused", "workspace_used", "workspace_rejected"]
    ] = Query(None),
    usable_on: Optional[uuid.UUID] = Query(
        None,
        description="An account. Lists only what can be scheduled on it now, each item with its"
        " answer in `eligibility`. One no story can be planned onto is not found.",
    ),
    limit: int = Query(LIBRARY_PAGE_MAX, ge=1, le=LIBRARY_PAGE_MAX),
    cursors: Optional[list[str]] = Query(
        None,
        alias="cursor",
        description="One opaque Library cursor. A rejected cursor requires a reset.",
    ),
):
    """Search available, indexed media with session membership and keyset paging."""
    # Bind every occurrence. A scalar would silently accept the last of two.
    cursor = None
    if cursors is not None:
        if (
            len(cursors) != 1
            or not 1 <= len(cursors[0]) <= workspaces.LIBRARY_CURSOR_MAX
        ):
            raise _library_cursor_refused()
        cursor = cursors[0]
    # An empty category is invalid. Whitespace in a stored category remains
    # significant, so preserve the original string for matching and cursor scope.
    if category is not None and (not category.strip() or "\x00" in category):
        raise HTTPException(status_code=422, detail="invalid category")
    try:
        start = date.fromisoformat(from_) if from_ is not None else None
        end = date.fromisoformat(to) if to is not None else None
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid library date") from None
    if (start is not None or end is not None) and date_mode not in (
        "original",
        "added",
    ):
        raise HTTPException(
            status_code=422, detail="library date bounds require original or added"
        )
    if start is not None and end is not None and start >= end:
        raise HTTPException(status_code=422, detail="invalid library date range")

    try:
        async with _library_session(request, ws, principal) as session:
            page = await workspaces.library_page(
                session,
                workspace_id=str(ws),
                provider=provider,
                source=source,
                kind=kind,
                category=category,
                date_mode=date_mode,
                from_date=start,
                to_date=end,
                use=use,
                usable_on=usable_on,
                limit=limit,
                cursor=cursor,
            )
    except workspaces.InvalidLibraryCursor:
        raise _library_cursor_refused() from None
    if page is None:
        raise principal_mod.not_found()
    response.headers["Cache-Control"] = "private, no-store"
    return page


@router.get("/workspaces/{ws}/library/options")
async def library_options(
    ws: uuid.UUID,
    request: Request,
    response: Response,
    principal: Principal = Depends(require_session),
):
    """Library picker choices, each source with how far it has been read."""
    async with _library_session(request, ws, principal) as session:
        options = await workspaces.library_options(session, workspace_id=str(ws))
    response.headers["Cache-Control"] = "private, no-store"
    return options


@router.get("/workspaces/{ws}/library/eligibility")
async def get_library_eligibility(
    ws: uuid.UUID,
    request: Request,
    response: Response,
    principal: Principal = Depends(require_session),
    account: uuid.UUID = Query(...),
    items: list[uuid.UUID] = Query(
        ..., alias="item", min_length=1, max_length=LIBRARY_PAGE_MAX
    ),
):
    """Whether each of a page's items can be scheduled on the account now, as the
    schedule command would answer, and what is recorded of its use there
    (`library_eligibility.for_account`). An account no story can be planned onto is
    the 404 an unknown one gets."""
    async with _library_session(request, ws, principal) as session:
        answers = await library_eligibility.for_account(
            session,
            workspace_id=str(ws),
            ig_account_id=str(account),
            media_item_ids=[str(item) for item in items],
        )
    if answers is None:
        raise principal_mod.not_found()
    response.headers["Cache-Control"] = "private, no-store"
    return {"items": answers}


@router.get("/workspaces/{ws}/media/{media_id}")
async def get_media(
    ws: uuid.UUID,
    media_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    async with principal_mod.member_session(request, str(ws), principal) as session:
        row = await workspaces.get_media(
            session, workspace_id=str(ws), media_id=str(media_id)
        )
    if row is None:
        raise principal_mod.not_found()
    return row


#: How long a browser may keep a thumbnail. The page's URL for it carries the
#: row's `thumbnail_version`, which names one picture for the row's life, so it
#: may be kept long; `private` keeps it out of every shared cache.
THUMBNAIL_CACHE_CONTROL = "private, max-age=2592000"

#: A past-posts item's picture is looked up fresh under the source's admission
#: for every request, so nothing keeps it: no shared cache, not the browser,
#: and no revalidation, so never a 304 — not even for its 404, which a later
#: explicit retry must be able to replace.
PAST_POSTS_THUMBNAIL_CACHE_CONTROL = "private, no-store, max-age=0"


@router.get("/workspaces/{ws}/media/{media_id}/thumbnail")
async def get_media_thumbnail(
    ws: uuid.UUID,
    media_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    v: Optional[str] = Query(None),
):
    """A media item's thumbnail, behind the member gate the media reads use;
    the session closes before any provider is called. No picture, for
    whatever reason, is the 404 an unknown item gets, and the page draws its
    placeholder.

    By the item's provider: a Drive item's is fetched here under the
    workspace's grant, through the row's stored link
    (`GoogleDriveAdapter.fetch_thumbnail`), and ``v`` plays no part. An
    past-posts item's is an explicit preview (`past_posts_preview`), through the
    port a trusted composition root injects (`app.state.past_posts_preview`;
    absent by default), and only for ``v``, the row's `thumbnail_version`,
    while it is the current pair."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        row = await workspaces.thumbnail_link(
            session, workspace_id=str(ws), media_id=str(media_id)
        )
    if row is not None and row["provider"] == instagram_past_posts_adapter.PROVIDER:
        return await _past_posts_thumbnail(request, str(ws), str(media_id), v)
    if row is None or not row["thumbnail_url"]:
        raise principal_mod.not_found()
    async with _drive_read():
        thumbnail = await _drive_adapter(request).fetch_thumbnail(
            source_id=str(row["source_id"]),
            workspace_id=str(ws),
            file_ref=row["provider_file_ref"],
            link=row["thumbnail_url"],
        )
    if thumbnail is None:
        raise principal_mod.not_found()
    return Response(
        content=thumbnail.content,
        media_type=thumbnail.content_type,
        headers={"Cache-Control": THUMBNAIL_CACHE_CONTROL},
    )


async def _past_posts_thumbnail(
    request: Request, ws: str, media_id: str, version: Optional[str]
) -> Response:
    """A past-posts item's preview, or the placeholder's 404: without the
    injected port or a version, before any provider is asked. Either answer
    is no-store and carries no validator, so it is never a 304, and nothing
    upstream — a URL, a host — reaches the body or a header."""
    headers = {"Cache-Control": PAST_POSTS_THUMBNAIL_CACHE_CONTROL}
    preview = getattr(request.app.state, "past_posts_preview", None)
    content = None
    if preview is not None and version:
        content = await preview.preview(
            engine=require_engine(request),
            workspace_id=ws,
            media_id=media_id,
            version=version,
        )
    if content is None:
        raise principal_mod.not_found(headers)
    return Response(content=content, media_type="image/jpeg", headers=headers)


@router.get("/workspaces/{ws}/stats")
async def get_stats(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    account: Optional[uuid.UUID] = Query(None),
):
    """Server-side aggregates. A bounded list cannot answer an
    aggregate question, so these are counted where the rows are. With
    ``account`` the figures about stories are that account's
    (`workspaces.stats`)."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        return await workspaces.stats(
            session, workspace_id=str(ws), ig_account_id=account and str(account)
        )


@router.get("/workspaces/{ws}/runway")
async def get_runway(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Days of content left per account: the eligible files over the
    posts per day they are spent at, counted by the planner's own rule. An
    account is marked low at the worker's own level, so the card marks the
    accounts the notice is about."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        return await content_runway.runway(
            session,
            workspace_id=str(ws),
            below_days=WorkerConfig().low_runway_days,
        )


@router.get("/workspaces/{ws}/upcoming")
async def get_upcoming(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    from_: date = Query(..., alias="from"),
    to: date = Query(...),
):
    """What is coming on the calendar: for the workspace's local days
    ``[from, to)``, the planned stories still scheduled, the slots the cadence
    will open, and each repeating series' later occurrences,
    ``?from=2026-10-26&to=2026-12-07``. A predicted slot is projected with the
    clock's own function and says ``kind: predicted``, and a later occurrence
    with the series' own (``kind: repeat``), never a state
    (`upcoming.upcoming`). ``to`` is after ``from`` and at most
    :data:`RANGE_MAX_DAYS` days from it. Each list says when it was cut at its
    limit, and a cut list is whole up to its last row's day. The web's read
    alone."""
    _check_date_range(from_, to)
    async with principal_mod.member_session(request, str(ws), principal) as session:
        coming = await upcoming.upcoming(
            session, workspace_id=str(ws), from_date=from_, to_date=to
        )
    return {"from": from_, "to": to, **coming}


@router.get("/workspaces/{ws}/intents/{intent_id}")
async def get_intent(
    ws: uuid.UUID,
    intent_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    async with principal_mod.member_session(request, str(ws), principal) as session:
        row = await workspaces.get_intent(
            session, workspace_id=str(ws), intent_id=str(intent_id)
        )
    if row is None:
        raise principal_mod.not_found()
    return row


# --- provisioning: a destination and a source ---
#
# RESOURCE-shaped and NOT `POST …/commands/{command}`, because the vocabulary
# is closed — `commands.VOCABULARY` has no name for either of these
# (`connect_account` there is the Drive SOURCE's grant). The Instagram grant
# is the resource routes below: per workspace to ADD a destination by
# connecting, per destination to connect or reconnect one that already
# exists. See `provisioning`'s docstring for why only the destination is on
# the path to a closed loop.
#
# Admin floor on both. A member may look at the accounts and sources
# a workspace posts to and from; deciding what they are is an admin act.


@router.post("/workspaces/{ws}/accounts", status_code=201)
async def create_account(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Add a destination — the Instagram handle this workspace schedules for.

    No credential and no Meta call: `ig_accounts` needs only `workspace_id` and
    `provider_account_ref`, and a workspace with `api_publishing_enabled` false
    (the default) publishes through a human rather than through the API.

    **A handle only.** A destination's real Instagram account id is
    written only by connecting the account: `connect_workspace_account` below
    (``POST …/accounts/connect``, the route the web uses) and its callback.
    The CLI does not call this route. It is the API's typed path, for a
    destination deliberately parked without a login: ``{"handle": "..."}``,
    from which `create_destination` derives a provisional ``manual:<handle>``
    reference. A body carrying ``provider_account_ref`` is refused as
    `account_ref_requires_connect`, with or without a handle beside it, and
    nothing is written; a body with no handle is refused as
    `account_ref_required`.

    Creating a destination SCHEDULES it: the posting cursor is seeded so the
    clock can see the row at all (`provisioning.create_destination` explains
    why nothing else ever seeds it). What that starts is intents awaiting
    approval, not posts. Pass ``{"schedule": false}`` for a parked destination.

    Idempotent on the handle: adding one that is already a destination returns
    the existing row with ``created: false`` rather than a second schedule
    against one real feed.
    """
    body = await principal_mod.json_object(request)
    schedule = body.get("schedule", True)
    if not isinstance(schedule, bool):
        raise HTTPException(status_code=400, detail="schedule must be a boolean")
    # The handle passes through RAW. Coercing a blank handle to None here would
    # be this route holding a second copy of "what counts as a handle" — the
    # thing the sibling `sources` route's comment forbids — and the copy already
    # disagreed: `{"handle": " "}` answered `account_ref_required` while
    # `{"handle": "@"}` answered `handle_required`, one user error with two
    # reasons. `provisioning` owns presence for both columns.
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        if body.get("provider_account_ref") is not None:
            raise provisioning.ProvisioningRefused(
                "account_ref_requires_connect", "send a handle, or connect the account"
            )
        account_id, created = await provisioning.create_destination(
            session,
            workspace_id=str(ws),
            provider_account_ref=None,
            handle=body.get("handle"),
            schedule=schedule,
        )
    return JSONResponse(
        status_code=201 if created else 200,
        content={"account_id": account_id, "created": created, "scheduled": schedule},
    )


@router.post("/workspaces/{ws}/sources", status_code=201)
async def create_source(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Pick a Drive folder UNDER the workspace's grant.

    `ck_sources_provider` allows `gdrive` and `instagram_past_posts`, and
    `media_items.source_id` is NOT NULL, so every media item hangs off a
    source; this route writes a Drive source. The folder
    is a resource, idempotent under an advisory lock — see
    `provisioning.get_or_create_media_source` — and, since the grant is the
    workspace's, refused by name when there is no usable grant to read it
    with (`drive_not_connected` when the workspace never connected,
    `drive_reconnect_needed` when its grant is expired or revoked, both 409):
    a folder nobody can list is not a source, it is a promise. And only by the
    person who granted it (`drive_not_yours`, 403;
    `oauth_credentials.granted_by_user_id`): a pick reads that person's Drive
    and adds a folder from it, so it is the folder browser's rule, re-pick and
    revival included. With a grant the row is ARMED for its first sync in this
    transaction (`media_sync.rearm_after_connect`), which also revives a
    folder that was removed and picked again.
    """
    body = await principal_mod.json_object(request)
    name = body.get("root_name")
    folder_name = body.get("folder_name")
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        grant = await workspaces.drive_status(session, workspace_id=str(ws))
        _require_drive_grant(grant)
        if not await workspaces.may_browse_drive(
            session, workspace_id=str(ws), user_id=principal.user_id
        ):
            raise _drive_not_yours()
        sources = await workspaces.list_sources(session, workspace_id=str(ws))
    # Connected folders are DISJOINT: a folder
    # inside a connected one is already synced by its parent, and a folder
    # that contains one would make two sources share rows and freeze
    # attribution to whichever listed first. The chains are
    # read through the grant OUTSIDE the unit of work, like the folder
    # browser's read; a re-pick of the same folder asks nothing. Only active
    # sources take part: a removed folder blocks nothing.
    ref = provisioning.folder_ref_from(body.get("folder_ref"))
    folder_name = folder_name.strip() if isinstance(folder_name, str) else ""
    adapter = _drive_adapter(request)

    async def ancestors_of(folder_ref: str) -> list[str]:
        try:
            return await adapter.folder_ancestors(
                workspace_id=str(ws), folder_ref=folder_ref
            )
        except media_sync.DriveSourceGone:
            if folder_ref == ref:
                raise  # the candidate itself is gone: refused as such below
            # A connected folder that is gone in Drive (its sync sits in
            # `error`) contains nothing and must not fail an unrelated pick.
            return []

    async with _drive_read():
        await provisioning.refuse_nested_pick(
            sources=sources,
            ref=ref,
            label=folder_name or ref,
            ancestors_of=ancestors_of,
        )
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        # The check above ran outside this unit of work: under the workspace's
        # sources lock, a changed set of connected folders is refused
        # (`sources_changed`, 409) and the person retries. The browse check
        # is asked again for the same reason: a reconnect in between makes
        # someone else the granter, and this pick read their Drive.
        if not await workspaces.may_browse_drive(
            session, workspace_id=str(ws), user_id=principal.user_id
        ):
            raise _drive_not_yours()
        await provisioning.assert_sources_unchanged(
            session, workspace_id=str(ws), expected=provisioning.connected_refs(sources)
        )
        landed = await category_mix.connect_drive(
            session,
            workspace_id=str(ws),
            body={
                **body,
                "root_name": name if isinstance(name, str) and name.strip() else None,
                "folder_name": folder_name or None,
            },
        )
    return JSONResponse(status_code=201 if landed["created"] else 200, content=landed)


@router.delete("/workspaces/{ws}/sources/{source_id}")
async def remove_source(
    ws: uuid.UUID,
    source_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    """Remove a source from the workspace's mix. A Drive folder is PAUSED, never
    deleted (`provisioning.pause_media_source`): the media and its history stay,
    and picking the folder again revives it. An Instagram past-posts source is retired
    (`source_membership.retire_past_posts`): every use stops and its origin
    assignment retires, while the origin account, its credential and the
    source's history stay. Admin floor, like adding one."""
    body = (
        await principal_mod.json_object(request)
        if request.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        result = await category_mix.remove_drive(
            session, workspace_id=str(ws), source_id=str(source_id), body=body
        )
    if result is None:
        raise principal_mod.not_found()
    return result


@router.get("/workspaces/{ws}/category-mix")
async def get_category_mix(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """The workspace's posting mix, as `category_mix.resource` answers it and
    the Settings card renders it: the protocol-1 card, whose `rows` are keyed
    on the CONNECTED FOLDER — every connected folder with its label, media
    count, current ratio (null = automatic, 0 = Off) and the share of posts it
    gets — or protocol 2's sources, destinations and guidance. Member floor:
    it explains what will post."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        view = await category_mix.resource(
            session,
            workspace_id=str(ws),
            destination_projection=getattr(
                request.app.state, "mix_destination_projection", None
            ),
        )
    return view


def _mix_response(rows: list[dict]) -> dict:
    # The `{"rows":...}` envelope; no route returns it.
    return {"rows": rows}


@router.put("/workspaces/{ws}/category-mix")
async def put_category_mix(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Replace the workspace's posting mix (the
    connected folder is the group — announcements 70 / behind-the-scenes 30
    as two connected folders). A resource, not a command word. Admin
    floor. Body ``{"rows": [{"source_id", "ratio"}, …]}`` — ratios above 0
    summing to one, 0 = Off, an empty list makes every folder automatic.
    Refused by name (400, ``reason = invalid_mix_<reason>``) before anything is
    written; answers with the GET's shape."""
    body = await principal_mod.json_object(request)
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        # `MixInvalid` is answered by the app's handler as 400 with
        # `reason = invalid_mix_<reason>` — the shape the web reads.
        if body.get("protocol_version") == 2:
            return await category_mix.mutate(
                session,
                workspace_id=str(ws),
                body=body,
                by_user_id=principal.user_id,
                capability=getattr(request.app.state, "past_posts_capability", None),
                destination_projection=getattr(
                    request.app.state, "mix_destination_projection", None
                ),
            )
        await category_mix.set_mix(
            session,
            workspace_id=str(ws),
            mix=body.get("rows"),
            by_user_id=principal.user_id,
        )
        return await category_mix.resource(
            session,
            workspace_id=str(ws),
            destination_projection=getattr(
                request.app.state, "mix_destination_projection", None
            ),
        )


@router.post("/workspaces/{ws}/category-mix/preview")
async def preview_category_mix(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    body = await principal_mod.json_object(request)
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        return await category_mix.preview(session, workspace_id=str(ws), body=body)


@router.get("/workspaces/{ws}/drive")
async def drive_status(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """The workspace's Google Drive grant — presence and freshness, never a
    token (`workspaces.drive_status`). Member floor: it says whether the
    library can sync, which every member's screens render."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        status = await workspaces.drive_status(session, workspace_id=str(ws))
    return {"drive": status}


@router.post("/workspaces/{ws}/drive/connect")
async def connect_drive(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Start the Drive grant for the WORKSPACE: mint the state the callback
    will consume and hand back where the browser goes ( — one Google
    grant per workspace, folders picked under it).

    An OAuth leg is a browser redirect, which the command port cannot express,
    so it lives here as a resource route at the floor of the command its
    purpose stands for (`commands.connect_floor`), and the executor stays the
    thin chat-side door. The state pins the workspace as its own
    `reconnect_target`: `connect` for a workspace that has never held a grant
    and `reconnect` after that, so a stale state is retired by the next one
    (last issued wins, per workspace), and carries the PKCE verifier.
    """
    client_id, _, redirect_uri = google_client.configured(
        google_client.DRIVE_CALLBACK_PATH
    )
    async with principal_mod.connect_session(request, str(ws), principal) as session:
        purpose = await google_drive_oauth.connect_purpose(
            session, workspace_id=str(ws)
        )
        await principal_mod.require_connect_floor(session, str(ws), principal, purpose)
        state, challenge = await google_drive_oauth.issue_connect_state(
            session,
            purpose=purpose,
            user_id=principal.user_id,
            workspace_id=str(ws),
        )
    return {
        "authorization_url": google_drive_oauth.authorization_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=challenge,
        )
    }


@asynccontextmanager
async def _drive_read():
    """A provider read outside the unit of work, its refusals named the one
    way every Drive route names them: `drive_grant_refused` (409) when Google
    refused a grant the projection thought live, `drive_unavailable` (503)
    when Google gave no usable answer, `drive_refused` (502) for a terminal
    answer or a folder that is gone."""
    try:
        yield
    except media_sync.DriveCredentialDead as exc:
        raise provisioning.ProvisioningRefused(
            "drive_grant_refused", "reconnect Google Drive first"
        ) from exc
    except (DriveRetryableError, DriveLostResponse) as exc:
        raise provisioning.ProvisioningRefused(
            "drive_unavailable", "Google gave no usable answer"
        ) from exc
    except (DriveTerminalError, media_sync.DriveSourceGone) as exc:
        raise provisioning.ProvisioningRefused(
            "drive_refused", "Google refused the read, or the folder is gone"
        ) from exc


def _drive_adapter(request: Request):
    """The Drive transport for the folder browser, reading tokens through the
    same door the worker does (`drive_credentials`). Built per request: the
    adapter is a per-call client with no lifecycle to manage."""
    return google_drive_adapter.GoogleDriveAdapter(
        token_provider=drive_credentials.provider_from_engine(require_engine(request))
    )


def _require_drive_grant(grant: dict) -> None:
    """The folder browser's and the pick's check of the workspace's grant, by
    its projected status (`workspaces.drive_status`)."""
    if grant["status"] == "none":
        raise provisioning.ProvisioningRefused(
            "drive_not_connected", "connect Google Drive first"
        )
    if grant["status"] != "active":
        raise provisioning.ProvisioningRefused(
            "drive_reconnect_needed", "reconnect Google Drive first"
        )


def _drive_not_yours() -> provisioning.ProvisioningRefused:
    """The folder browser's and the pick's refusal of an admin who is not the
    granter (`oauth_credentials.granted_by_user_id`): the grant is the workspace's, the Drive it reads
    is a person's. A `ProvisioningRefused`, not an `HTTPException`, because
    that refusal carries its `reason` to the web (`app._reason_detail`), whose
    picker then says who can browse instead. A function, like `not_found`."""
    return provisioning.ProvisioningRefused(
        "drive_not_yours", "only the person who connected Google Drive browses it"
    )


@router.get("/workspaces/{ws}/drive/folders")
async def list_drive_folders(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    parent: Optional[str] = Query(default=None),
):
    """The folders under `parent` (the Drive root when absent), read through
    the workspace's grant — what the picker shows.

    Admin floor, deliberately above `drive_status`'s: the grant is the
    workspace's, but the tree it lists is a PERSON's Drive, and members have
    no business browsing it — nor does any admin but that person (`oauth_credentials.granted_by_user_id`). The
    provider call sits outside the unit of work (the checkpoint
    discipline every provider door keeps); admission and the status read
    happen first. Refusals by name: `invalid_parent` (400) before any request,
    `drive_not_connected` (409) when the workspace never connected,
    `drive_reconnect_needed` (409) when its grant is expired or revoked,
    `drive_not_yours` (403) to an admin who did not grant it — after the
    status refusals, because a reconnect is every admin's remedy and makes
    them the granter — `drive_grant_refused` (409) when Google refused a
    grant the projection thought live, `drive_unavailable` (503) when Google
    gave no usable answer, `drive_refused` (502) for a terminal answer.
    `SHARED_ROOT` as the parent lists the folders shared to the account.
    """
    async with principal_mod.admin_session(request, str(ws), principal) as session:
        grant = await workspaces.drive_status(session, workspace_id=str(ws))
        mine = await workspaces.may_browse_drive(
            session, workspace_id=str(ws), user_id=principal.user_id
        )
    # Admission first, then the shape check: a non-admin learns nothing about
    # the parent it sent. Then the grant, by its projected status, so "never
    # connected" and "Google now refuses the grant" are different answers
    # the former is `drive_not_connected`, the latter
    # `drive_grant_refused` below, and a grant the projection already knows
    # is dead is `drive_reconnect_needed` before any request.
    if parent is not None and not (
        parent == google_drive_adapter.SHARED_ROOT
        or google_drive_adapter.is_folder_id(parent)
    ):
        raise provisioning.ProvisioningRefused(
            "invalid_parent", "parent is not a Drive folder id"
        )
    _require_drive_grant(grant)
    if not mine:
        raise _drive_not_yours()
    async with _drive_read():
        page = await _drive_adapter(request).list_folders(
            parent=parent, workspace_id=str(ws)
        )
    return {
        "parent": parent or "root",
        "folders": page.folders,
        "truncated": page.truncated,
    }


@router.post("/workspaces/{ws}/accounts/connect")
async def connect_workspace_account(
    ws: uuid.UUID, request: Request, principal: Principal = Depends(require_session)
):
    """Start the Instagram Login grant for an account that is NOT yet a
    destination here — the way a destination is ADDED (connecting is the
    add; the handle comes from Instagram, so nothing is typed and there is
    one source of truth).

    The per-destination route's shape, minus the target: the state pins the
    user and the workspace and no `ig_accounts` row, and the callback adopts
    the row this account already has here or creates a scheduled one from
    the identity Instagram returns (`provisioning.connect_destination`).
    `connect` always — with no row to be credentialed there is no reconnect
    to name, and an untargeted state retires nothing (states with no target
    are independent one-shots) — so its floor is `connect`'s
    (`commands.connect_floor`).

    The optional body carries the history choice (`connect_choice.start_fields`); without one no choice is recorded. It is
    read and parsed before the session opens (`_past_posts_choice`).
    """
    app_id, _, redirect_uri = instagram_client.configured()
    purpose = "connect"
    choice = await _past_posts_choice(request)
    async with principal_mod.floor_session(
        request, str(ws), principal, commands.connect_floor(purpose)
    ) as session:
        return await _instagram_grant(
            session,
            request=request,
            principal=principal,
            ws=ws,
            purpose=purpose,
            reconnect_target=None,
            app_id=app_id,
            redirect_uri=redirect_uri,
            choice=choice,
        )


async def _past_posts_choice(request: Request):
    """The history choice a connect start's body carries, or None for none: the
    body read and `connect_choice.parse_choice`d, refused by name, BEFORE the
    start opens its unit of work. A client that is slow to send its body then
    holds no pooled connection while it does, and a body that cannot be valid
    costs none (`tests/scripts/test_body_before_session_gate.py`)."""
    try:
        body = await principal_mod.json_object(request)
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        raise connect_choice.ConnectChoiceRefused("invalid_past_posts_choice") from exc
    return connect_choice.parse_choice(body)


async def _instagram_grant(
    session,
    *,
    request,
    principal,
    ws,
    purpose,
    reconnect_target,
    app_id,
    redirect_uri,
    choice,
) -> dict:
    """Mint the state and say where the browser goes — the tail both Instagram
    connect routes share. `configured()` stays with the caller so a 503 lands
    before any seam is touched. The state records the history *choice* the
    caller parsed from the body, checked against the mix and refused by name
    before it is issued (`connect_choice.start_fields`); this never reads the
    request's body, which a session must not wait on."""
    past_posts = await connect_choice.start_fields(
        session,
        workspace_id=str(ws),
        choice=choice,
        account_id=reconnect_target,
        purpose=purpose,
        capability=getattr(request.app.state, "past_posts_capability", None),
    )
    state = await issue_state(
        session,
        purpose=purpose,
        provider=ig_login_oauth.PROVIDER,
        user_id=principal.user_id,
        workspace_id=str(ws),
        reconnect_target=reconnect_target,
        **past_posts,
    )
    return {
        "authorization_url": ig_login_oauth.authorization_url(
            state, redirect_uri=redirect_uri, client_id=app_id
        )
    }


@router.get("/workspaces/{ws}/accounts/connect-preview")
async def connect_preview(
    ws: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
    account_id: Optional[uuid.UUID] = Query(default=None),
):
    """What a connect start would do to the history choice and the mix
    the entry it is, whether Use my past posts is a choice, its
    default or the saved setting a reconnect keeps, the revision a choice is
    checked against, and the equal shares an On choice would leave
    (`connect_choice.preview`). Writes nothing.

    At the floor of the start it previews: the header Add's without an
    account, the row start's with one, whose account answers 404 when it is
    not this workspace's — the `connect_account` route's checks, in its
    order."""
    async with principal_mod.connect_session(request, str(ws), principal) as session:
        purpose = "connect"
        if account_id is not None:
            purpose = await ig_login_oauth.connect_purpose(
                session, workspace_id=str(ws), ig_account_id=str(account_id)
            )
            if purpose is None:
                raise principal_mod.not_found()
        await principal_mod.require_connect_floor(session, str(ws), principal, purpose)
        return await connect_choice.preview(
            session,
            workspace_id=str(ws),
            account_id=None if account_id is None else str(account_id),
            purpose=purpose,
            capability=getattr(request.app.state, "past_posts_capability", None),
        )


@router.post("/workspaces/{ws}/accounts/{account_id}/connect")
async def connect_account(
    ws: uuid.UUID,
    account_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    """Start the Instagram Login grant for ONE destination: mint the state the
    callback will consume, then return the browser's redirect URL, just as the
    Drive connect route does.

    An OAuth leg is a browser redirect, which the command port cannot express,
    so it lives here as a resource route at the floor of the command its
    purpose stands for (`commands.connect_floor`). Per-DESTINATION: the state
    pins the `ig_accounts` row in `reconnect_target`, `connect` for a row that
    has never been credentialed and `reconnect` after that, so a stale
    reconnect state is retired by the next one (last issued wins). The
    callback attaches the credential to THIS row and flips its provisional
    `manual:<handle>` reference to the real Meta id.

    The optional body carries the history choice of a first connect; a
    reconnect keeps its saved setting and carries none
    (`connect_choice.start_fields`). It is read and parsed before the session
    opens (`_past_posts_choice`).
    """
    app_id, _, redirect_uri = instagram_client.configured()
    choice = await _past_posts_choice(request)
    async with principal_mod.connect_session(request, str(ws), principal) as session:
        purpose = await ig_login_oauth.connect_purpose(
            session, workspace_id=str(ws), ig_account_id=str(account_id)
        )
        if purpose is None:
            raise principal_mod.not_found()
        await principal_mod.require_connect_floor(session, str(ws), principal, purpose)
        return await _instagram_grant(
            session,
            request=request,
            principal=principal,
            ws=ws,
            purpose=purpose,
            reconnect_target=str(account_id),
            app_id=app_id,
            redirect_uri=redirect_uri,
            choice=choice,
        )


@router.get("/workspaces/{ws}/connection-results/{result_id}")
async def get_connection_result(
    ws: uuid.UUID,
    result_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_session),
):
    """What one Instagram connect's callback applied — read by
    the person who started it, in the session that came back from Instagram,
    for fifteen minutes (`connect_choice.result`). Member floor; anyone else,
    any other session and an expired result read the house 404. Carries the
    mix's current revision beside the one the result recorded."""
    async with principal_mod.member_session(request, str(ws), principal) as session:
        found = await connect_choice.result(
            session,
            workspace_id=str(ws),
            result_id=str(result_id),
            user_id=principal.user_id,
            session_id=principal.session_id,
        )
    if found is None:
        raise principal_mod.not_found()
    return found


# --- commands -----------------------------------------------------------


@router.post("/workspaces/{ws}/commands/{command}")
async def run_command(
    ws: uuid.UUID,
    command: str,
    request: Request,
    principal: Principal = Depends(current_principal),
):
    if command == "create_workspace":
        # Adapter-local: this command has its own URL, and that is the one
        # fact the port cannot know. Everything else is the port's order.
        raise HTTPException(status_code=404, detail=f"unknown command {command!r}")
    result = await _dispatch(
        request, principal, tenant=str(ws), kind=command, workspace_id=str(ws)
    )
    return _render(result)


# --- invitations: user-scoped by token ----------------------------------


@router.get("/invitations/{token}")
async def invitation_for_link(
    token: str, request: Request, principal: Principal = Depends(require_session)
):
    """What the join page says to the person a link's invitation is addressed
    to: its workspace, role, expiry and inviter. `null` with 200 for every other
    link and person. Tenant-less, like `/me/invitations`."""
    engine = require_engine(request)
    async with engine.connect() as conn:
        found = await invitations.for_link(conn, token=token, user_id=principal.user_id)
    return {"invitation": found}


@router.post("/invitations/{token}/accept")
async def accept_invitation(
    token: str, request: Request, principal: Principal = Depends(require_session)
):
    """Possession of the one-shot token accepts; the door resolves the
    workspace itself, so this runs tenant-less (`invitations.accept`)."""
    engine = require_engine(request)
    async with engine.begin() as conn:
        return await invitations.accept(
            conn, token=token, user_id=principal.user_id, channel=CHANNEL
        )

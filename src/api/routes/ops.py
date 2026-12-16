"""The `/ops` read views and the designated operator intake control.

Every route opens the tenant's unit of work under the principal — a member
through the one gate, a service identity for its own workspace and no
membership to gate on — calls one view from `ops_views`, and answers the
`vocabulary.envelope`. The routes are admitted to tokens (`TOKEN_ROUTES`). The
reads are bounded: `floating` by a clamped limit, `waitlist` by its service's
`LIST_LIMIT`, the others by a window. `posture` (the catalogs and the
runner's ledger), `health` (the API's own operating details) and `waitlist`
(the waitlist and the admissions made off it, #1723) are not tenant data,
open no tenant, and answer the people `OPS_USER_IDS` names alone. `health`
alone answers bare, not in the envelope: it is the payload public `/health`
carried, and `storydump health` judges it as such (pinned in
`test_ops_routes.py`). Admitting someone is a write, so it is not here: it is
`POST /admissions` (`routes/admissions.py`). Enrollment policy can be changed
only by designated operators.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Optional

from asyncpg.exceptions import (
    CannotConnectNowError,
    PostgresConnectionError,
    TooManyConnectionsError,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from sqlalchemy.exc import DBAPIError, DisconnectionError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from src.api.principal import (
    Principal,
    current_principal,
    require_engine,
    require_ops,
    refuse_token_write,
)
from src.api import principal as principal_mod
from src.api.routes import health
from src.services.target import enrollment, ops_views, signup_admissions, vocabulary
from src.services.target._dbapi import driver_error_is

router = APIRouter(tags=["ops"])


def parse_since(value: str, *, now: Optional[dt.datetime] = None) -> dt.datetime:
    """The vocabulary's one window grammar (`vocabulary.window_start`): a
    span back from now or an ISO-8601 timestamp, at most 30 days, never in
    the future. ``ValueError`` names what was wrong — the route answers 422
    rather than guessing a window."""
    return vocabulary.window_start(value, now or dt.datetime.now(dt.timezone.utc))


def _window(since: Optional[str]) -> dt.datetime:
    try:
        return parse_since(since or vocabulary.DEFAULT_WINDOW)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _envelope(kind: str, ws: uuid.UUID, rows: list[dict[str, Any]]) -> Any:
    return jsonable_encoder(
        vocabulary.envelope(kind, {"workspace_id": str(ws), "rows": rows})
    )


@router.get("/ops/workspaces/{ws}/story/{intent_id}")
async def story(
    ws: uuid.UUID,
    intent_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(current_principal),
):
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.story(
            session, workspace_id=str(ws), intent_id=str(intent_id)
        )
    return _envelope("story", ws, rows)


@router.get("/ops/workspaces/{ws}/cards/{intent_id}")
async def cards(
    ws: uuid.UUID,
    intent_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(current_principal),
):
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.cards(
            session, workspace_id=str(ws), intent_id=str(intent_id)
        )
    return _envelope("cards", ws, rows)


@router.get("/ops/workspaces/{ws}/floating")
async def floating(
    ws: uuid.UUID,
    request: Request,
    limit: int = Query(ops_views.FLOATING_LIMIT, ge=1, le=ops_views.FLOATING_LIMIT_MAX),
    principal: Principal = Depends(current_principal),
):
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.floating(session, workspace_id=str(ws), limit=limit)
    return _envelope("floating", ws, rows)


@router.get("/ops/workspaces/{ws}/account/{key}")
async def account(
    ws: uuid.UUID,
    key: str,
    request: Request,
    principal: Principal = Depends(current_principal),
):
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.account(session, workspace_id=str(ws), key=key)
    return _envelope("account", ws, rows)


@router.get("/ops/workspaces/{ws}/jobs")
async def jobs(
    ws: uuid.UUID,
    request: Request,
    since: Optional[str] = Query(None),
    principal: Principal = Depends(current_principal),
):
    window = _window(since)
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.jobs(session, workspace_id=str(ws), since=window)
    return _envelope("jobs", ws, rows)


@router.get("/ops/workspaces/{ws}/outbox")
async def outbox(
    ws: uuid.UUID,
    request: Request,
    since: Optional[str] = Query(None),
    principal: Principal = Depends(current_principal),
):
    window = _window(since)
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.outbox(session, workspace_id=str(ws), since=window)
    return _envelope("outbox", ws, rows)


@router.get("/ops/workspaces/{ws}/burst")
async def burst(
    ws: uuid.UUID,
    request: Request,
    since: Optional[str] = Query(None),
    principal: Principal = Depends(current_principal),
):
    window = _window(since)
    async with principal_mod.reader_session(request, str(ws), principal) as session:
        rows = await ops_views.burst(session, workspace_id=str(ws), since=window)
    return _envelope("burst", ws, rows)


@router.get("/ops/posture")
async def posture(request: Request, principal: Principal = Depends(require_ops)):
    """Catalogs and the runner's ledger — the people in `OPS_USER_IDS`, no
    tenant: the RLS table, the doors and the ledger map the whole estate."""
    engine = require_engine(request)
    async with engine.connect() as conn:
        data = await ops_views.posture(conn)
    return jsonable_encoder(vocabulary.envelope("posture", data))


@router.get("/ops/health")
async def ops_health(request: Request, principal: Principal = Depends(require_ops)):
    """The details public `/health` does not carry: usage counts, the
    database login, the pool and the bot's webhook, and the queue's
    backpressure. Operators only."""
    return await health.operating_details(request.app.state)


@router.get("/ops/waitlist")
async def waitlist(request: Request, principal: Principal = Depends(require_ops)):
    """The waitlist and the admissions made off it, newest first, each with
    where it stands (#1723) — the people in `OPS_USER_IDS`, no tenant. The
    newest `signup_admissions.LIST_LIMIT` rows, read in one short transaction;
    it takes no parameter."""
    engine = require_engine(request)
    async with engine.begin() as conn:
        rows = await signup_admissions.waitlist(conn)
    return jsonable_encoder(vocabulary.envelope("waitlist", {"rows": rows}))


_ENROLLMENT_ERRORS = {
    "enrollment_forbidden": (
        403,
        "this enrollment action requires a designated operator",
    ),
    "enrollment_stale": (
        409,
        "the enrollment policy has changed; refresh and confirm again",
    ),
    "enrollment_request_conflict": (
        409,
        "this request key was used for a different change",
    ),
    "enrollment_transition": (409, "that change is unavailable for the current policy"),
    enrollment.HOLD: (503, "the enrollment policy could not be confirmed"),
}


def _enrollment_error(reason: str) -> JSONResponse:
    status, detail = _ENROLLMENT_ERRORS[reason]
    return JSONResponse(
        {"reason": reason, "detail": detail},
        status_code=status,
        headers=enrollment.NO_STORE,
    )


_CONNECTION_FAILURES = (
    OSError,
    PostgresConnectionError,
    CannotConnectNowError,
    TooManyConnectionsError,
)


class _EnrollmentRoute(APIRoute):
    """Handle unavailable database connections during dependency resolution."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except (PoolTimeout, DisconnectionError, *_CONNECTION_FAILURES):
                return _enrollment_error(enrollment.HOLD)
            except DBAPIError as exc:
                if not exc.connection_invalidated and not driver_error_is(
                    exc, *_CONNECTION_FAILURES
                ):
                    raise
                return _enrollment_error(enrollment.HOLD)
            except HTTPException as exc:
                if (
                    exc.status_code != 503
                    or getattr(request.app.state, "engine", None) is not None
                ):
                    raise
                return _enrollment_error(enrollment.HOLD)

        return handle


_enrollment_router = APIRouter(route_class=_EnrollmentRoute)


@_enrollment_router.get("/ops/enrollment")
async def enrollment_policy(
    request: Request, principal: Principal = Depends(require_ops)
):
    """The effective intake policy, with only the viewer's permitted actions."""
    try:
        async with require_engine(request).connect() as conn:
            snapshot = await enrollment.read(conn)
    except (HTTPException, SQLAlchemyError, OSError):
        return _enrollment_error(enrollment.HOLD)
    if snapshot is None:
        return _enrollment_error(enrollment.HOLD)
    role = enrollment.authority(principal.user_id)
    may_write = not principal.is_token or principal.token_role == "operator"
    data = enrollment.with_actions(
        snapshot, role if may_write else None, may_write=may_write
    )
    return JSONResponse(data, headers=enrollment.NO_STORE)


@_enrollment_router.post("/ops/enrollment")
async def change_enrollment(
    request: Request, principal: Principal = Depends(require_ops)
):
    """Compare and set. No designation means there is no writer."""
    refuse_token_write(principal)
    role = enrollment.authority(principal.user_id)
    if role is None:
        return _enrollment_error("enrollment_forbidden")
    raw = await principal_mod.bounded_body(request, 4096)
    if raw is None:
        return JSONResponse(
            {"reason": "invalid_enrollment_request"},
            status_code=413,
            headers=enrollment.NO_STORE,
        )
    body = principal_mod.parse_json_object(raw)
    if body is None:
        return JSONResponse(
            {"reason": "invalid_enrollment_request"},
            status_code=400,
            headers=enrollment.NO_STORE,
        )
    if role == "responder" and body.get("action") != "pause":
        return _enrollment_error("enrollment_forbidden")
    try:
        fields = enrollment.change_fields(body)
    except (ValueError, OverflowError):
        return JSONResponse(
            {
                "reason": "invalid_enrollment_request",
                "detail": "invalid enrollment request",
            },
            status_code=400,
            headers=enrollment.NO_STORE,
        )
    try:
        async with require_engine(request).begin() as conn:
            result = await enrollment.change(
                conn, actor=principal.user_id, role=role, fields=fields
            )
    except (HTTPException, SQLAlchemyError, OSError):
        return _enrollment_error(enrollment.HOLD)
    if "error" in result:
        return _enrollment_error(result["error"])
    return JSONResponse(
        enrollment.with_actions(result, role), headers=enrollment.NO_STORE
    )


router.include_router(_enrollment_router)

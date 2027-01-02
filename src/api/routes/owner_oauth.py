"""Explicitly installed OAuth and connection management for the two delegated readers.

One installer owns the issuer, the resource adapters and their pinned metadata.
Production eligibility comes from the API's sealed selection. Client registrations
are fixed.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import asdict
from urllib.parse import parse_qsl

from sqlalchemy import text
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.routing import APIRoute
from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, RedirectResponse

from src.api import owner_release
from src.api.principal import (
    COOKIE,
    Principal,
    bounded_body,
    not_found,
    preauth_guard,
    require_engine,
    require_session,
)
from src.api.routes import owner_reads
from src.exceptions.tenancy import CrossSiteRefused, TenantResolutionError, TokenRefused
from src.services.target import (
    owner_actions,
    owner_change_contract as changes,
    owner_connections,
    owner_publish_review,
    sessions,
)
from src.services.target.owner_oauth import (
    Issuer,
    IssuerProfile,
    OAuthError,
    TimedReply,
)
from src.services.target.owner_reads import Handoff
from src.utils.logger import logger

CONNECTIONS = "/api/v1/me/owner-connections"
AUTHORIZE = "/oauth/authorize"
TOKEN = "/oauth/token"
DISCOVERY = "/.well-known/oauth-authorization-server"
FORM = "application/x-www-form-urlencoded"
JSON = "application/json"
PRIVATE_PREFIXES = ("/oauth/", "/.well-known/oauth-", CONNECTIONS)
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class _PrivateRoute(APIRoute):
    """No error text from a decoder, credential or driver reaches a client or log."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except OAuthError as exc:
                return JSONResponse(
                    {"error": exc.code},
                    status_code=exc.status,
                    headers={"Connection": "close"} if exc.status == 413 else None,
                )
            except (
                HTTPException,
                TenantResolutionError,
                TokenRefused,
                CrossSiteRefused,
            ):
                # Keep the app's session refusals and indistinguishable 404.
                raise
            except Exception as exc:
                logger.warning(
                    "Owner authorization unavailable (%s)", type(exc).__name__
                )
                # The server may have committed issuance before losing the
                # database acknowledgment. Only an explicit refusal (above)
                # can establish that the exchange did not take place.
                if self.path == TOKEN:
                    return JSONResponse({"error": "server_error"}, status_code=500)
                return JSONResponse(
                    {"error": "temporarily_unavailable"}, status_code=503
                )

        return handle


def _strings(data):
    if not isinstance(data, dict) or any(
        not isinstance(value, str) or not value or not value.isprintable()
        for value in data.values()
    ):
        raise OAuthError("invalid_request")
    return data


def _fields(raw: bytes) -> dict[str, str]:
    # parse_qsl alone tolerates malformed percent escapes and replaces invalid
    # UTF-8. Keep a blank field visible so it cannot erase an earlier value.
    if re.search(rb"%(?![0-9a-fA-F]{2})", raw):
        raise OAuthError("invalid_request")
    try:
        pairs = parse_qsl(
            raw.decode("ascii"),
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=8,
        )
        return _strings(owner_reads.unique_fields(pairs))
    except ValueError:
        raise OAuthError("invalid_request") from None


def _query(request: Request) -> dict[str, str]:
    """Bound the original wire representation before any lossy form decoding."""
    raw = request.scope["query_string"]
    if len(raw) > owner_reads.BODY_BYTES:
        raise OAuthError("invalid_request", status=413)
    return _fields(raw)


async def _body(request: Request, media: str | None = None) -> bytes:
    try:
        async with asyncio.timeout(owner_reads.BODY_SECONDS):
            raw = await bounded_body(request, owner_reads.BODY_BYTES)
    except TimeoutError:
        raise OAuthError("invalid_request", status=408) from None
    if raw is None:
        raise OAuthError("invalid_request", status=413)
    if media is None:
        if raw:
            raise OAuthError("invalid_request")
        return raw
    types = request.headers.getlist("content-type")
    if (
        len(types) != 1
        or not re.fullmatch(
            re.escape(media) + r'(?:\s*;\s*charset=(?:utf-8|"utf-8"))?',
            types[0].strip().lower(),
        )
        or "content-encoding" in request.headers
        or _query(request)
    ):
        raise OAuthError("invalid_request")
    return raw


def _ids(values: dict) -> None:
    for key in ("workspace_id", "connection_ref", "change_ref"):
        if key in values:
            try:
                canonical = str(UUID(values[key]))
            except ValueError:
                raise OAuthError("invalid_request") from None
            if canonical != values[key]:
                raise OAuthError("invalid_request")


async def _payload(request: Request, *keys: str, optional_hash=False) -> dict:
    raw = await _body(request, JSON)
    try:
        values = owner_reads.decode_json(raw)
    except (ValueError, RecursionError):
        raise OAuthError("invalid_request") from None
    if optional_hash and isinstance(values, dict) and "review_code" in values:
        if (
            values.get("decision") != "apply"
            or not isinstance(values["review_code"], str)
            or not re.fullmatch("[0-9a-f]{64}", values["review_code"])
        ):
            raise OAuthError("invalid_request")
        keys = (*keys, "review_code")
    if not isinstance(values, dict) or values.keys() != set(keys):
        raise OAuthError("invalid_request")
    if "request" in values:
        _strings(values["request"])
    _strings({k: v for k, v in values.items() if k != "request"})
    _ids(values)
    return values


async def _debit(request: Request, bucket: str, enrollment):
    # Commit separately, even for a malformed request or a refused exchange.
    async with require_engine(request).begin() as conn:
        await preauth_guard(
            conn, request, key_prefix=bucket, detail="Too many authorization attempts"
        )
        now = (
            await conn.scalar(text("SELECT clock_timestamp()")) if enrollment else None
        )
    if enrollment and (
        now < enrollment.opens
        or (enrollment.issue_until is not None and now >= enrollment.issue_until)
    ):
        raise OAuthError("temporarily_unavailable", status=503)


def _issued(request, reply):
    if isinstance(reply, TimedReply):
        request.scope["storydump.owner_send"].handoff = Handoff(reply.deadline)
        return dict(reply)
    return reply


def _authorization(issuer: Issuer) -> APIRouter:
    router = APIRouter(route_class=_PrivateRoute)
    profile = issuer.profile

    @router.get(AUTHORIZE)
    async def authorize(request: Request):
        await _debit(request, "owner_authorize:", profile.enrollment)
        await _body(request)
        return RedirectResponse(issuer.authorize(_query(request)), status_code=302)

    @router.post(TOKEN)
    async def issue(request: Request):
        await _debit(request, "owner_token:", profile.enrollment)
        headers = request.headers
        if "cookie" in headers or "authorization" in headers:
            raise OAuthError("invalid_request")
        if owner_reads.invalid_origin(headers, profile.origin):
            raise OAuthError("invalid_request", status=403)
        params = _fields(await _body(request, FORM))
        grant = params.get("grant_type")
        if grant == "authorization_code":
            return _issued(request, await issuer.exchange(params))
        if grant == "refresh_token":
            return _issued(request, await issuer.refresh(params))
        raise OAuthError("unsupported_grant_type" if grant else "invalid_request")

    @router.get(DISCOVERY)
    async def metadata(request: Request):
        await _empty(request)
        return {
            "issuer": profile.origin,
            "authorization_endpoint": profile.origin + AUTHORIZE,
            "token_endpoint": profile.origin + TOKEN,
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
            "scopes_supported": sorted({s for c in profile.clients for s in c.scopes}),
        }

    def resource(audience, path):
        @router.get(owner_reads.METADATA + path, name=f"{audience}_metadata")
        async def resource_metadata(request: Request):
            await _empty(request)
            return {
                "resource": profile.origin + path,
                "authorization_servers": [profile.origin],
                "scopes_supported": profile.scopes(audience),
            }

    for audience, path in owner_reads.PATHS.items():
        resource(audience, path)
    return router


async def _empty(request):
    if _query(request):
        raise OAuthError("invalid_request")
    await _body(request)


async def _actor(principal: Principal = Depends(require_session)) -> sessions.Session:
    return sessions.Session(principal.session_id, principal.user_id)


async def _browser_change(request, access, actor, values):
    decide = "decision" in values
    operation = owner_actions.browser_decide if decide else owner_actions.browser_list
    model = changes.Review if decide else changes.Changes
    try:
        async with asyncio.timeout(owner_reads.READINESS_SECONDS):
            data = await operation(access, actor, **values)
    except (PermissionError, LookupError):
        raise OAuthError("not_found", status=404) from None
    except ValueError:
        raise OAuthError("invalid_request") from None
    return model.model_validate(_issued(request, data)).model_dump(
        mode="json", exclude_unset=True
    )


def _management(issuer: Issuer) -> APIRouter:
    issuer_profile = issuer.profile
    enrollment = issuer_profile.enrollment

    async def provenance(request: Request):
        # A server-side relay forwards only the session bearer. For direct
        # cookies pin the origin before the existing require_session check.
        headers = request.headers
        origins = headers.getlist("origin")
        if "authorization" in headers:
            if (
                origins
                or "cookie" in headers
                or len(headers.getlist("authorization")) != 1
            ):
                raise OAuthError("invalid_request", status=403)
        elif "cookie" in headers:
            if (
                origins not in ([issuer_profile.origin], [issuer_profile.web_origin])
                or len(headers.getlist("cookie")) != 1
                or sum(
                    field.strip().partition("=")[0] == COOKIE
                    for field in headers["cookie"].split(";")
                )
                > 1
            ):
                raise OAuthError("invalid_request", status=403)

    router = APIRouter(
        prefix=CONNECTIONS,
        route_class=_PrivateRoute,
        dependencies=[Depends(provenance)],
    )

    if enrollment is not None:

        @router.get("/profile")
        async def profile(request: Request, actor=Depends(_actor)):
            await _body(request)
            values = _query(request)
            if values.keys() - {"workspace_id"}:
                raise OAuthError("invalid_request")
            _ids(values)
            allowed, contracts = await issuer.access.eligible_clients(
                actor, values.get("workspace_id")
            )
            versions = {}
            if contracts and contracts != ("sd2",):
                versions["contract"] = contracts[-1]
                if "sd5" in contracts or "sd6" in contracts:
                    versions["contracts"] = list(contracts)
            return {
                "issuer": issuer_profile.origin,
                **versions,
                "clients": [
                    asdict(c) for c in enrollment.clients if c.client_id in allowed
                ],
            }

        @router.post("/story-review")
        async def review_story(request: Request, actor=Depends(_actor)):
            values = await _payload(request, "workspace_id", "review_ref")
            try:
                async with asyncio.timeout(owner_reads.READINESS_SECONDS):
                    result, deadline = await issuer.access.story_review(actor, **values)
            except TenantResolutionError:
                raise not_found() from None
            return _issued(request, TimedReply(result, deadline))

        @router.get("/changes")
        async def recent_changes(request: Request, actor=Depends(_actor)):
            await _body(request)
            values = _query(request)
            if values.keys() - {"change_ref"} != {"workspace_id", "connection_ref"}:
                raise OAuthError("invalid_request")
            _ids(values)
            return await _browser_change(request, issuer.access, actor, values)

        @router.post("/changes/image")
        async def pending_photo(request: Request, actor=Depends(_actor)):
            values = await _payload(
                request, "workspace_id", "connection_ref", "change_ref"
            )
            try:
                async with asyncio.timeout(owner_reads.PREVIEW_BUDGET_S):
                    picture, deadline = await owner_publish_review.browser_image(
                        issuer.access, actor, **values
                    )
                    data = {
                        "change_ref": picture.change_ref,
                        "review_code": picture.review_code,
                        "image": owner_reads.jpeg_content(picture.data),
                    }
                    return _issued(request, TimedReply(data, deadline))
            except (PermissionError, LookupError, ValueError, TenantResolutionError):
                raise not_found() from None
            except Exception:
                raise OAuthError("temporarily_unavailable", status=503) from None

        @router.post("/changes/decision")
        async def decide_change(request: Request, actor=Depends(_actor)):
            values = await _payload(
                request,
                "workspace_id",
                "connection_ref",
                "change_ref",
                "decision",
                optional_hash=True,
            )
            if values["decision"] not in ("apply", "decline"):
                raise OAuthError("invalid_request")
            return await _browser_change(request, issuer.access, actor, values)

    if issuer_profile.enrollment_enabled:

        @router.post("/review")
        async def review(request: Request, actor=Depends(_actor)):
            values = await _payload(request, "workspace_id", "request")
            return _issued(
                request,
                await issuer.review(actor, values["workspace_id"], values["request"]),
            )

        @router.post("/decision")
        async def decide(request: Request, actor=Depends(_actor)):
            values = await _payload(
                request, "workspace_id", "connection_ref", "decision", "state"
            )
            return _issued(
                request,
                await issuer.decide(
                    actor,
                    values["workspace_id"],
                    values["connection_ref"],
                    values["decision"],
                    values["state"],
                ),
            )

    @router.get("")
    async def connections(request: Request, actor=Depends(_actor)):
        await _body(request)
        values = _query(request)
        if "workspace_id" not in values or values.keys() - {"workspace_id", "cursor"}:
            raise OAuthError("invalid_request")
        _ids(values)
        try:
            return await issuer.access.list_connections(
                actor, values["workspace_id"], cursor=values.get("cursor")
            )
        except ValueError:
            raise OAuthError("invalid_request") from None

    @router.post("/revoke")
    async def revoke(request: Request, actor=Depends(_actor)):
        values = await _payload(request, "workspace_id", "connection_ref")
        if not await issuer.access.revoke(
            actor, values["workspace_id"], values["connection_ref"]
        ):
            raise not_found()
        return {"revoked": True}

    @router.post("/stop")
    async def stop(request: Request, actor=Depends(_actor)):
        values = await _payload(request, "operation_id")
        try:
            return await issuer.access.stop(actor, values["operation_id"])
        except ValueError:
            raise OAuthError("invalid_request") from None

    @router.post("/stop-status")
    async def stop_status(request: Request, actor=Depends(_actor)):
        values = await _payload(request, "operation_id")
        try:
            receipt = await issuer.access.stop_status(actor, values["operation_id"])
        except ValueError:
            raise OAuthError("invalid_request") from None
        if receipt is None:
            raise not_found()
        return receipt

    return router


class _OwnerBoundary:
    """Keep resource Origins and exact endpoint paths ahead of CORS and redirects."""

    def __init__(self, app, *, origin, hosted):
        self.app = app
        self.origin = origin
        self.hosted = hosted

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = get_route_path(scope)
            resource = path.rstrip("/") in owner_reads.PATHS.values()
            if self.hosted and (resource or path.startswith(PRIVATE_PREFIXES)):
                if scope["scheme"] != "https" or Headers(scope=scope).getlist(
                    "host"
                ) != [self.origin.removeprefix("https://")]:
                    await JSONResponse(
                        {"detail": "not found"}, 404, headers=PRIVATE_HEADERS
                    )(scope, receive, send)
                    return
            if resource and owner_reads.invalid_origin(
                Headers(scope=scope), self.origin
            ):
                await owner_reads._refuse(403)(scope, receive, send)
                return
            if path.endswith("/") and (resource or path.startswith(PRIVATE_PREFIXES)):
                # Avoid a framework 307 that would repeat a query or token form
                # at a destination constructed from the request's Host header.
                response = JSONResponse(
                    {"detail": "not found"}, 404, headers=PRIVATE_HEADERS
                )
                await response(scope, receive, send)
                return
            if (
                resource
                or path == TOKEN
                or path
                in {
                    CONNECTIONS + suffix
                    for suffix in (
                        "/review",
                        "/decision",
                        "/changes",
                        "/changes/decision",
                        "/changes/image",
                        "/story-review",
                    )
                }
            ):
                send = scope["storydump.owner_send"] = owner_reads.OwnerSend(send)
        await self.app(scope, receive, send)


def install(app: FastAPI, profile: IssuerProfile) -> None:
    """These routes exist only on a synthetic app assembled by its caller."""
    # IssuerProfile validates every synthetic origin and registered callback.
    if (
        type(profile) is not IssuerProfile
        or profile.enrollment is not None
        or app.state.is_production
    ):
        raise ValueError("Owner authorization requires a synthetic profile")
    _install(app, profile)


def install_release(app: FastAPI, env: Mapping[str, str]) -> None:
    if not app.state.is_production:
        raise ValueError("Hosted reads require production runtime qualification")
    # Lifespan refuses an unqualified production engine.
    if app.state.engine is not None:
        _install(app, IssuerProfile.hosted(owner_release.selection(env)))


def _install(app: FastAPI, profile: IssuerProfile):
    hosted = profile.enrollment is not None
    access = owner_connections.PostgresAccess(
        app.state.engine,
        clients=profile.read_clients,
        enrollment=profile.enrollment,
        past_posts_capability=getattr(app.state, "past_posts_capability", None),
        past_posts_preview=getattr(app.state, "past_posts_preview", None),
        email_sender=getattr(app.state, "email", None),
    )
    issuer = Issuer(access, profile)
    app.add_middleware(_OwnerBoundary, origin=profile.origin, hosted=hosted)
    app.include_router(_management(issuer))
    if not profile.enrollment_enabled:
        return
    app.include_router(_authorization(issuer))
    resources = owner_reads.adapter(
        access,
        origin=profile.origin,
        scopes=profile.initial_scopes,
        hosted_mcp=hosted,
    )
    for route in resources.routes:
        app.add_route(
            route.path, route.endpoint, methods=route.methods, name=route.name
        )

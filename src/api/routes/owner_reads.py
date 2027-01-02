"""Explicitly installed for the selected client registry. No browser or API token fallback."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, Router

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    owner_actions,
    owner_media,
    owner_publish_review,
    owner_reads as reads,
)
from src.services.target.instagram_past_posts_adapter import (
    PREVIEW_BUDGET_S,
    PREVIEW_MAX_BYTES,
)

BODY_BYTES = 8192
WIRE_BYTES = 16384
DISCOVERY_BYTES = 131072
IMAGE_WIRE_BYTES = WIRE_BYTES + 4 * ((PREVIEW_MAX_BYTES + 2) // 3)
BODY_SECONDS = 3
# Bound owner reads, including pool wait and all destinations. Leave
# time within the CLI's ten seconds for resolution and locked delivery.
READINESS_SECONDS = 5
VERSION = "2025-11-25"
PATHS = {"mcp": "/mcp", "cli": "/owner"}
METADATA = "/.well-known/oauth-protected-resource"
HEADERS = {
    "Cache-Control": "private, no-store",
    "Vary": "Authorization, Origin",
    "X-Content-Type-Options": "nosniff",
}


class Access(Protocol):
    """No default implementation. Resolve a dedicated person + workspace credential.

    finish must atomically recheck actor, membership, workspace, grant generation,
    scopes, stop state and expiry, and record a sanitized outcome or refuse.
    """

    def operations_for(self, grant: reads.Grant) -> Mapping[str, reads.Operation]: ...

    async def resolve(
        self, bearer: str, audience: str, resource: str
    ) -> reads.Grant | None: ...
    def tenant(self, grant: reads.Grant) -> AbstractAsyncContextManager: ...
    async def finish(
        self,
        grant: reads.Grant,
        operation: str,
        outcome: str,
        *,
        preview: owner_media.PostedPreview
        | owner_publish_review.ProposedImage
        | None = None,
    ) -> bool | reads.Handoff: ...


async def _record_handoff(verify: reads.AfterSend):
    # The response is already sent. A missing receipt can never justify
    # replaying a read or exposing a database error to the caller.
    try:
        async with asyncio.timeout(BODY_SECONDS):
            await verify()
    except Exception:
        logging.getLogger(__name__).warning("Workspace read verification unavailable")


class OwnerSend:
    """Bound the server-facing send, outside Starlette's response buffers."""

    def __init__(self, send):
        self.send = send
        self.handoff: reads.Handoff | None = None

    async def __call__(self, message):
        handoff = self.handoff
        if handoff is None:
            await self.send(message)
            return
        # Never start a late write. Cancel a stalled send rather than trying
        # to send a second response after the status line left the server.
        deadline = handoff.deadline
        remaining = deadline - time.monotonic() if deadline is not None else None
        if remaining is not None and remaining <= 0:
            raise TimeoutError
        async with asyncio.timeout(remaining):
            await self.send(message)
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError
        if message["type"] == "http.response.body" and not message.get("more_body"):
            self.handoff = None
            if handoff.verify:
                await _record_handoff(handoff.verify)


class _ReadResponse(JSONResponse):
    handoff: reads.Handoff | None = None

    async def __call__(self, scope, receive, send):
        if self.handoff:
            outer = scope.get("storydump.owner_send")
            if outer is None:
                # Standalone router in adapter tests, without application middleware.
                outer = send = OwnerSend(send)
            outer.handoff = self.handoff
        await super().__call__(scope, receive, send)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid(_):
    raise ValueError("non-finite number")


def decode_json(raw):
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique_fields, parse_constant=_invalid
    )


def _json(data, status=200, *, discovery=False, attached=False):
    response = _ReadResponse(data, status, headers=HEADERS)
    limit = (
        IMAGE_WIRE_BYTES if attached else DISCOVERY_BYTES if discovery else WIRE_BYTES
    )
    if len(response.body) > limit:
        raise ValueError("response too large")
    return response


def _rpc_error(code, message, request_id=None, status=200, data=None):
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return _json({"jsonrpc": "2.0", "id": request_id, "error": error}, status)


def _reply(request_id, result, *, discovery=False, attached=False):
    return _json(
        {"jsonrpc": "2.0", "id": request_id, "result": result},
        discovery=discovery,
        attached=attached,
    )


def _refuse(status, reason="not_authorized"):
    response = _json(reads.failure(reason), status)
    if status == 405:
        response.headers["Allow"] = "POST"
    return response


def _accepts_json(accept):
    weights = {}
    for item in accept.lower().split(","):
        media, *params = item.strip().split(";")
        quality = next(
            (p.strip()[2:] for p in params if p.strip().startswith("q=")), "1"
        )
        try:
            weights[media.strip()] = 0 < float(quality) <= 1
        except ValueError:
            return False
    return next(
        (
            weights[m]
            for m in ("application/json", "application/*", "*/*")
            if m in weights
        ),
        False,
    )


async def _body(request):
    raw = bytearray()
    async with asyncio.timeout(BODY_SECONDS):
        async for chunk in request.stream():
            if len(raw) + len(chunk) > BODY_BYTES:
                raise OverflowError
            raw.extend(chunk)
    return decode_json(raw)


async def _change(access, grant, audience, spec, arguments):
    # No token, membership, command kind or authority ever comes from the
    # arguments. Resolve an exact operation, then recheck inside its transaction.
    if (
        grant.contract != "sd6"
        or not spec.visible(grant.scopes)
        or grant.client.audience != audience
        or audience not in spec.transports
    ):
        return reads.failure("not_authorized", spec.name)
    try:
        request = spec.inputs.model_validate(arguments)
    except ValueError:
        return reads.failure("invalid_args", spec.name)
    if request.workspace != grant.workspace_ref:
        return reads.failure("not_found", spec.name)
    try:
        value = await owner_actions.perform(
            access,
            grant,
            spec.name,
            request.model_dump(exclude={"workspace"}, exclude_unset=True),
        )
    except PermissionError:
        return reads.failure("not_authorized", spec.name)
    except LookupError:
        return reads.failure("not_found", spec.name)
    except ValueError:
        return reads.failure("invalid_args", spec.name)
    return reads.result(spec, value)


async def _call(access, grant, audience, name, arguments, operations):
    spec = operations.get(name)
    budget = READINESS_SECONDS if spec and spec.floor == "owner" else None
    if name == "preview_publish":
        budget = PREVIEW_BUDGET_S
    try:
        if spec and spec.read is None:
            async with asyncio.timeout(budget):
                return await _change(access, grant, audience, spec, arguments)
        async with asyncio.timeout(budget), access.tenant(grant) as session:
            answer = await reads.execute(
                session,
                grant,
                audience,
                name,
                arguments,
                operations=operations,
            )
    except TenantResolutionError:
        answer = reads.failure("not_found", name)
    except Exception:
        # Database and model exceptions can carry rows. Never serialize or log them.
        answer = reads.failure("api_unreachable", name)
    return answer


async def _preview(access, grant, audience, operation, arguments):
    # Only an explicit preview operation can produce an attachment. A history read
    # never requests an asset. The locator is data, never a URL to fetch.
    name = operation.name
    if (
        grant.contract not in ("sd5", "sd6")
        or grant.client.audience != audience
        or audience not in operation.transports
        or not operation.visible(grant.scopes)
    ):
        return reads.failure("not_authorized", name), None
    try:
        params = operation.inputs.model_validate(arguments)
    except ValueError:
        return reads.failure("invalid_args", name), None
    if params.workspace != grant.workspace_ref:
        return reads.failure("not_found", name), None
    try:
        async with asyncio.timeout(PREVIEW_BUDGET_S):
            if name == "review_image":
                image = await owner_publish_review.image(
                    access, grant, params.change_ref
                )
            else:
                image = await owner_media.preview(access, grant, params.review_url)
    except (PermissionError, TenantResolutionError):
        return reads.failure("not_authorized", name), None
    except LookupError:
        return reads.failure("not_found", name), None
    except TimeoutError:
        image = None
    except Exception:
        return reads.failure("api_unreachable", name), None
    if image and not 0 < len(image.data) <= PREVIEW_MAX_BYTES:
        image = None
    if name == "review_image":
        if image and image.change_ref != params.change_ref:
            image = None
        fields = {
            "change_ref": params.change_ref,
            "review_code": image.review_code if image else None,
        }
    else:
        if image and image.review_url != params.review_url:
            image = None
        fields = {"review_url": params.review_url, "caption": "not_sent"}
    answer = reads.result(
        operation, fields | {"status": "attached" if image else "unavailable"}
    )
    return answer, image


def jpeg_content(data):
    return {
        "type": "image",
        "mimeType": "image/jpeg",
        "data": base64.b64encode(data).decode("ascii"),
    }


def _render(answer, audience, name, request_id, attachment):
    error = answer["error"]
    outcome = error["reason"] if error else "ok"
    if audience == "cli":
        status = {
            "not_found": 404,
            "not_authorized": 403,
            "unknown_command": 400,
            "invalid_args": 400,
            "api_unreachable": 503,
        }.get(outcome, 200)
        if attachment:
            answer = answer | {"data": answer["data"] | {"image": attachment}}
        response = _json(
            answer,
            status,
            discovery=name == "tools/list" and not error,
            attached=bool(attachment),
        )
    elif outcome in {"unknown_command", "invalid_args"}:
        response = _rpc_error(
            -32602, "Unknown tool or invalid arguments", request_id, data=answer
        )
    elif name == "tools/list":
        response = (
            _rpc_error(-32603, "Discovery unavailable", request_id, data=answer)
            if error
            else _reply(request_id, answer["data"], discovery=True)
        )
    else:
        response = _reply(
            request_id,
            {
                "content": [
                    {"type": "text", "text": json.dumps(answer, separators=(",", ":"))},
                    *([attachment] if attachment else []),
                ],
                "structuredContent": answer,
                "isError": error is not None,
            },
            attached=bool(attachment),
        )

    return response


async def _dispatch(access, grant, audience, name, arguments, request_id=None):
    operations = access.operations_for(grant)
    operation = operations.get(name)
    preview = attachment = None
    if name not in operations and name != "tools/list":
        answer = reads.failure("unknown_command")
    elif operation and operation.attachment:
        answer, preview = await _preview(access, grant, audience, operation, arguments)
        if preview:
            attachment = jpeg_content(preview.data)
    else:
        answer = await _call(access, grant, audience, name, arguments, operations)
    error = answer["error"]
    outcome = error["reason"] if error else "ok"
    response = _render(answer, audience, name, request_id, attachment)

    # The command transaction can already have committed. Never leak the
    # withheld result, and never advise a retry as if this were just a read.
    def withheld(status, reason="not_authorized"):
        if operation and operation.mutation:
            return _json(reads.failure("api_unreachable", name), status)
        return _refuse(status, reason)

    try:
        extra = {"preview": preview} if preview else {}
        decision = await access.finish(grant, answer["kind"], outcome, **extra)
        if not decision:
            return withheld(401)
        if preview and not (
            isinstance(decision, reads.Handoff) and decision.allow_attachment
        ):
            answer["data"]["status"] = "unavailable"
            if name == "review_image":
                answer["data"]["review_code"] = None
            response = _render(answer, audience, name, request_id, None)
        if isinstance(decision, reads.Handoff):
            response.handoff = decision
    except TenantResolutionError:
        return withheld(404, "not_found")
    except Exception:
        return withheld(503, "api_unreachable")
    # A withdrawn connection above gets a fresh 401. Only a *current*
    # connection gets a scope challenge, with the original normalized error.
    if (
        outcome == "not_authorized"
        and operation
        and not set(operation.required_scopes) <= grant.scopes
    ):
        response.status_code = 403
        response.headers["WWW-Authenticate"] = (
            f'Bearer error="insufficient_scope", scope="{" ".join(operation.required_scopes)}"'
        )
    return response


def _valid_request_id(value):
    if type(value) not in (int, str) or len(str(value)) > 128:
        return False
    # JSON escapes can decode to a lone surrogate that cannot be echoed.
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return False
    return True


async def _mcp(access, grant, message):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(-32600, "Invalid request", status=400)
    method = message.get("method")
    rid = message.get("id")
    if "id" in message and not _valid_request_id(rid):
        return _rpc_error(-32600, "Invalid request", status=400)
    if (
        "id" in message
        and set(message) == {"id", "jsonrpc", "result"}
        and isinstance(message["result"], dict)
    ):
        return Response(status_code=202, headers=HEADERS)
    if "id" in message and set(message) == {"id", "jsonrpc", "error"}:
        error = message["error"]
        if (
            isinstance(error, dict)
            and type(error.get("code")) is int
            and isinstance(error.get("message"), str)
        ):
            return Response(status_code=202, headers=HEADERS)
    if not isinstance(method, str) or message.keys() - {
        "jsonrpc",
        "id",
        "method",
        "params",
    }:
        return _rpc_error(-32600, "Invalid request", rid, 400)
    params = message.get("params", {})
    if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
        return _rpc_error(-32602, "Invalid params", rid, 400)
    if "id" not in message:
        # A notification never executes a tool.
        return Response(status_code=202, headers=HEADERS)
    if method == "initialize":
        if (
            not isinstance(params.get("protocolVersion"), str)
            or not isinstance(params.get("capabilities"), dict)
            or not isinstance(params.get("clientInfo"), dict)
            or not all(
                isinstance(params["clientInfo"].get(k), str)
                for k in ("name", "version")
            )
        ):
            return _rpc_error(-32602, "Invalid params", rid)
        return _reply(
            rid,
            {
                "protocolVersion": VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "storydump-owner-reads",
                    "version": str(reads.VERSION),
                },
            },
        )
    if method == "ping":
        return _reply(rid, {})
    if method == "tools/list":
        if params.keys() - {"_meta"}:
            return _rpc_error(-32602, "Invalid params", rid)
        return await _dispatch(
            access, grant, "mcp", method, {"workspace": grant.workspace_ref}, rid
        )
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if (
            not isinstance(name, str)
            or name == "tools/list"
            or not isinstance(args, dict)
            or params.keys() - {"name", "arguments", "_meta"}
        ):
            return _rpc_error(-32602, "Invalid params", rid)
        return await _dispatch(access, grant, "mcp", name, args, rid)
    return _rpc_error(-32601, "Method not found", rid)


def invalid_origin(headers, origin):
    return headers.getlist("origin") not in ([], [origin]) or any(
        value.lower() == "cross-site" for value in headers.getlist("sec-fetch-site")
    )


def adapter(
    access: Access, *, origin: str, scopes=None, hosted_mcp: bool = False
) -> Router:
    """A stateless JSON-only Streamable HTTP server and its sibling CLI route."""

    async def handle(request: Request, audience: str, resource: str):
        h = request.headers
        mcp = audience == "mcp"
        if invalid_origin(h, origin):
            return _refuse(403)
        if request.method != "POST":
            return _refuse(405, "invalid_args")
        if any(
            len(h.getlist(k)) > 1
            for k in ("authorization", "content-type", "mcp-protocol-version")
        ):
            return _refuse(400, "invalid_args")
        if "cookie" in h or (not mcp and "origin" in h):
            return _refuse(401)
        scheme, _, bearer = h.get("authorization", "").partition(" ")
        if (
            scheme.lower() != "bearer"
            or not bearer
            or len(bearer) > 2048
            or any(c.isspace() for c in bearer)
        ):
            return _refuse(401)
        if (
            h.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
            or "content-encoding" in h
        ):
            return _refuse(415, "invalid_args")
        if not _accepts_json(h.get("accept", "*/*")):
            return _refuse(406, "invalid_args")
        if mcp and h.get("mcp-protocol-version", VERSION) != VERSION:
            return _refuse(400, "invalid_args")
        try:
            message = await _body(request)
        except TimeoutError:
            return _refuse(408, "invalid_args")
        except OverflowError:
            return _refuse(413, "invalid_args")
        except (ValueError, RecursionError):
            return (
                _rpc_error(-32700, "Parse error", status=400)
                if mcp
                else _refuse(400, "invalid_args")
            )
        # Access can be withdrawn while the client is still sending the body.
        # Resolve at dispatch and keep the separate check before delivery.
        grant = await access.resolve(bearer, audience, resource)
        if grant is None:
            return _refuse(401)
        if mcp:
            # Stateless, single-version profile. No previous session to infer a
            # version from. We don't implement the legacy 2025-03-26 default.
            if (
                "mcp-protocol-version" not in h
                and isinstance(message, dict)
                and message.get("method") != "initialize"
            ):
                return _refuse(400, "invalid_args")
            return await _mcp(access, grant, message)
        if (
            not isinstance(message, dict)
            or set(message) != {"name", "arguments"}
            or not isinstance(message["name"], str)
            or not isinstance(message["arguments"], dict)
        ):
            return _refuse(400, "invalid_args")
        return await _dispatch(
            access, grant, "cli", message["name"], message["arguments"]
        )

    def route(path: str, audience: str):
        # The configured route fixes the resource. Only headers and the JSON
        # body supply inputs. Never inspect the raw request target or query.
        resource = origin + path
        metadata = f'resource_metadata="{origin}{METADATA}{path}"'
        # The hosted MCP clients discover their common read set before the
        # issuer knows the client ID. A narrower grant still filters tools.
        supported = scopes(audience) if scopes else None
        shared = [
            op.scope
            for op in reads.CATALOG
            if audience in op.transports
            and (supported is None or op.scope in supported)
        ]
        requested = " ".join(
            sorted(shared) if hosted_mcp and audience == "mcp" else shared[:1]
        )
        challenge = f"Bearer {metadata}" + (
            f', scope="{requested}"' if requested else ""
        )

        async def endpoint(request: Request):
            try:
                response = await handle(request, audience, resource)
            except Exception:
                return _refuse(503, "api_unreachable")
            if response.status_code == 401:
                response.headers["WWW-Authenticate"] = challenge
            elif "WWW-Authenticate" in response.headers:
                response.headers["WWW-Authenticate"] += f", {metadata}"
            return response

        methods = ["GET", "POST", "DELETE", "PUT", "PATCH", "OPTIONS"]
        return Route(path, endpoint, methods=methods, name=audience)

    return Router(
        [route(path, audience) for audience, path in PATHS.items()],
        redirect_slashes=False,
    )

"""Code and rotating refresh issuer for pinned workspace read clients.

Only session-authenticated review selects a workspace. Exchange recovers the
original session from the database and uses the locked selection from delivery.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from sqlalchemy import text

from src.exceptions.tenancy import TenantResolutionError
from src.services.target import owner_connections as connections
from src.services.target import owner_access, readers, sessions, vocabulary

_LOOPBACK = owner_access.LOOPBACK
_ORIGIN = r"https://(?:[a-z0-9-]+\.)+invalid"
_AUTHORIZE = {
    "response_type",
    "client_id",
    "redirect_uri",
    "state",
    "resource",
    "scope",
    "code_challenge",
    "code_challenge_method",
}


class OAuthError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code, self.status = code, status


@dataclass(frozen=True)
class Registration:
    client_id: str
    audience: str
    redirect_uri: str
    scopes: frozenset[str]

    def accepts(self, uri: str) -> bool:
        if self.redirect_uri != _LOOPBACK:
            return uri == self.redirect_uri
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})/callback", uri)
        return bool(match and 1024 <= int(match[1]) <= 65535)

    def client(self, origin):
        path = "/owner" if self.audience == "cli" else "/mcp"
        return connections.Client(self.client_id, self.audience, origin + path)


@dataclass(frozen=True)
class IssuerProfile:
    origin: str
    web_origin: str
    clients: tuple[Registration, ...]
    enrollment: owner_access.Enrollment | None = None

    @classmethod
    def hosted(cls, enrollment):
        clients = tuple(
            Registration(
                c.client_id,
                c.audience,
                c.redirect_uri,
                connections.permitted_scopes(c.audience, enrollment),
            )
            for c in enrollment.clients
        )
        return cls(vocabulary.API_URL, owner_access.WEB_ORIGIN, clients, enrollment)

    def __post_init__(self):
        if self.enrollment is not None:
            if (
                type(self.enrollment) is not owner_access.Enrollment
                or self.origin != vocabulary.API_URL
                or self.web_origin != owner_access.WEB_ORIGIN
                or not isinstance(self.clients, tuple)
                or tuple(
                    (c.client_id, c.audience, c.redirect_uri) for c in self.clients
                )
                != tuple(
                    (c.client_id, c.audience, c.redirect_uri)
                    for c in self.enrollment.clients
                )
                or any(
                    not isinstance(c.scopes, frozenset)
                    # A retired audience must not block session withdrawal.
                    or (not c.scopes and bool(self.enrollment.seats))
                    or not c.scopes
                    <= connections.permitted_scopes(c.audience, self.enrollment)
                    for c in self.clients
                )
            ):
                raise ValueError("Invalid hosted registration")
            return
        if not all(
            re.fullmatch(_ORIGIN, url) for url in (self.origin, self.web_origin)
        ):
            raise ValueError("Expected synthetic HTTPS origins")
        if (
            not isinstance(self.clients, tuple)
            or not self.clients
            or len({c.client_id for c in self.clients}) != len(self.clients)
        ):
            raise ValueError("Expected distinct public clients")
        for c in self.clients:
            allowed = connections.catalog_scopes(c.audience)
            if not (
                re.fullmatch(r"[A-Za-z0-9._-]{1,128}", c.client_id)
                and isinstance(c.scopes, frozenset)
                and c.scopes
                and c.scopes <= allowed
                and (
                    (
                        c.audience == "mcp"
                        and re.fullmatch(
                            _ORIGIN + r"/[a-zA-Z0-9_./~-]+", c.redirect_uri
                        )
                    )
                    or (c.audience == "cli" and c.redirect_uri == _LOOPBACK)
                )
            ):
                raise ValueError("Invalid synthetic client")

    @property
    def enrollment_enabled(self) -> bool:
        """Mount consent and read routes for selected or synthetic profiles."""
        return self.enrollment is None or bool(self.enrollment.seats)

    @property
    def read_clients(self):
        return {c.client(self.origin): c.scopes for c in self.clients}

    def scopes(self, audience):
        return sorted(
            {
                scope
                for c in self.clients
                if c.audience == audience
                for scope in c.scopes
            }
        )

    def initial_scopes(self, audience):
        # The initial 401 precedes client identification. Only suggest a
        # scope that every registration on that resource may request.
        return frozenset.intersection(
            connections.catalog_scopes(audience),
            *(c.scopes for c in self.clients if c.audience == audience),
        )

    def registration(self, client_id, resource):
        for c in self.clients:
            if c.client_id == client_id:
                if resource != c.client(self.origin).resource:
                    raise OAuthError("invalid_target")
                return c
        raise OAuthError("invalid_client")


def _fields(params, required):
    if params.keys() != required or any(
        not v or not v.isascii() or not v.isprintable() for v in params.values()
    ):
        raise OAuthError("invalid_request")


def _scopes(value, permitted):
    raw = value.split(" ")
    scopes = frozenset(raw)
    if not scopes <= permitted or len(scopes) != len(raw):
        raise OAuthError("invalid_scope")
    return scopes


def _digest(kind, value):
    return sessions.token_hash(f"owner-{kind}.v1\0{value}")


def _proof(grant, exchange):
    verifier = grant["code_verifier"]
    if not re.fullmatch(r"[a-zA-Z0-9._~-]{43,128}", verifier):
        raise OAuthError("invalid_grant")
    proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(
        b"="
    )
    if grant["redirect_uri"] != exchange["redirect_uri"] or not hmac.compare_digest(
        proof, exchange["code_challenge"].encode()
    ):
        raise OAuthError("invalid_grant")


class TimedReply(dict):
    """Only the HTTP adapter needs the deadline. Keep it out of the payload."""

    def __init__(self, payload, deadline):
        super().__init__(payload)
        self.deadline = deadline


class Issuer:
    def __init__(self, access: connections.PostgresAccess, profile: IssuerProfile):
        if (
            access.clients != profile.read_clients
            or access.enrollment is not profile.enrollment
        ):
            raise ValueError("Issuer and resource client registries must agree")
        self.access, self.profile = access, profile

    def _request(self, params):
        _fields(params, _AUTHORIZE)
        registered = self.profile.registration(params["client_id"], params["resource"])
        if (
            params["response_type"] != "code"
            or not registered.accepts(params["redirect_uri"])
            or params["code_challenge_method"] != "S256"
            or not re.fullmatch(
                r"[a-zA-Z0-9_-]{42}[AEIMQUYcgkosw048]", params["code_challenge"]
            )
        ):
            raise OAuthError("invalid_request")
        client = registered.client(self.profile.origin)
        scopes = _scopes(params["scope"], registered.scopes)
        if self.access.review_contract(client, scopes) is None:
            raise OAuthError("invalid_scope")
        return client, scopes

    def authorize(self, params):
        self._request(params)
        return (
            self.profile.web_origin
            + "/dashboard/settings?tab=connections#"
            + urlencode(params)
        )

    async def review(self, actor, workspace_id, request):
        client, scopes = self._request(request)
        async with self.access._tenant(actor, workspace_id) as tx:
            row = await self.access.begin_setup_in(
                tx, actor, workspace_id, client, scopes
            )
            await tx.execute(
                text(
                    "INSERT INTO public.owner_read_exchanges"
                    " (connection_id,user_id,workspace_id,issuer,redirect_uri,state_hash,code_challenge)"
                    " VALUES (:id,:u,:ws,:issuer,:redirect,:state,:challenge)"
                ),
                {
                    "id": row["id"],
                    "u": actor.user_id,
                    "ws": workspace_id,
                    "issuer": self.profile.origin,
                    "redirect": request["redirect_uri"],
                    "state": _digest("state", request["state"]),
                    "challenge": request["code_challenge"],
                },
            )
            session_end = await connections._check_time(tx, actor)
            handoff = await self.access.check_window(
                tx, row, issuing=True, expires=min(session_end, row["pending_until"])
            )
        connections.require_handoff(handoff)
        return TimedReply(
            {
                "connection_ref": str(row["id"]),
                **({"contract": row["contract"]} if "contract" in row else {}),
                "redirect_uri": request["redirect_uri"],
                **{
                    k: row[k]
                    for k in (
                        "client_id",
                        "audience",
                        "resource",
                        "workspace_ref",
                        "scopes",
                        "pending_until",
                    )
                },
            },
            handoff,
        )

    async def _exchange_row(self, tx, row):
        if not row:
            raise OAuthError("invalid_grant")
        x = await readers.row(
            tx,
            "SELECT * FROM public.owner_read_exchanges WHERE connection_id=:id FOR UPDATE",
            id=row["id"],
        )
        client = self.profile.registration(row["client_id"], row["resource"])
        if not (
            x
            and x["issuer"] == self.profile.origin
            and client.audience == row["audience"]
            and client.accepts(x["redirect_uri"])
            and frozenset(row["scopes"]) <= client.scopes
        ):
            raise OAuthError("invalid_grant")
        return x

    async def decide(self, actor, workspace_id, connection_ref, decision, state):
        if decision not in {"allow", "deny"}:
            raise OAuthError("invalid_request")
        async with self.access._tenant(actor, workspace_id) as tx:
            row = await self.access._locked(tx, actor, workspace_id, connection_ref)
            if not row:
                raise TenantResolutionError("not_a_member")
            x = await self._exchange_row(tx, row)
            if (
                row["generation"]
                or x["decided_at"]
                or not hmac.compare_digest(x["state_hash"], _digest("state", state))
            ):
                raise OAuthError("invalid_request")
            reply = {"iss": x["issuer"], "state": state}
            code_hash = None
            if decision == "allow":
                reply["code"] = sessions.new_token()
                code_hash = _digest("code", reply["code"])
            else:
                reply["error"] = "access_denied"
                await connections._revoke_locked(tx, connection_ref)
            deadline = await tx.scalar(
                text(
                    "UPDATE public.owner_read_exchanges SET decided_at=clock_timestamp(),code_hash=:code,"
                    " code_until=CASE WHEN CAST(:code AS text) IS NOT NULL THEN"
                    " least(:pending,clock_timestamp()+interval '5 minutes') END"
                    " WHERE connection_id=:id RETURNING coalesce(code_until,:pending)"
                ),
                {
                    "code": code_hash,
                    "id": connection_ref,
                    "pending": row["pending_until"],
                },
            )
            session_end = await connections._check_time(tx, actor)
            if decision == "allow":
                handoff = await self.access.check_window(
                    tx, row, issuing=True, expires=min(session_end, deadline)
                )
            elif deadline <= await tx.scalar(text("SELECT clock_timestamp()")):
                raise OAuthError("invalid_request")
        if decision == "allow":
            connections.require_handoff(handoff)
        payload = {"redirect_uri": x["redirect_uri"] + "?" + urlencode(reply)}
        return TimedReply(payload, handoff) if decision == "allow" else payload

    async def exchange(self, params):
        _fields(
            params,
            {
                "grant_type",
                "code",
                "client_id",
                "redirect_uri",
                "resource",
                "code_verifier",
            },
        )
        if params["grant_type"] != "authorization_code":
            raise OAuthError("unsupported_grant_type")
        return await self._redeem(params, "code", params["code"])

    async def refresh(self, params):
        _fields(
            params,
            {"grant_type", "refresh_token", "client_id", "resource"}
            | ({"scope"} if "scope" in params else set()),
        )
        if params["grant_type"] != "refresh_token":
            raise OAuthError("unsupported_grant_type")
        return await self._redeem(params, "refresh", params["refresh_token"])

    async def _redeem(self, params, kind, secret):
        client = self.profile.registration(params["client_id"], params["resource"])
        digest = _digest(kind, secret)
        async with self.access.engine.begin() as tx:
            await connections._guard(tx)
            # Refresh may omit scope or narrow it. Only the immutable stored
            # registration can identify the contract that was reviewed.
            registrations = self.access.registrations(client.client_id)
            routes = await readers.rows(
                tx,
                "SELECT route.*, candidate.registration"
                " FROM unnest(CAST(:clients AS text[])) AS candidate(registration)"
                " CROSS JOIN LATERAL public.fn_owner_read_exchange_route("
                " :kind,:digest,candidate.registration,:resource) AS route",
                kind=kind,
                digest=digest,
                clients=list(registrations),
                resource=params["resource"],
            )
        if len(routes) != 1:
            raise OAuthError("invalid_grant")
        route = routes[0]
        actor = sessions.Session(str(route["session_id"]), str(route["user_id"]))
        ws = str(route["workspace_id"])
        try:
            async with self.access._tenant(actor, ws) as tx:
                row = await self.access._locked(tx, actor, ws, route["id"])
                x = await self._exchange_row(tx, row)
                if (
                    row.get("contract", "sd2") != registrations[route["registration"]]
                    or row["client_id"] != client.client_id
                    or row["resource"] != params["resource"]
                ):
                    raise OAuthError("invalid_grant")
                await self.access.check_window(tx, row, issuing=True)
                pair, handoff = await self._rotate(
                    tx, actor, row, x, params, kind, digest
                )
        except TenantResolutionError:
            raise OAuthError("invalid_grant") from None
        # A confirmed replay commits withdrawal before returning an error.
        # A late commit also withholds secrets. Never retry a consumed exchange.
        if pair is None:
            raise OAuthError("invalid_grant")
        try:
            connections.require_handoff(handoff)
        except TenantResolutionError:
            # Rotation committed. Do not describe it as an invalid credential.
            raise OAuthError("server_error", status=500) from None
        return TimedReply(pair, handoff)

    async def _rotate(self, tx, actor, row, x, params, kind, digest):
        ref = row["id"]
        scopes = frozenset(row["scopes"])
        if kind == "code":
            if x["code_hash"] != digest:
                raise OAuthError("invalid_grant")
            _proof(params, x)
            if x["consumed_at"]:
                await connections._revoke_locked(tx, ref)
                return None, None
            if row["generation"] != 0:
                raise OAuthError("invalid_grant")
            deadline = x["code_until"]
            await tx.execute(
                text(
                    "UPDATE public.owner_read_exchanges SET consumed_at=clock_timestamp() WHERE connection_id=:id"
                ),
                {"id": ref},
            )
        else:
            refresh = await readers.row(
                tx,
                "SELECT generation,used_at,expires_at FROM public.owner_read_refreshes"
                " WHERE connection_id=:id AND digest=:h FOR UPDATE",
                id=ref,
                h=digest,
            )
            if not refresh or not x["consumed_at"]:
                raise OAuthError("invalid_grant")
            if refresh["used_at"]:
                await connections._revoke_locked(tx, ref)
                return None, None
            if refresh["generation"] != row["generation"]:
                raise OAuthError("invalid_grant")
            if "scope" in params:
                scopes = _scopes(params["scope"], scopes)
            deadline = refresh["expires_at"]
            await tx.execute(
                text(
                    "UPDATE public.owner_read_refreshes SET used_at=clock_timestamp() WHERE digest=:h"
                ),
                {"h": digest},
            )

        access, refresh_token = sessions.new_token(), sessions.new_token()
        bound = await self.access.bind_in(
            tx, actor, row, digest=connections.handle_hash(access), scopes=scopes
        )
        if not bound:
            raise OAuthError("invalid_grant")
        await tx.execute(
            text(
                "INSERT INTO public.owner_read_refreshes(digest,connection_id,user_id,workspace_id,generation,expires_at)"
                " VALUES (:digest,:id,:u,:ws,:generation,:expires)"
            ),
            {
                "digest": _digest("refresh", refresh_token),
                "id": ref,
                "u": actor.user_id,
                "ws": row["workspace_id"],
                "generation": bound["generation"],
                "expires": bound["expires_at"],
            },
        )
        session_end = await connections._check_time(tx, actor)
        handoff = await self.access.check_window(
            tx,
            row,
            issuing=True,
            expires=min(session_end, deadline, bound["access_until"]),
        )
        now = await tx.scalar(text("SELECT clock_timestamp()"))
        seconds = int((bound["access_until"] - now).total_seconds())
        if now >= deadline or seconds <= 0:
            raise OAuthError("invalid_grant")
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": seconds,
            "refresh_token": refresh_token,
            "scope": " ".join(sorted(scopes)),
            "workspace_ref": row["workspace_ref"],
        }, handoff

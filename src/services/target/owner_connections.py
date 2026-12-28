"""Unregistered PostgreSQL access for owner reads.

Management takes an already authenticated web Session, never a caller's user ID.
An issuer supplies only a digest. Only the isolated test composition
currently issues handles. No live client is registered here.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from sqlalchemy import text

from src.config.settings import settings
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import owner_reads as reads, readers, sessions
from src.services.target import unit_of_work as uow


@dataclass(frozen=True)
class Client:
    client_id: str
    audience: str
    resource: str


@dataclass(frozen=True)
class Selection(reads.Grant):
    client: Client
    session_id: str = field(repr=False)
    epoch: int


def handle_hash(handle: str) -> str:
    return sessions.token_hash("owner-read.v1\0" + handle)


def _selection(row):
    return Selection(
        str(row["id"]),
        row["generation"],
        str(row["user_id"]),
        str(row["workspace_id"]),
        row["workspace_ref"],
        frozenset(row["scopes"]),
        Client(row["client_id"], row["audience"], row["resource"]),
        str(row["session_id"]),
        row["epoch"],
    )


def _allowed(client, scopes):
    return bool(scopes) and scopes <= {
        op.scope for op in reads.CATALOG if client.audience in op.transports
    }


class _Expired(Exception):
    """Rollback a prepared verification if a database wait crossed expiry."""


async def _guard(tx):
    # Inspect the actual transaction, including the protected connection tables.
    role = await readers.row(tx, uow.CONNECTION_ROLE_SQL)
    if role != {"user": "svc_ingress", "bypassrls": False} or not await tx.scalar(
        text(
            "SELECT row_security_active('public.owner_read_people')"
            " AND row_security_active('public.owner_read_connections')"
            " AND row_security_active('public.owner_read_calls')"
            " AND row_security_active('public.owner_read_issued')"
            " AND row_security_active('public.workspace_members')"
            " AND row_security_active('public.workspaces')"
            " AND row_security_active('public.post_intents')"
        )
    ):
        raise PermissionError("Delegated reads require the restricted ingress role")


async def _lock_session(tx, actor):
    # Lock the user and session before the personal epoch. Check clocks again
    # after any later lock waits, including waits on the individual connection.
    if not await readers.row(
        tx,
        "SELECT u.id FROM users u JOIN session_tokens s ON s.user_id=u.id"
        " WHERE u.id=:u AND s.id=:sid AND u.state='active' AND s.revoked_at IS NULL"
        " FOR SHARE OF u,s",
        u=actor.user_id,
        sid=actor.id,
    ):
        raise TenantResolutionError("invalid_session")


async def _ensure_person(tx, user_id):
    await tx.execute(
        text(
            "INSERT INTO public.owner_read_people(user_id) VALUES (:u) ON CONFLICT DO NOTHING"
        ),
        {"u": user_id},
    )


async def _lock_person(tx, actor, *, create=False):
    await _lock_session(tx, actor)
    if create:
        await _ensure_person(tx, actor.user_id)
    return await tx.scalar(
        text("SELECT epoch FROM public.owner_read_people WHERE user_id=:u FOR SHARE"),
        {"u": actor.user_id},
    )


async def _advance_epoch(tx, user_id):
    # The caller holds the authenticated session row(s). Never lock the epoch
    # for share before updating it, even for two concurrent stop requests.
    await tx.execute(
        text("SELECT set_config('app.actor_user_id',:u,true)"), {"u": user_id}
    )
    await _ensure_person(tx, user_id)
    result = await tx.execute(
        text("UPDATE public.owner_read_people SET epoch=epoch+1 WHERE user_id=:u"),
        {"u": user_id},
    )
    if result.rowcount != 1:
        raise TenantResolutionError("invalid_session")


async def sign_out_everywhere(tx, *, token_hash: str) -> int:
    """For the sign-out route's existing transaction after storage is installed.

    Session revocation is the authority. Only a successful revocation may
    retire selections made by sessions outside the UPDATE's snapshot.
    """
    await _guard(tx)
    await tx.execute(text("SET LOCAL lock_timeout='2s'"))
    count = await sessions.revoke_all_for_user(tx, token_hash=token_hash)
    if count:
        user = (
            await tx.execute(
                text("SELECT user_id FROM session_tokens WHERE token_hash=:digest"),
                {"digest": token_hash},
            )
        ).scalar_one()
        await _advance_epoch(tx, str(user))
    return count


async def _check_time(tx, actor):
    if not await tx.scalar(
        text(
            "SELECT expires_at>clock_timestamp()"
            " AND created_at+make_interval(secs => :age)>clock_timestamp()"
            " FROM session_tokens WHERE id=:sid AND user_id=:u"
        ),
        {"sid": actor.id, "u": actor.user_id, "age": settings.SESSION_MAX_AGE_SECONDS},
    ):
        raise TenantResolutionError("expired_session")


async def _member(tx, actor, workspace_id, floor="member"):
    # A role edit, suspension or member removal must serialize with delivery.
    await tx.execute(
        text("SELECT id FROM workspaces WHERE id=:ws FOR SHARE"), {"ws": workspace_id}
    )
    await tx.execute(
        text(
            "SELECT user_id FROM workspace_members WHERE workspace_id=:ws AND user_id=:u FOR SHARE"
        ),
        {"ws": workspace_id, "u": actor.user_id},
    )
    await reads.active_workspace_for(tx, workspace_id, actor.user_id, floor)


class PostgresAccess:
    def __init__(self, engine, *, clients: frozenset[Client]):
        self.engine = engine
        self.clients = frozenset(clients)

    @asynccontextmanager
    async def _tenant(self, actor, workspace_id):
        async with uow.unit_of_work(
            self.engine,
            workspace_id,
            actor_kind="user",
            actor_user_id=actor.user_id,
            lock_timeout="2s",
        ).begin() as tx:
            await _guard(tx)
            yield tx

    @asynccontextmanager
    async def tenant(self, grant: Selection):
        actor = sessions.Session(grant.session_id, grant.user_id)
        async with self._tenant(actor, grant.workspace_id) as tx:
            await tx.execute(text("SET TRANSACTION READ ONLY"))
            yield tx

    async def begin_setup(
        self,
        actor: sessions.Session,
        workspace_id: str,
        client: Client,
        scopes: frozenset[str],
    ) -> Selection:
        if client not in self.clients or not _allowed(client, scopes):
            raise ValueError("Unsupported client or scope")
        async with self._tenant(actor, workspace_id) as tx:
            epoch = await _lock_person(tx, actor, create=True)
            await _member(tx, actor, workspace_id)
            await _check_time(tx, actor)
            row = await readers.row(
                tx,
                "INSERT INTO public.owner_read_connections"
                " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes)"
                " VALUES (:u,:ws,:sid,:epoch,:client,:audience,:resource,:scopes) RETURNING *",
                u=actor.user_id,
                ws=workspace_id,
                sid=actor.id,
                epoch=epoch,
                client=client.client_id,
                audience=client.audience,
                resource=client.resource,
                scopes=sorted(scopes),
            )
            return _selection(row)

    async def _locked(self, tx, actor, ws, ref, *, floor="member"):
        epoch = await _lock_person(tx, actor)
        if epoch is None:
            return None
        await _member(tx, actor, ws, floor)
        row = await readers.row(
            tx,
            "SELECT * FROM public.owner_read_connections"
            " WHERE id=:id AND user_id=:u AND workspace_id=:ws AND session_id=:sid"
            " AND epoch=:epoch AND revoked_at IS NULL FOR UPDATE",
            id=ref,
            u=actor.user_id,
            ws=ws,
            sid=actor.id,
            epoch=epoch,
        )
        await _check_time(tx, actor)
        if row:
            selected = _selection(row)
            if selected.client in self.clients and _allowed(
                selected.client, selected.scopes
            ):
                return row
        return None

    async def bind(
        self,
        actor: sessions.Session,
        selected: Selection,
        *,
        digest: str,
        scopes: frozenset[str] | None = None,
    ) -> Selection | None:
        """Commit one consent or session-authorized rotation. No OAuth exchange.

        The reviewed snapshot must match exactly. Rotation can remove scopes.
        Any expansion needs a new selection. Only a trusted issuer supplies
        the hash of a fresh handle, never a client-supplied credential.
        """
        scopes = selected.scopes if scopes is None else scopes
        if not scopes or not scopes <= selected.scopes:
            return None
        async with self._tenant(actor, selected.workspace_id) as tx:
            row = await self._locked(tx, actor, selected.workspace_id, selected.ref)
            if not row or _selection(row) != selected:
                return None
            reserved = await tx.execute(
                text(
                    "INSERT INTO public.owner_read_issued(digest) SELECT :digest FROM public.owner_read_connections"
                    " WHERE id=:id AND coalesce(expires_at,pending_until)>clock_timestamp()"
                    " ON CONFLICT DO NOTHING"
                ),
                {"id": selected.ref, "digest": digest},
            )
            if reserved.rowcount != 1:
                return None
            await _check_time(tx, actor)
            bound = await readers.row(
                tx,
                "UPDATE public.owner_read_connections SET generation=generation+1,"
                " scopes=:scopes,access_hash=:digest,"
                " approved_at=coalesce(approved_at,clock_timestamp()),"
                " expires_at=coalesce(expires_at,clock_timestamp()+interval '30 days'),"
                " access_until=least(expires_at,clock_timestamp()+interval '15 minutes')"
                " WHERE id=:id AND coalesce(expires_at,pending_until)>clock_timestamp()"
                " RETURNING *",
                scopes=sorted(scopes),
                digest=digest,
                id=selected.ref,
            )
            return _selection(bound) if bound else None

    async def revoke(
        self, actor: sessions.Session, workspace_id: str, ref: str
    ) -> bool:
        """Session-only, idempotent, and limited by both RLS keys."""
        async with self._tenant(actor, workspace_id) as tx:
            if await _lock_person(tx, actor) is None:
                return False
            await _member(tx, actor, workspace_id)
            row = await readers.row(
                tx,
                "SELECT id FROM public.owner_read_connections WHERE id=:id AND user_id=:u"
                " AND workspace_id=:ws FOR UPDATE",
                id=ref,
                u=actor.user_id,
                ws=workspace_id,
            )
            await _check_time(tx, actor)
            if row:
                await tx.execute(
                    text(
                        "UPDATE public.owner_read_connections SET revoked_at=clock_timestamp(),"
                        " generation=generation+CASE WHEN approved_at IS NULL THEN 0 ELSE 1 END"
                        " WHERE id=:id AND revoked_at IS NULL"
                    ),
                    {"id": ref},
                )
            return row is not None

    async def stop(self, actor: sessions.Session) -> None:
        # An actor-only auth-plane update needs no tenant enumeration.
        async with self.engine.begin() as tx:
            await _guard(tx)
            await tx.execute(text("SET LOCAL lock_timeout='2s'"))
            await _lock_session(tx, actor)
            await _advance_epoch(tx, actor.user_id)
            await _check_time(tx, actor)

    async def describe(self, actor: sessions.Session, workspace_id: str, ref: str):
        """Read back one management decision. No bearer, digest or result content."""
        async with self._tenant(actor, workspace_id) as tx:
            epoch = await _lock_person(tx, actor)
            if epoch is None:
                return None
            await _member(tx, actor, workspace_id)
            status = await readers.row(
                tx,
                "SELECT c.workspace_ref,c.client_id,c.audience,c.scopes,"
                " c.first_read_at,c.last_read_at,"
                " least(coalesce(c.access_until,c.pending_until),s.expires_at,"
                " s.created_at+make_interval(secs => :age)) AS expires_at,"
                " CASE WHEN c.epoch<>:epoch OR c.revoked_at IS NOT NULL OR s.revoked_at IS NOT NULL THEN 'revoked'"
                " WHEN least(coalesce(c.access_until,c.pending_until),s.expires_at,"
                " s.created_at+make_interval(secs => :age))<=clock_timestamp() THEN 'expired'"
                " WHEN c.approved_at IS NULL THEN 'pending'"
                " WHEN c.last_read_at IS NULL THEN 'unverified' ELSE 'verified' END AS state"
                " FROM public.owner_read_connections c JOIN session_tokens s"
                " ON s.id=c.session_id AND s.user_id=c.user_id"
                " WHERE c.id=:id AND c.workspace_id=:ws AND c.user_id=:u",
                epoch=epoch,
                age=settings.SESSION_MAX_AGE_SECONDS,
                id=ref,
                ws=workspace_id,
                u=actor.user_id,
            )
            await _check_time(tx, actor)
            return status

    async def resolve(self, bearer, audience, resource) -> Selection | None:
        digest = handle_hash(bearer)
        async with self.engine.begin() as tx:
            await _guard(tx)
            route = await readers.row(
                tx,
                "SELECT * FROM public.fn_owner_read_route(:h,:a,:r)",
                h=digest,
                a=audience,
                r=resource,
            )
        if not route:
            return None
        actor = sessions.Session(str(route["session_id"]), str(route["user_id"]))
        ws = str(route["workspace_id"])
        try:
            async with self._tenant(actor, ws) as tx:
                row = await self._locked(tx, actor, ws, str(route["id"]))
                if (
                    row
                    and row["access_hash"] == digest
                    and row["audience"] == audience
                    and row["resource"] == resource
                    and await self._unexpired(tx, row["id"])
                ):
                    return _selection(row)
        except TenantResolutionError:
            return None
        return None

    @staticmethod
    async def _unexpired(tx, ref):
        return await tx.scalar(
            text(
                "SELECT access_until>clock_timestamp() AND expires_at>clock_timestamp()"
                " FROM public.owner_read_connections WHERE id=:id"
            ),
            {"id": ref},
        )

    async def finish(self, grant: Selection, operation: str, outcome: str) -> bool:
        # Commit is the delivery decision. An exception on flush or commit
        # propagates to the adapter, which withholds the prepared response.
        try:
            return await self._record(grant, operation, outcome)
        except _Expired:
            return False

    async def _record(self, grant, operation, outcome):
        spec = reads.BY_NAME.get(operation)
        if not spec and operation not in {"tools/list", "owner"}:
            return False
        if outcome != "ok":
            reads.failure(outcome)  # only canonical refusal codes can be recorded
        elif not spec and operation != "tools/list":
            return False
        actor = sessions.Session(grant.session_id, grant.user_id)
        async with self._tenant(actor, grant.workspace_id) as tx:
            row = await self._locked(
                tx,
                actor,
                grant.workspace_id,
                grant.ref,
                floor=spec.floor if spec else "member",
            )
            if (
                not row
                or _selection(row) != grant
                or not await self._unexpired(tx, grant.ref)
            ):
                return False
            if outcome == "ok" and spec:
                if (
                    spec.scope not in grant.scopes
                    or grant.client.audience not in spec.transports
                ):
                    return False
                await tx.execute(
                    text(
                        "UPDATE public.owner_read_connections SET first_read_at=coalesce(first_read_at,clock_timestamp()),"
                        " last_read_at=clock_timestamp() WHERE id=:id"
                    ),
                    {"id": grant.ref},
                )
            await tx.execute(
                text(
                    "INSERT INTO public.owner_read_calls"
                    " (connection_id,user_id,workspace_id,generation,operation,version,outcome)"
                    " VALUES (:id,:u,:ws,:gen,:op,:v,:result)"
                ),
                {
                    "id": grant.ref,
                    "u": grant.user_id,
                    "ws": grant.workspace_id,
                    "gen": grant.generation,
                    "op": operation,
                    "v": reads.VERSION,
                    "result": outcome,
                },
            )
            await _check_time(tx, actor)
            if not await self._unexpired(tx, grant.ref):
                raise _Expired
        return True

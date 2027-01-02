"""PostgreSQL access for owner reads.

Management takes an already authenticated web Session, never a caller's user ID.
An issuer supplies only a digest. The API composition supplies the
registrations and the sealed contracts for this deployment.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from uuid import UUID

from sqlalchemy import text

from src.config.settings import settings
from src.exceptions.tenancy import RecentSigninRequired, TenantResolutionError
from src.services.target import (
    owner_change_contract as changes,
    owner_inspection,
    owner_reads as reads,
    readers,
    service_tokens,
    sessions,
)
from src.services.target.owner_access import Enrollment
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
    contract: str = "sd2"


def handle_hash(handle: str) -> str:
    return sessions.token_hash("owner-read.v1\0" + handle)


def _decode_registration(row):
    """Expose the public OAuth ID and the contract actually selected at review.

    The immutable client_id column and the exchange lookup bind a registration.
    A colon cannot occur in a public client ID. Unprefixed registrations keep
    their original identity and wire shape, including during rolling deploys.
    """
    if row and row["client_id"].startswith(("sd3:", "sd4:", "sd5:", "sd6:")):
        row["contract"], row["client_id"] = row["client_id"].split(":", 1)
    return row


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
        row.get("contract", "sd2"),
    )


def catalog_scopes(audience):
    return frozenset(op.scope for op in reads.CATALOG if audience in op.transports)


def permitted_scopes(audience, enrollment):
    if not enrollment or not enrollment.extensions:
        return catalog_scopes(audience)
    scopes = frozenset(
        op.scope
        for version in enrollment.contracts
        for op in reads.catalog_for_contract(version)[0]
        if audience in op.transports
    )
    return scopes | {changes.PUBLISHING} if "sd6" in enrollment.contracts else scopes


def _requires_owner(contract, scopes):
    # An inspection registration stays owner-only through every rotation.
    # Earlier readiness grants keep their existing scope-based role floor.
    return contract in {"sd5", "sd6"} or (
        contract == "sd4" and reads.READINESS_SCOPE in scopes
    )


def _registration(client_id, contract):
    return client_id if contract == "sd2" else f"{contract}:{client_id}"


class _EnrollmentClosed(TenantResolutionError):
    """Refuse issuance like an ineligible selection and delivery like expired access."""


def require_handoff(deadline: float | None) -> None:
    """A successful commit can arrive too late to release the prepared answer."""
    if deadline is not None and time.monotonic() >= deadline:
        raise _EnrollmentClosed("not_a_member")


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
            " AND row_security_active('public.owner_read_exchanges')"
            " AND row_security_active('public.owner_read_refreshes')"
            " AND row_security_active('public.owner_read_retirements')"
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
    return await _lock_epoch(tx, actor, create=create)


async def _lock_epoch(tx, actor, *, create):
    if create:
        await _ensure_person(tx, actor.user_id)
    return await tx.scalar(
        text("SELECT epoch FROM public.owner_read_people WHERE user_id=:u FOR SHARE"),
        {"u": actor.user_id},
    )


def _operation_time(operation_id):
    if not re.fullmatch(r"[0-9]{13}\.[a-f0-9-]{36}", operation_id):
        raise ValueError("Invalid operation")
    stamp, nonce = operation_id.split(".")
    if str(UUID(nonce, version=4)) != nonce:
        raise ValueError("Invalid operation")
    return int(stamp)


async def _receipt(tx, actor, operation_id):
    return await readers.row(
        tx,
        "SELECT operation_id,true AS stopped,retired_at FROM public.owner_read_retirements"
        " WHERE user_id=:u AND operation_id=:op AND retired_at>clock_timestamp()-interval '720 hours'",
        u=actor.user_id,
        op=operation_id,
    )


async def _advance_epoch(tx, user_id, operation_id=""):
    # The caller holds the authenticated session row(s). Never lock the epoch
    # for share before updating it, even for two concurrent stop requests.
    await tx.execute(
        text("SELECT set_config('app.actor_user_id',:u,true)"), {"u": user_id}
    )
    await tx.execute(
        text("SELECT set_config('app.owner_stop_id',:operation,true)"),
        {"operation": operation_id},
    )
    await _ensure_person(tx, user_id)
    result = await tx.execute(
        text("UPDATE public.owner_read_people SET epoch=epoch+1 WHERE user_id=:u"),
        {"u": user_id},
    )
    if result.rowcount != 1:
        raise TenantResolutionError("invalid_session")


async def lock_personal_mint(tx, actor: sessions.Session, *, role: str) -> None:
    """Hold the session and the shared epoch lock through the token INSERT.

    The epoch orders mint against everywhere sign-out, including a new
    session outside its UPDATE snapshot. Delegated stop never expires an
    API token. Neither the session nor its age comes from the mint body.
    """
    await _guard(tx)
    await tx.execute(text("SET LOCAL lock_timeout='2s'"))
    await tx.execute(
        text("SELECT set_config('app.actor_user_id',:u,true)"),
        {"u": actor.user_id},
    )
    created = await sessions.hold_for_mint(
        tx, session_id=actor.id, user_id=actor.user_id
    )
    if await _lock_epoch(tx, actor, create=True) is None:
        raise TenantResolutionError("invalid_session")
    await _check_time(tx, actor)
    if role == "operator" and not sessions.recent_signin(
        created, await tx.scalar(text("SELECT clock_timestamp()"))
    ):
        raise RecentSigninRequired(
            "recent_signin_required", "sign in again to mint an operator token"
        )


@dataclass(frozen=True)
class SignOutCounts:
    revoked: int = 0
    revoked_tokens: int = 0


async def sign_out_counts(tx, *, token_hash: str) -> SignOutCounts:
    """Retire sessions, delegated reads and personal API tokens together.

    Session revocation is the authority. Only a successful revocation may
    retire selections made by sessions outside the UPDATE's snapshot.
    """
    await tx.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
    await _guard(tx)
    await tx.execute(text("SET LOCAL lock_timeout='2s'"))
    count, user = await sessions.retire_sessions(tx, token_hash=token_hash)
    if user is None:
        return SignOutCounts()
    await _advance_epoch(tx, user)
    removed = await service_tokens.revoke_all_for_user(tx, user_id=user)
    return SignOutCounts(count, removed)


async def _check_time(tx, actor):
    expires = await tx.scalar(
        text(
            "SELECT least(expires_at,created_at+make_interval(secs => :age))"
            " FROM session_tokens WHERE id=:sid AND user_id=:u AND revoked_at IS NULL"
            " AND expires_at>clock_timestamp()"
            " AND created_at+make_interval(secs => :age)>clock_timestamp()"
        ),
        {"sid": actor.id, "u": actor.user_id, "age": settings.SESSION_MAX_AGE_SECONDS},
    )
    if not expires:
        raise TenantResolutionError("expired_session")
    return expires


async def _member(tx, actor, workspace_id, floor="member"):
    # A role edit, suspension or member removal must serialize with delivery.
    await tx.execute(
        text("SELECT id FROM workspaces WHERE id=:ws FOR SHARE"), {"ws": workspace_id}
    )
    role = await tx.scalar(
        text(
            "SELECT role FROM workspace_members WHERE workspace_id=:ws AND user_id=:u FOR SHARE"
        ),
        {"ws": workspace_id, "u": actor.user_id},
    )
    await reads.active_workspace_for(tx, workspace_id, actor.user_id, floor)
    return role


async def _revoke_locked(tx, ref):
    await tx.execute(
        text(
            "UPDATE public.owner_read_connections SET revoked_at=clock_timestamp(),"
            " generation=generation+CASE WHEN approved_at IS NULL THEN 0 ELSE 1 END"
            " WHERE id=:id AND revoked_at IS NULL"
        ),
        {"id": ref},
    )


class PostgresAccess:
    def __init__(
        self,
        engine,
        *,
        clients: frozenset[Client] | Mapping[Client, frozenset[str]],
        enrollment: Enrollment | None = None,
        past_posts_capability=None,
        past_posts_preview=None,
        email_sender=None,
    ):
        self.email_sender = email_sender
        self.engine = engine
        self.enrollment = enrollment
        self.past_posts_capability = past_posts_capability
        self.past_posts_preview = past_posts_preview
        # Synthetic storage fixtures retain their unprefixed registrations.
        contracts = enrollment.contracts if enrollment else ("sd2",)
        self.catalogs = {
            version: MappingProxyType(
                reads.catalog_for_contract(version if enrollment else "sd3")[1]
            )
            for version in contracts
        }
        # The storage-only fixture passes a set. The installed adapters also
        # enforce each registration's current ceiling at resolution and delivery.
        self.clients = MappingProxyType(
            {
                c: permitted_scopes(c.audience, enrollment) & clients[c]
                if isinstance(clients, Mapping)
                else permitted_scopes(c.audience, enrollment)
                for c in clients
            }
        )

    def operations_for(self, grant: Selection):
        return self.catalogs[grant.contract]

    def registrations(self, client_id: str):
        return {_registration(client_id, version): version for version in self.catalogs}

    def _supported(self, row):
        # A renewal can narrow the grant. It cannot change the registration.
        operations = self.catalogs.get(row.get("contract", "sd2"))
        if operations is None:
            return False
        allowed = {
            op.scope for op in operations.values() if row["audience"] in op.transports
        }
        if row.get("contract") == "sd6":
            allowed.add(changes.PUBLISHING)
        return set(row["scopes"]) <= allowed

    def _allowed(self, client, scopes):
        return bool(scopes) and scopes <= self.clients.get(client, frozenset())

    def review_contract(self, client, scopes):
        """Only fresh consent selects a registration. Never upgrade implicitly."""
        if not self._allowed(client, scopes):
            return None
        if reads.MEDIA_SCOPE in scopes and reads.HISTORY_SCOPE not in scopes:
            return None
        if changes.REVIEW_MEDIA in scopes and changes.PUBLISH not in scopes:
            return None
        if scopes & changes.PERMISSIONS:
            return (
                "sd6" if "sd6" in self.catalogs and reads.can_manage(scopes) else None
            )
        if scopes <= catalog_scopes(client.audience):
            return self.enrollment.contract if self.enrollment else "sd2"
        if scopes & {
            reads.SETTINGS_SCOPE,
            reads.HISTORY_SCOPE,
            reads.INSIGHTS_SCOPE,
            reads.CONTROLS_SCOPE,
        }:
            return "sd5" if "sd5" in self.catalogs else None
        if "sd4" in self.catalogs and reads.READINESS_SCOPE in scopes:
            return "sd4"
        return None

    @asynccontextmanager
    async def _tenant(self, actor, workspace_id, *, snapshot=False):
        engine = self.engine
        if snapshot:
            engine = engine.execution_options(isolation_level="REPEATABLE READ")
        async with uow.unit_of_work(
            engine,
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
        readiness = reads.READINESS_SCOPE in grant.scopes
        insights = reads.INSIGHTS_SCOPE in grant.scopes
        controls = reads.CONTROLS_SCOPE in grant.scopes
        history = (
            grant.contract in {"sd5", "sd6"} and reads.HISTORY_SCOPE in grant.scopes
        )
        async with self._tenant(
            actor,
            grant.workspace_id,
            snapshot=readiness or history or insights or controls,
        ) as tx:
            await tx.execute(text("SET TRANSACTION READ ONLY"))
            if insights and not await tx.scalar(
                text("SELECT row_security_active('public.user_identities')")
            ):
                raise PermissionError("Insights require restricted ingress")
            if controls and not await tx.scalar(
                text(
                    "SELECT row_security_active('public.workspace_members')"
                    " AND row_security_active('public.workspace_invitations')"
                    " AND row_security_active('public.channel_bindings')"
                    " AND row_security_active('public.ig_accounts')"
                    " AND row_security_active('public.oauth_credentials')"
                    " AND row_security_active('public.users')"
                )
            ):
                raise PermissionError("Private controls require restricted ingress")
            if readiness or insights:
                if not await tx.scalar(
                    text(
                        "SELECT row_security_active('public.ig_accounts')"
                        " AND row_security_active('public.oauth_credentials')"
                        " AND row_security_active('public.media_sources')"
                        " AND row_security_active('public.media_source_destinations')"
                        " AND row_security_active('public.category_post_case_mix')"
                        " AND row_security_active('public.media_items')"
                        " AND row_security_active('public.post_locks')"
                        " AND row_security_active('public.audit_events')"
                        " AND row_security_active('public.instagram_past_posts_generations')"
                        " AND row_security_active('public.instagram_source_policies')"
                        " AND row_security_active('public.instagram_media_index')"
                        " AND row_security_active('public.instagram_media_assets')"
                    )
                ):
                    raise PermissionError("Readiness requires restricted ingress")
                tx.info["past_posts_capability"] = self.past_posts_capability
            elif history and not await tx.scalar(
                text("SELECT row_security_active('public.audit_events')")
            ):
                raise PermissionError("Story history requires restricted ingress")
            yield tx

    async def story_review(self, actor, workspace_id, review_ref):
        """The signed-in owner may resolve one current Story in the same grant.

        A fragment locates a row within the bounded history. Never redirect to
        a library item or expose content that may have changed since posting.
        """
        if not re.fullmatch(r"[a-f0-9]{64}", review_ref):
            raise TenantResolutionError("not_a_member")
        async with self._tenant(actor, workspace_id, snapshot=True) as tx:
            await tx.execute(text("SET TRANSACTION READ ONLY"))
            await reads.active_workspace_for(tx, workspace_id, actor.user_id, "owner")
            if not await tx.scalar(
                text("SELECT row_security_active('public.audit_events')")
            ):
                raise TenantResolutionError("not_a_member")
            row = await readers.row(
                tx,
                "SELECT * FROM public.owner_read_connections WHERE user_id=:u AND workspace_id=:ws"
                " AND revoked_at IS NULL AND approved_at IS NOT NULL AND expires_at>clock_timestamp()"
                " AND substr(encode(sha256(convert_to(workspace_ref,'UTF8')),'hex'),1,32)=:prefix",
                u=actor.user_id,
                ws=workspace_id,
                prefix=review_ref[:32],
            )
            if not row:
                raise TenantResolutionError("not_a_member")
            grant = _selection(_decode_registration(row))
            if (
                grant.contract not in ("sd5", "sd6")
                or reads.HISTORY_SCOPE not in grant.scopes
            ):
                raise TenantResolutionError("not_a_member")
            records, _ = await owner_inspection.recent(
                tx,
                workspace_id,
                workspace_ref=grant.workspace_ref,
                offset=0,
                limit=reads.HORIZON,
            )
            selected = next(
                (
                    r
                    for r in records
                    if r["review_url"] == owner_inspection.REVIEW_PAGE + review_ref
                ),
                None,
            )
            if selected is None:
                raise TenantResolutionError("not_a_member")
        # Recheck the originating session and the browser session at delivery.
        # A short-lived access token need not be presented by the browser.
        origin = sessions.Session(grant.session_id, grant.user_id)
        async with self._tenant(actor, workspace_id) as tx:
            for session in sorted({actor, origin}, key=lambda s: s.id):
                await _lock_session(tx, session)
            locked = await self._locked(
                tx, origin, workspace_id, grant.ref, floor="owner"
            )
            if not locked or _selection(locked) != grant:
                raise TenantResolutionError("not_a_member")
            expires = min(
                locked["expires_at"],
                await _check_time(tx, actor),
                await _check_time(tx, origin),
            )
            deadline = await self.check_window(
                tx, locked, issuing=False, expires=expires
            )
        require_handoff(deadline)
        return reads.RecentStory.model_validate(selected).model_dump(
            mode="json"
        ), deadline

    async def check_window(self, tx, row, *, issuing, expires=None) -> float | None:
        enrollment = self.enrollment
        if enrollment is None and expires is None:
            return None
        # Start before the query so neither a slow clock sample nor a slow
        # COMMIT can extend the remaining budget measured by PostgreSQL.
        started = time.monotonic()
        now = await tx.scalar(text("SELECT clock_timestamp()"))
        if enrollment is not None:
            if not self._supported(row):
                raise _EnrollmentClosed("not_a_member")
            if not enrollment.permits(
                row["user_id"],
                row["workspace_id"],
                row["client_id"],
                created_at=row["created_at"],
                now=now,
                issuing=issuing,
            ):
                raise _EnrollmentClosed("not_a_member")
            cutoff = enrollment.cutoff(issuing=issuing)
            if cutoff is not None:
                expires = min(expires, cutoff) if expires is not None else cutoff
        if expires is None:
            return None
        deadline = started + (expires - now).total_seconds()
        require_handoff(deadline)
        return deadline

    async def eligible_clients(self, actor, workspace_id):
        # Management stays available without a workspace or open enrollment.
        if self.enrollment is None or workspace_id is None:
            return set(), ()
        async with self._tenant(actor, workspace_id) as tx:
            await _lock_session(tx, actor)
            role = await _member(tx, actor, workspace_id)
            await _check_time(tx, actor)
            now = await tx.scalar(text("SELECT clock_timestamp()"))
            # The profile gives all displayed clients the same setup choices.
            # Omit a restricted registration that cannot request that set.
            offer = self.enrollment if role == "owner" else None
            allowed = {
                c.client_id
                for c in self.clients
                if self.clients[c]
                and permitted_scopes(c.audience, offer) <= self.clients[c]
                and self.enrollment.permits(
                    actor.user_id,
                    workspace_id,
                    c.client_id,
                    created_at=now,
                    now=now,
                    issuing=True,
                )
            }
            contracts = (
                self.enrollment.contracts
                if role == "owner"
                else (self.enrollment.contract,)
            )
            return allowed, contracts if allowed else ()

    async def begin_setup(
        self,
        actor: sessions.Session,
        workspace_id: str,
        client: Client,
        scopes: frozenset[str],
    ) -> Selection:
        async with self._tenant(actor, workspace_id) as tx:
            row = await self.begin_setup_in(tx, actor, workspace_id, client, scopes)
            return _selection(row)

    async def begin_setup_in(self, tx, actor, workspace_id, client, scopes):
        """Create the selection in the same transaction as the issuer review."""
        contract = self.review_contract(client, scopes)
        if contract is None:
            raise ValueError("Unsupported client or scope")
        epoch = await _lock_person(tx, actor, create=True)
        floor = "owner" if _requires_owner(contract, scopes) else "member"
        await _member(tx, actor, workspace_id, floor)
        end = await _check_time(tx, actor)
        if self.enrollment is not None:
            now = await tx.scalar(text("SELECT clock_timestamp()"))
            if not self.enrollment.permits(
                actor.user_id,
                workspace_id,
                client.client_id,
                created_at=now,
                now=now,
                issuing=True,
            ):
                raise TenantResolutionError("not_a_member")
            if self.enrollment.issue_until is not None:
                end = min(end, self.enrollment.issue_until)
        row = await readers.row(
            tx,
            "INSERT INTO public.owner_read_connections"
            " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes,pending_until)"
            " VALUES (:u,:ws,:sid,:epoch,:client,:audience,:resource,:scopes,least(:end_at,clock_timestamp()+interval '10 minutes')) RETURNING *",
            u=actor.user_id,
            ws=workspace_id,
            sid=actor.id,
            epoch=epoch,
            client=_registration(client.client_id, contract),
            audience=client.audience,
            resource=client.resource,
            scopes=sorted(scopes),
            end_at=end,
        )
        return _decode_registration(row)

    async def _locked(self, tx, actor, ws, ref, *, floor="member"):
        epoch = await _lock_person(tx, actor)
        if epoch is None:
            return None
        role = await _member(tx, actor, ws, floor)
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
            _decode_registration(row)
            await self.check_window(tx, row, issuing=False)
            selected = _selection(row)
            if _requires_owner(selected.contract, selected.scopes) and role != "owner":
                raise TenantResolutionError("insufficient_role")
            if self._allowed(selected.client, selected.scopes):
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
            bound = await self.bind_in(tx, actor, row, digest=digest, scopes=scopes)
            return _selection(bound) if bound else None

    async def bind_in(self, tx, actor, row, *, digest, scopes):
        """Bind the locked selection, without committing the exchange early."""
        if not scopes or not scopes <= frozenset(row["scopes"]):
            return None
        reserved = await tx.execute(
            text(
                "INSERT INTO public.owner_read_issued(digest) SELECT :digest FROM public.owner_read_connections"
                " WHERE id=:id AND coalesce(expires_at,pending_until)>clock_timestamp()"
                " ON CONFLICT DO NOTHING"
            ),
            {"id": row["id"], "digest": digest},
        )
        if reserved.rowcount != 1:
            return None
        end = await _check_time(tx, actor)
        if self.enrollment is not None:
            await self.check_window(tx, row, issuing=True)
            if self.enrollment.read_until is not None:
                end = min(end, self.enrollment.read_until)
        bound = await readers.row(
            tx,
            "UPDATE public.owner_read_connections SET generation=generation+1,"
            " scopes=:scopes,access_hash=:digest,"
            " approved_at=coalesce(approved_at,clock_timestamp()),"
            " expires_at=coalesce(expires_at,least(:end_at,clock_timestamp()+interval '720 hours')),"
            " access_until=least(:end_at,expires_at,clock_timestamp()+interval '15 minutes')"
            " WHERE id=:id AND coalesce(expires_at,pending_until)>clock_timestamp()"
            " RETURNING *",
            scopes=sorted(scopes),
            digest=digest,
            id=row["id"],
            end_at=end,
        )
        return _decode_registration(bound)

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
                await _revoke_locked(tx, ref)
            return row is not None

    @asynccontextmanager
    async def _personal(self, actor):
        # Neither withdrawal nor recovery enumerates a member's workspaces.
        async with self.engine.begin() as tx:
            await _guard(tx)
            await tx.execute(text("SET LOCAL lock_timeout='2s'"))
            await _lock_session(tx, actor)
            await tx.execute(
                text("SELECT set_config('app.actor_user_id',:u,true)"),
                {"u": actor.user_id},
            )
            yield tx
            await _check_time(tx, actor)

    async def stop(self, actor: sessions.Session, operation_id: str | None = None):
        async with self._personal(actor) as tx:
            if operation_id is not None:
                stamp = _operation_time(operation_id)
                await _ensure_person(tx, actor.user_id)
                # Concurrent duplicates must see the winner's receipt before
                # considering a new advance, even if consent has since resumed.
                await tx.execute(
                    text(
                        "SELECT epoch FROM public.owner_read_people WHERE user_id=:u FOR UPDATE"
                    ),
                    {"u": actor.user_id},
                )
                receipt = await _receipt(tx, actor, operation_id)
                if receipt:
                    return receipt
                now = await tx.scalar(
                    text("SELECT extract(epoch FROM clock_timestamp()) * 1000")
                )
                if abs(now - stamp) > 300_000:
                    raise ValueError("Stale operation")
            await _advance_epoch(tx, actor.user_id, operation_id or "")
            if operation_id is not None:
                receipt = await _receipt(tx, actor, operation_id)
                if not receipt:
                    raise RuntimeError("Missing retirement")
                return receipt

    async def stop_status(self, actor: sessions.Session, operation_id: str):
        _operation_time(operation_id)
        async with self._personal(actor) as tx:
            return await _receipt(tx, actor, operation_id)

    async def describe(self, actor: sessions.Session, workspace_id: str, ref: str):
        rows = await self._statuses(actor, workspace_id, ref=ref)
        return rows[0] if rows else None

    async def list_connections(
        self, actor: sessions.Session, workspace_id: str, cursor=None
    ):
        if cursor is not None and str(UUID(cursor)) != cursor:
            raise ValueError("Invalid cursor")
        rows = await self._statuses(actor, workspace_id, cursor=cursor)
        return {
            "connections": rows[:20],
            "next_cursor": rows[19]["connection_ref"] if len(rows) > 20 else None,
        }

    async def _statuses(self, actor, workspace_id, *, ref=None, cursor=None):
        """Report the family deadline separately from the renewable access clock."""
        async with self._tenant(actor, workspace_id) as tx:
            epoch = await _lock_person(tx, actor)
            role = await _member(tx, actor, workspace_id)
            page = await readers.rows(
                tx,
                """
                SELECT c.id::text AS connection_ref, c.workspace_ref,c.client_id,c.created_at,
                       c.audience,c.resource,c.scopes,c.first_read_at,c.last_read_at,
                       least(lifetime.deadline,c.revoked_at,s.revoked_at,r.retired_at) AS expires_at,
                       c.access_until,
                       CASE WHEN least(c.revoked_at,s.revoked_at,r.retired_at) <= lifetime.deadline
                                 OR (c.epoch<>:epoch AND r.retired_at IS NULL) THEN 'revoked'
                            WHEN lifetime.deadline <= clock_timestamp() THEN 'expired'
                            WHEN c.approved_at IS NULL THEN 'pending'
                            WHEN c.last_read_at IS NULL THEN 'unverified'
                            ELSE 'verified' END AS state
                FROM public.owner_read_connections c
                JOIN session_tokens s ON s.id=c.session_id AND s.user_id=c.user_id
                LEFT JOIN public.owner_read_exchanges x ON x.connection_id=c.id
                LEFT JOIN public.owner_read_retirements r ON r.user_id=c.user_id AND r.epoch=c.epoch
                CROSS JOIN LATERAL (SELECT least(coalesce(c.expires_at,least(c.pending_until,x.code_until)),
                                    s.expires_at,s.created_at+make_interval(secs => :age)) AS deadline) lifetime
                WHERE c.workspace_id=:ws AND c.user_id=:u
                  AND (CAST(:ref AS uuid) IS NULL OR c.id=:ref)
                  AND (CAST(:cursor AS uuid) IS NULL OR (c.created_at,c.id) < (
                     SELECT previous.created_at,previous.id FROM public.owner_read_connections previous
                     WHERE previous.id=:cursor AND previous.user_id=:u AND previous.workspace_id=:ws))
                ORDER BY c.created_at DESC,c.id DESC LIMIT 21
                """,
                u=actor.user_id,
                ws=workspace_id,
                epoch=epoch,
                age=settings.SESSION_MAX_AGE_SECONDS,
                ref=ref,
                cursor=cursor,
            )
            await _check_time(tx, actor)
            now = (
                await tx.scalar(text("SELECT clock_timestamp()"))
                if self.enrollment
                else None
            )
            for row in page:
                _decode_registration(row)
                created = row.pop("created_at")
                if self.enrollment and row["state"] not in ("expired", "revoked"):
                    self._project_window(
                        row, actor.user_id, workspace_id, created, now, role
                    )
            return page

    def _project_window(self, row, user_id, workspace_id, created, now, role):
        """Blocked grants remain revocable. Keep their historical verification."""
        enrollment = self.enrollment
        pending = row["state"] == "pending"
        client = Client(row["client_id"], row["audience"], row["resource"])
        scopes = frozenset(row["scopes"])
        if (
            not self._supported(row)
            or (_requires_owner(row.get("contract", "sd2"), scopes) and role != "owner")
            or not self._allowed(client, scopes)
            or not enrollment.permits(
                user_id,
                workspace_id,
                client.client_id,
                created_at=created,
                now=now,
                issuing=pending,
            )
        ):
            row["state"] = "blocked"
            return
        deadline = enrollment.cutoff(issuing=pending)
        if deadline is None:
            return
        # After enrollment closes, access may continue only until the current
        # bearer expires. A pending selection needs issuance to complete.
        if row["access_until"] is not None:
            row["access_until"] = min(row["access_until"], deadline)
            if now >= enrollment.issue_until:
                deadline = row["access_until"]
        row["expires_at"] = min(row["expires_at"], deadline)
        if row["expires_at"] <= now:
            row["state"] = "expired"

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
                    selected = _selection(row)
                    handoff = await self.check_window(
                        tx, row, issuing=False, expires=row["access_until"]
                    )
                else:
                    return None
            require_handoff(handoff)
            return selected
        except TenantResolutionError:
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

    async def finish(
        self, grant: Selection, operation: str, outcome: str, *, preview=None
    ) -> bool | reads.Handoff:
        # Delivery requires both successful commit and time left on handoff.
        # Flush or commit errors propagate and the adapter withholds the result.
        try:
            return await self._record(grant, operation, outcome, preview=preview)
        except (_Expired, _EnrollmentClosed):
            return False

    async def _record(self, grant, operation, outcome, *, preview=None):
        spec = self.operations_for(grant).get(operation)
        if not spec and operation not in {"tools/list", "owner"}:
            return False
        if outcome != "ok":
            reads.failure(outcome)  # only canonical refusal codes can be recorded
        elif not spec and operation != "tools/list":
            return False
        actor = sessions.Session(grant.session_id, grant.user_id)
        async with self._tenant(actor, grant.workspace_id) as tx:
            if preview is not None:
                from src.services.target import source_state

                if (
                    not spec
                    or not spec.attachment
                    or outcome != "ok"
                    or await _lock_person(tx, actor) != grant.epoch
                ):
                    return False
                await source_state.lock_workspace_sources(
                    tx, workspace_id=grant.workspace_id
                )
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
                    not spec.visible(grant.scopes)
                    or grant.client.audience not in spec.transports
                ):
                    return False
            allow_attachment = preview is not None and await preview.current(
                tx, grant, self.past_posts_preview
            )
            audit_id = await tx.scalar(
                text(
                    "INSERT INTO public.owner_read_calls"
                    " (connection_id,user_id,workspace_id,generation,operation,version,outcome)"
                    " VALUES (:id,:u,:ws,:gen,:op,:v,:result) RETURNING id"
                ),
                {
                    "id": grant.ref,
                    "u": grant.user_id,
                    "ws": grant.workspace_id,
                    "gen": grant.generation,
                    "op": operation,
                    "v": spec.version if spec else reads.VERSION,
                    "result": outcome,
                },
            )
            session_end = await _check_time(tx, actor)
            if allow_attachment and operation == "review_image":
                session_end = min(session_end, preview.expires_at)
            if not await self._unexpired(tx, grant.ref):
                raise _Expired
            handoff = await self.check_window(
                tx,
                row,
                issuing=False,
                expires=min(session_end, row["access_until"], row["expires_at"]),
            )
        require_handoff(handoff)
        if outcome != "ok" or not spec or spec.mutation:
            return reads.Handoff(handoff)

        async def verified():
            # Only the original audit can supply the timestamp. Concurrent
            # responses can finish in either order. This records a historical
            # event without restoring an expired or withdrawn authorization.
            async with self._tenant(actor, grant.workspace_id) as tx:
                await tx.execute(
                    text(
                        "UPDATE public.owner_read_connections c"
                        " SET first_read_at=least(c.first_read_at,a.occurred_at),"
                        " last_read_at=greatest(c.last_read_at,a.occurred_at)"
                        " FROM public.owner_read_calls a"
                        " WHERE a.id=:audit AND a.outcome='ok' AND c.id=:id"
                        " AND c.id=a.connection_id AND c.user_id=a.user_id"
                        " AND c.workspace_id=a.workspace_id AND c.generation=a.generation"
                    ),
                    {"audit": audit_id, "id": grant.ref},
                )

        return reads.Handoff(handoff, verified, allow_attachment=allow_attachment)

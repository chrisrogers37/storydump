"""The async unit of work.

The transaction substrate the target tier runs on. Three things
live here because they are one contract, not three: the async engine, the
tenant-scoped unit of work, and the transaction-per-checkpoint discipline that
the egress floor enforces from the other side.

## `max_overflow` is pinned to 0

The inequality counts `pool_size + max_overflow`, and `max_overflow` is pinned
to 0 — because a pool slot is an asyncio task rather than a connection,
`pool_size` is already sized for the spike case, so overflow un-bounds the
invariant for nothing. The invariant it protects:

    Σ(replica × (pool + overflow)) = 3×(10+0) + 2×(10+0) = 50 ≥ peak DB-active tasks

Pinning the async engine to the seam constant, never to a setting, is what
keeps the target substrate correct whatever the environment says,
and the gate asserts the constant rather than trusting the config.

## The UoW is unconstructible without a tenant

Not "raises on use" — unconstructible. RLS reads `app.tenant_id`, so
a UoW that could exist without one would be a widened query waiting for a
caller, which is the failure this retires at the transaction layer.

**No role selection exists to make.** System
operations go through the `SECURITY DEFINER` doors, not through a
privileged UoW variant. So there is no `SYSTEM_SCOPE` analogue here and none
should be added — a cross-tenant door on this surface would bypass the doors
that exist precisely to be the audited way through.

## Transaction-per-checkpoint, enforced rather than documented

The rule: *"a database transaction never spans a provider call.
Pipelines run transaction-per-checkpoint — open, write the checkpoint/permit,
commit, then talk to the provider."* It is both the correctness seam (the
permit protocol depends on permit-commit-before-call) and the premise of the
connection arithmetic above.

Enforcement is a ContextVar flag, armed by `transaction_discipline()` for the
life of each transaction that enters it, which the egress floor checks before
any provider call.

**The flag is per-task, and that is the bound.** A call made directly inside
the transaction, from a task spawned inside it, or via ``asyncio.to_thread`` is
refused — those are the shapes the rule targets, where the connection is
genuinely held across the call. A task spawned *before* the transaction opened,
or work handed to ``run_in_executor`` with a fresh event loop, carries its own
context and is not seen. Those are not violations in the same sense (such a
task holds no connection of yours), but they are the edge: "ContextVar,
therefore per-task, therefore blind across an executor boundary".
"""

from __future__ import annotations

import asyncio
import contextvars
import errno
import socket
import ssl
from collections.abc import Mapping
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from typing import Optional

from sqlalchemy import URL, exc as sa_exc, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from src.config.db_url import (
    UnreadableUrl,
    is_ambiguous_url,
    is_pooled_host,
    pooled_endpoint_refusal,
    userinfo,
)
from src.config.settings import settings
from src.services.target.vocabulary import DATABASE_URL_VAR
from src.utils.logger import logger
from src.exceptions.base import StorydumpError

#: Seam value. Pinned, not configurable, not read from settings — see the
#: module docstring for why no overflow setting exists.
MAX_OVERFLOW_SEAM = 0

#: Seam value: 10 per replica, both lanes (`3×10 workers + 2×10 ingress`).
#: Pinned for the same reason the overflow is. Leaving HALF the inequality
#: configurable is a gap: with `pool_size` read from a setting, a production
#: override silently breaks `Σ(replica × (pool + overflow)) = 50` and no gate
#: can see it, because the test would read the same overridden value it is
#: meant to be checking.
POOL_SIZE_SEAM = 10

#: How long a caller waits for a connection before being told there is none.
#:
#: **This is the saturation policy, and pinning `max_overflow` to 0 is what
#: makes it one.** With burst capacity the SQLAlchemy default (30 s) is rarely
#: reached; with overflow at 0 the pool cannot burst, so every saturation
#: episode lands here.
#:
#: 30 s is pile-up, not the behaviour wanted
#: ("visible backpressure, slip-a-slot rather than pile-up"): on a bulk replica
#: with 50 task slots one episode parks up to 40 tasks for 30 s each, all still
#: holding their slots. It is also >= `EgressPolicy.total_budget_s`, so a job
#: could burn its entire provider budget waiting for a connection it never got
#: — the substrate outlasting its own callers' timeouts.
#:
#: 3 s is derived, not picked: it sits **below the shortest egress timeout
#: class** (`fast` = 5.0 s), so the substrate can never be the slowest thing in
#: a call; and it is far above the expected wait, since the load model puts
#: DB-active demand at ~2.5 against a pool of 10 — a wait of any length is
#: already the tail, so failing fast there defers work rather than losing it.
POOL_TIMEOUT_SEAM = 3.0
#: The INGRESS pool's wait — the API's saturation policy. A tap
#: that cannot get a connection within
#: this budget is answered "Busy — tap again" and not admitted, so the
#: tapper's spinner never outlives the budget and Telegram never redelivers a
#: storm; a message update is refused 503 before admission instead. Below the
#: worker's 3 s because the wait IS the user-visible latency here: the
#: tap must be answered within 2 s end to end, redelivery included.
INGRESS_POOL_TIMEOUT_SEAM = 1.0

#: Set explicitly to 300 alongside pre-ping: `pool_pre_ping` catches a
#: dead connection, and recycling runs IN ADDITION rather than at the -1
#: (never) default.
POOL_RECYCLE_SEAM = 300

#: True inside `transaction_discipline()` in this task. Read by the egress floor.
_IN_TRANSACTION: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "storydump_in_transaction", default=False
)


class TenantContextRequired(StorydumpError):
    """A unit of work was requested without a tenant. Never widened."""


class TransactionDisciplineError(StorydumpError):
    """A provider call was attempted inside an open transaction."""


def in_transaction() -> bool:
    """Whether this task is inside `transaction_discipline()`."""
    return _IN_TRANSACTION.get()


@contextmanager
def transaction_discipline():
    """Mark this task as holding an open transaction for the block, so the
    egress floor refuses a provider call made inside it.

    The flag is reset from its token in a `finally`, never by assignment: a
    bare reset would lose an outer block's value under nesting, and a leaked
    flag would make every later provider call in the task raise — a wrong-way
    failure that looks like the discipline working."""
    token = _IN_TRANSACTION.set(True)
    try:
        yield
    finally:
        _IN_TRANSACTION.reset(token)


def async_database_url(database: Optional[str] = None) -> str:
    """The asyncpg URL built from the `DB_*` settings — the TEST HARNESS's
    door, never a deployed root's.

    *database* overrides the database name only: the harness runs against the
    session-scoped test database rather than `settings.DB_NAME` — CI
    provisions `TEST_DB_NAME` and has no `DB_NAME` database at all, so a URL
    hardcoded to the latter passes locally (where a dev database happens to
    exist) and fails there. The deployed roots do not call this: they take
    `TARGET_DATABASE_URL` through `engine_url_from_env`, refusing without it.
    """
    # The user and password encoded (`src.config.db_url`), which SQLAlchemy
    # decodes back: pasted raw, one carrying `@`, `/` or `%` was misread.
    return (
        f"postgresql+asyncpg://{userinfo(settings.DB_USER, settings.DB_PASSWORD)}"
        f"{settings.DB_HOST}:{settings.DB_PORT}/{database or settings.DB_NAME}"
    )


def asyncpg_url(url: str) -> str:
    """A platform-shaped `postgresql://` URL made asyncpg-safe — the deploy door
    both roots share (worker and api), so the rewrite lives once
    (:func:`_asyncpg`, on SQLAlchemy's own reading of *url*)."""
    return _asyncpg(make_url(url))


def _asyncpg(parsed: URL) -> str:
    """*parsed* rendered for the asyncpg driver: `postgresql` becomes
    `postgresql+asyncpg` (a `postgresql+asyncpg` URL is left as it is, and
    works; any other scheme is left as it is, and fails at engine creation),
    every repeated query parameter, `host` among them, takes its last value,
    as libpq takes it, and the libpq-only `sslmode`/`channel_binding`
    parameters go (Neon appends both), `sslmode` becoming `ssl=` unless one is
    there. Everything else is SQLAlchemy's one reading of the URL, rendered
    back with each part encoded: a raw `/`, `?`, `#`, `[` or `]` or a
    compatibility character in a password is read as SQLAlchemy reads it.
    Query parameters render sorted."""
    query = {
        key: value[-1] if isinstance(value, tuple) else value
        for key, value in parsed.query.items()
    }
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    if sslmode and "ssl" not in query:
        query["ssl"] = sslmode
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+asyncpg")
    return parsed.set(query=query).render_as_string(hide_password=False)


def _hosts(parsed: URL) -> list[str]:
    """The hosts *parsed* names, read the way SQLAlchemy's asyncpg dialect
    hands them to asyncpg (``create_connect_args``): the ``host`` query value
    (a comma list), which replaces the authority's host, and the authority's
    host."""
    hosts = [
        part
        for value in parsed.normalized_query.get("host", ())
        for part in value.split(",")
        if part.strip()
    ]
    if parsed.host:
        hosts.append(parsed.host)
    return hosts


def _read(url: str) -> Optional[URL]:
    """SQLAlchemy's reading of *url*, or None for one it cannot read: one that
    carries a raw `@` besides the one before the host
    (`db_url.is_ambiguous_url`), part of whose password SQLAlchemy would read
    as the rest of the URL and asyncpg could quote; one `make_url` refuses,
    whose own error can quote part of it (its `int()` quotes the port); and
    one it reads into a database name carrying an `@`, which no door accepts.
    With one `@` at most, the name carries it only where SQLAlchemy read no
    user information, as after a raw `/` in the user, and then the name
    carries the password. The accepted cost: SQLAlchemy keeps `%40` literal in
    a database name, so a database whose own name has an `@` cannot be reached
    through `TARGET_DATABASE_URL`."""
    if is_ambiguous_url(url):
        return None
    try:
        parsed = make_url(url)
    except (sa_exc.ArgumentError, ValueError):
        return None
    return None if "@" in (parsed.database or "") else parsed


def engine_url_from_env(env) -> Optional[str]:
    """`TARGET_DATABASE_URL` from *env*, asyncpg-safe, or None when unset —
    and None is the caller's to refuse: the worker exits 2 naming the variable
    (`src.worker.main`), the API runs with no engine and answers 503 on every
    data route (`src.api.app`). There is no settings-built fallback.

    A URL SQLAlchemy cannot read, or that carries a raw `@` besides the one
    before the host (:func:`_read`), is refused here, for both roots, with
    `UnreadableUrl` (`src.config.db_url`): it names the variable alone and
    carries none of the URL. The worker exits 2 on it; the API fails to start,
    so a bad deploy fails its health check and the previous one keeps serving.
    A URL it reads is rendered from that one reading (:func:`_asyncpg`)."""
    url = (env.get(DATABASE_URL_VAR) or "").strip()
    if not url:
        # Blank is absent: a dashboard row saved empty must meet the callers'
        # named refusal, never a traceback out of `create_engine`.
        return None
    parsed = _read(url)
    if parsed is None:
        # Past `_read`'s `except`: SQLAlchemy's error is not even this one's
        # context.
        raise UnreadableUrl(DATABASE_URL_VAR)
    return _asyncpg(parsed)


def create_engine(url: str, *, pool_timeout: float = POOL_TIMEOUT_SEAM) -> AsyncEngine:
    """The async engine for *url*, with `max_overflow` pinned to the
    seam. The worker takes the default wait; the API passes
    `INGRESS_POOL_TIMEOUT_SEAM` (the only knob a caller may turn, and only to
    one of the two seams). The URL is REQUIRED: a root that silently runs
    against a database nobody named is the plausible-wrong-value casualty
    the refusal exists to prevent."""
    if not url:
        raise ValueError(
            f"create_engine needs the target database URL ({DATABASE_URL_VAR});"
            " there is no settings-built fallback"
        )
    if pool_timeout not in (POOL_TIMEOUT_SEAM, INGRESS_POOL_TIMEOUT_SEAM):
        raise ValueError(
            "pool_timeout must be POOL_TIMEOUT_SEAM or INGRESS_POOL_TIMEOUT_SEAM"
        )
    return create_async_engine(
        url,
        pool_size=POOL_SIZE_SEAM,
        max_overflow=MAX_OVERFLOW_SEAM,
        pool_timeout=pool_timeout,
        pool_recycle=POOL_RECYCLE_SEAM,
        pool_pre_ping=True,
        # A failed statement's logged error names the SQL, never the bound
        # values: those are people's addresses, campaigns and tokens.
        hide_parameters=True,
    )


class PoolWatch:
    """The pool's arithmetic and its high-water mark, for the operating details
    (`/api/v1/ops/health`) and the startup log: `size`,
    `overflow`, `timeout_s`, `checked_out` now and `checked_out_peak` since
    attach. The peak is kept by the pool's own checkout event, so it costs
    nothing on the request path and misses no burst between two health
    probes."""

    def __init__(self, engine: AsyncEngine):
        self._engine = engine
        self.checked_out_peak = 0
        # A composition-root fake has no pool; the watch then reports the
        # seams and never a peak, rather than refusing to exist. The pool is
        # read through the engine each time (a dispose recreates it; the
        # listener rides `_dispatch` across the recreate).
        pool = self._current_pool()
        if pool is None:
            return

        def _on_checkout(dbapi_conn, record, proxy):  # noqa: ARG001 — event shape
            # A listener that raises breaks EVERY checkout; the watch is
            # telemetry and must never be the reason a request has no
            # connection.
            try:
                now = self._current_pool().checkedout()
            except Exception:  # noqa: BLE001 — telemetry only
                return
            if now > self.checked_out_peak:
                self.checked_out_peak = now

        from sqlalchemy import event

        event.listen(pool, "checkout", _on_checkout)

    def _current_pool(self):
        pool = getattr(getattr(self._engine, "sync_engine", None), "pool", None)
        return pool if pool is not None and hasattr(pool, "checkedout") else None

    def snapshot(self) -> dict:
        pool = self._current_pool()
        return {
            "size": pool.size() if pool is not None else POOL_SIZE_SEAM,
            "overflow": MAX_OVERFLOW_SEAM,
            "timeout_s": float(
                getattr(pool, "_timeout", POOL_TIMEOUT_SEAM)
                if pool is not None
                else POOL_TIMEOUT_SEAM
            ),
            "checked_out": pool.checkedout() if pool is not None else 0,
            "checked_out_peak": self.checked_out_peak,
        }


class UnitOfWork:
    """A tenant-scoped async transaction.

    Construction requires a tenant id. `actor_kind` is optional at construction
    and required by the DATABASE for the covered tables — the triggers
    refuse an anonymous write, so this module does not duplicate that check.
    What it does is make setting the GUC easy and uniform, so a caller never
    has to remember the statement.

    A *lock_timeout* ("2s") bounds every lock wait of the transaction, riding
    the same statement as the GUCs (:func:`apply_gucs`): past it the database
    refuses the waiting statement and the block raises, so a request that must
    not queue behind a long lock (a thumbnail behind a writer) answers instead
    of holding a pooled connection. None, the default, sets no bound.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        tenant_id: str,
        *,
        actor_kind: Optional[str] = None,
        actor_user_id: Optional[str] = None,
        channel: Optional[str] = None,
        lock_timeout: Optional[str] = None,
    ):
        if not tenant_id or not isinstance(tenant_id, str) or not tenant_id.strip():
            raise TenantContextRequired(
                "a unit of work requires a tenant id — RLS reads "
                "app.tenant_id, so a tenant-less transaction would be a widened "
                "query. System operations go through the doors (#857)."
            )
        self._engine = engine
        self._tenant_id = tenant_id
        self._actor_kind = actor_kind
        self._actor_user_id = actor_user_id
        self._channel = channel
        self._lock_timeout = lock_timeout
        self._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @property
    def tenant_id(self) -> str:
        return self._tenant_id

    async def _apply_gucs(self, session) -> None:
        await apply_gucs(
            session,
            tenant_id=self._tenant_id,
            actor_kind=self._actor_kind,
            actor_user_id=self._actor_user_id,
            channel=self._channel,
            lock_timeout=self._lock_timeout,
        )

    @asynccontextmanager
    async def begin(self):
        """Open the transaction, apply the GUCs, and mark the discipline flag."""
        with transaction_discipline():
            async with self._session_factory() as session:
                async with session.begin():
                    await self._apply_gucs(session)
                    yield session


async def apply_gucs(
    executor,
    *,
    tenant_id: str,
    actor_kind: Optional[str] = None,
    actor_user_id: Optional[str] = None,
    channel: Optional[str] = None,
    lock_timeout: Optional[str] = None,
) -> None:
    """`SET LOCAL` the tenancy/actor GUCs — the ONE spelling of the security
    invariant, shared by the UoW and by raw-connection transactions (the
    permit path). *executor* is anything with ``.execute`` (AsyncSession or
    AsyncConnection).

    LOCAL (`is_local=true`) rather than SESSION is what makes pool reuse safe:
    the value dies with the transaction, so the next task to borrow the
    connection cannot inherit another tenant's scope. Two hand-rolled copies
    of this call is how a third ships `is_local=false` and leaks tenant scope
    with no gate able to see it — hence one home.

    One statement, not one per GUC: a tenant-scoped request pays this on every
    unit of work, and four round trips for four `set_config` calls are the
    largest avoidable cost on the read path. Only the non-None pairs
    are sent — `set_config(x, NULL, true)` stores the empty string. An unset
    actor can read `''` regardless: a pooled connection that set
    `app.actor_kind` in an earlier transaction reads it back as `''`, not
    NULL. The audit triggers treat `''` as unset for that reason (audit actor checks).

    Known coverage note: the permit path's raw-connection transaction does not
    enter `transaction_discipline()`, so the discipline tripwire does not
    cover the permit window. Inert — `acquire_permit` commits before
    returning, so no provider call can happen inside it — named here because
    this is where the next reader will look.
    """
    # `lock_timeout` rides the same statement: a tap bounds its wait on
    # another tap's row lock, and a separate `SET LOCAL` would cost a second
    # round trip.
    pairs = [("app.tenant_id", tenant_id)] + [
        (name, value)
        for name, value in (
            ("app.actor_kind", actor_kind),
            ("app.actor_user_id", actor_user_id),
            ("app.channel", channel),
            ("lock_timeout", lock_timeout),
        )
        if value is not None
    ]
    calls = ", ".join(
        f"set_config('{name}', :v{i}, true)" for i, (name, _) in enumerate(pairs)
    )
    await executor.execute(
        text(f"SELECT {calls}"),
        {f"v{i}": value for i, (_, value) in enumerate(pairs)},
    )


class WorkspaceClaims:
    """Per-workspace tenant claims INSIDE a caller's transaction, and the
    caller's own scope handed back at the end.

    A sweep that reads the estate through a door (fleet health functions, worker sweep functions) and then writes
    each row under its workspace's tenant claims several tenants in one
    transaction. Each claim is `SET LOCAL` (:func:`apply_gucs`), so it dies
    with the transaction — but not before the rest of the transaction runs.
    `plan_slot` runs the prompt sweep inside a TENANT job's transaction and
    then finalizes its own job; a sweep that left the session under the last
    workspace it prompted would fence that finalization under the policies
    (`jobs.JobFenced`). So the first claim records the caller's scope
    and :meth:`release` restores it; a sweep that claimed nothing pays
    nothing.

    Claim OUTSIDE a savepoint the caller may roll back: `ROLLBACK TO
    SAVEPOINT` reverts a `SET LOCAL` made inside it, and this object would
    still believe the workspace is held. The actor restored is the one the
    caller carried; `apply_gucs` sends only the non-None pairs, so a caller
    that carried NO actor would be left as `system` — every worker path sets
    `system` before any sweep, so that is the same value.
    """

    def __init__(self, executor):
        self._executor = executor
        self._before: Optional[tuple[str, Optional[str]]] = None
        self.held: Optional[str] = None

    async def claim(self, workspace_id: str) -> None:
        """Hold *workspace_id*'s tenant with the `system` actor; a no-op when
        it is already held."""
        if workspace_id == self.held:
            return
        if self._before is None:
            before = (
                await self._executor.execute(
                    text(
                        "SELECT current_setting('app.tenant_id', true),"
                        " current_setting('app.actor_kind', true)"
                    )
                )
            ).one()
            self._before = (before[0] or "", before[1] or None)
        await apply_gucs(self._executor, tenant_id=workspace_id, actor_kind="system")
        self.held = workspace_id

    async def release(self) -> None:
        """Hand the caller's scope back — the tenant and actor it carried
        before the first claim. A no-op when nothing was claimed."""
        if self._before is None:
            return
        tenant, actor = self._before
        await apply_gucs(self._executor, tenant_id=tenant, actor_kind=actor)
        self._before, self.held = None, None


def unit_of_work(engine: AsyncEngine, tenant_id: str, **gucs) -> UnitOfWork:
    """Factory. Present so call sites read as intent rather than construction."""
    return UnitOfWork(engine, tenant_id, **gucs)


def make_session_for(engine):
    """Per-job transaction contexts with the GUC invariant applied once.

    Tenant scope comes from the claimed row (system singletons carry none and
    get an empty tenant id — fail-closed under any tenant policy); the actor
    is `system`, the worker actor. Lives here beside `apply_gucs`,
    which is the whole of its body: in `work_loop` it would force six service
    modules to import the work loop from inside a function, because
    `work_loop` imports them at module level.
    """
    maker = async_sessionmaker(engine, expire_on_commit=False)

    def session_for(job: dict):
        @asynccontextmanager
        async def ctx():
            # The discipline flag, armed for the job's session. Arming is
            # safe because an executor that reaches the egress floor owns its
            # transactions and runs with no job session open.
            with transaction_discipline():
                async with maker() as session:
                    async with session.begin():
                        await apply_gucs(
                            session,
                            tenant_id=str(job.get("workspace_id") or ""),
                            actor_kind="system",
                        )
                        yield session

        return ctx()

    return session_for


def poller_session_factory(engine, tenant_id: str):
    """Sessions for the outbox poller with the GUC invariant pre-applied.

    The poller opens its own transaction per tick and commits it; SET LOCAL
    inside that transaction is what keeps pool reuse safe (`apply_gucs`).
    Lives here beside `apply_gucs` for the same reason `make_session_for`
    does.
    """
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def factory():
        # The discipline flag, armed for each poller session. The refresh
        # executor's three phases each take one of these; arming here is
        # what makes its provider call floor-checked as outside any
        # transaction.
        with transaction_discipline():
            async with maker() as session:
                await apply_gucs(session, tenant_id=tenant_id, actor_kind="system")
                yield session

    return factory


# A catalog census of enabled tables alone cannot detect missing or disabled
# protections. Pin the minimum set to 07_row_security.sql in tests. Additional
# tables may already be present during a rolling upgrade.
_RLS_RELATIONS = """
    users user_identities workspaces workspace_members workspace_invitations
    channel_bindings onboarding_sessions ig_accounts provider_quarantine
    media_sources oauth_credentials media_items post_locks category_post_case_mix
    post_intents audit_events daily_post_counts post_intent_transitions jobs
    channel_outbox provider_operations command_dedup rate_counters session_tokens
    oauth_states service_tokens workspace_member_removals signup_admissions
    waitlist_entries media_source_destinations instagram_past_posts_generations
    instagram_source_policies instagram_media_index instagram_item_tombstones
    instagram_artifacts instagram_intent_provenance instagram_operation_provenance
    oauth_connection_results meta_identity_mappings meta_deletion_receipts
    meta_deletion_receipt_scopes meta_deletion_receipt_generations
    meta_deletion_receipt_capabilities instagram_media_assets enrollment_policy
    enrollment_decisions meta_deletion_decisions owner_read_issued owner_read_people
    owner_read_connections owner_read_calls owner_read_exchanges owner_read_refreshes
    owner_read_retirements
""".split()

# Also list a name here one release BEFORE a drop or rename. Check it normally
# while present. Absence alone is allowed during the rollback window.
_RETIRING_RLS_RELATIONS: tuple[str, ...] = ()


# Ask the connection itself. The diagnostic aggregate keeps its original
# meaning, including FORCE on an owned table. Startup also rejects ownership
# itself, inherited access to the definer roles and an unexpected session
# login, even where the effective role appears bound.
def _role_evidence_sql() -> str:
    return f"""
SELECT evidence.*, cardinality(unprotected) = 0 AS protected FROM (
SELECT current_user::text AS "user",
       r.rolbypassrls OR r.rolsuper OR EXISTS (
           SELECT 1 FROM pg_catalog.pg_class c
           WHERE c.relnamespace = 'public'::regnamespace AND c.relrowsecurity
             AND NOT row_security_active(c.oid)
       ) AS bypassrls,
       session_user::text AS login, r.rolsuper, r.rolbypassrls,
       current_setting('row_security') = 'on' AS enabled,
       EXISTS (
           SELECT 1 FROM pg_catalog.pg_class c
           WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p')
             AND pg_has_role(c.relowner, 'MEMBER')
       ) AS owns_tables,
       EXISTS (
           SELECT 1 FROM pg_catalog.pg_roles d
           WHERE d.rolname IN ('svc_migration','svc_membership','svc_claim',
                               'svc_clock','svc_maintenance')
             AND pg_has_role(d.oid, 'MEMBER')
       ) AS privileged,
       ARRAY(
         SELECT name FROM unnest(ARRAY{_RLS_RELATIONS!r}::text[]) AS required(name)
          WHERE name <> ALL(ARRAY{list(_RETIRING_RLS_RELATIONS)!r}::text[])
             OR EXISTS (SELECT 1 FROM pg_catalog.pg_class present
                         WHERE present.relnamespace = 'public'::regnamespace
                           AND present.relname = required.name)
         EXCEPT
         SELECT c.relname::text FROM pg_catalog.pg_class c
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p')
           AND c.relname IN ({", ".join(repr(name) for name in _RLS_RELATIONS)})
           AND c.relrowsecurity AND row_security_active(c.oid)
           AND NOT EXISTS (
             SELECT 1
               FROM (VALUES ('SELECT','r'), ('INSERT','a'), ('UPDATE','w'), ('DELETE','d'))
                    AS needed(privilege, command)
              -- SELECT, INSERT and UPDATE may be granted on just a column.
              -- has_any_column_privilege includes table-wide grants as well.
              WHERE CASE WHEN needed.command = 'd'
                         THEN has_table_privilege(c.oid, 'DELETE')
                         ELSE has_any_column_privilege(c.oid, needed.privilege)
                    END
                AND NOT EXISTS (
                    SELECT 1 FROM pg_catalog.pg_policy p
                     WHERE p.polrelid = c.oid AND p.polpermissive
                       AND r.oid = ANY(p.polroles)
                       AND p.polcmd::text IN ('*', needed.command)
                )
           )
       ) AS unprotected
  FROM pg_catalog.pg_roles r WHERE r.rolname = current_user
) AS evidence
"""


_ROLE_EVIDENCE_SQL = _role_evidence_sql()
CONNECTION_ROLE_SQL = (
    f'SELECT "user", bypassrls FROM ({_ROLE_EVIDENCE_SQL}) AS evidence'
)

# One monotonic budget covers checkout and sample together. Leave ten seconds
# of Railway's 30-second probe window for cleanup and process startup.
ROLE_CHECK_SECONDS = 20.0
_FAILED_STARTUP_CLOSE_SECONDS = 1.5


class RuntimeRoleRefused(StorydumpError, RuntimeError):
    """Production startup could not verify a restricted database login."""


class _DatabaseUnavailable(RuntimeRoleRefused):
    """Temporary transport or server failure. No verdict, no readiness."""


def _startup_failure(error: Exception) -> RuntimeRoleRefused:
    # SQLAlchemy wraps some asyncpg exceptions. Never forward driver text.
    cause = error.orig if isinstance(error, sa_exc.DBAPIError) else error
    state = getattr(cause, "sqlstate", None)
    if state in ("28P01", "28000"):
        return RuntimeRoleRefused("database authentication rejected")
    if isinstance(cause, ssl.SSLError) and not isinstance(cause, ssl.SSLEOFError):
        return RuntimeRoleRefused("database TLS verification failed")
    if (
        isinstance(
            cause,
            (
                ConnectionError,
                TimeoutError,
                socket.gaierror,
                ssl.SSLEOFError,
                sa_exc.TimeoutError,
            ),
        )
        or (
            isinstance(cause, OSError)
            # asyncio combines failed attempts to multiple addresses into
            # one OSError without an errno.
            and cause.errno in (None, errno.ENETUNREACH, errno.EHOSTUNREACH)
        )
        or (isinstance(state, str) and state.startswith("08"))
        or state in ("57P01", "57P02", "57P03", "53300")
    ):
        return _DatabaseUnavailable("database unavailable")
    return RuntimeRoleRefused("database role query unavailable")


@asynccontextmanager
async def runtime_role_deadline():
    loop = asyncio.get_running_loop()
    deadline = loop.time() + ROLE_CHECK_SECONDS
    try:
        async with asyncio.timeout_at(deadline):
            yield
            # A late completion may beat delivery of the timeout callback.
            if loop.time() >= deadline:
                raise TimeoutError
    except RuntimeRoleRefused:
        raise
    except TimeoutError:
        raise _DatabaseUnavailable("database role check timed out") from None
    except Exception as exc:
        raise _startup_failure(exc) from None


def _consume_result(task):
    if not task.cancelled():
        task.exception()


async def _cancel_startup(task, terminate=None):
    # asyncio.wait_for and gather both join the cancelled task. A driver
    # waiting for a cancellation acknowledgment may never finish that join.
    task.cancel()
    if terminate is not None:
        try:
            terminate()
        except Exception:  # noqa: BLE001 — keep the original refusal
            logger.warning("Runtime connection could not be terminated")
    task.add_done_callback(_consume_result)
    await asyncio.wait((task,), timeout=_FAILED_STARTUP_CLOSE_SECONDS)


def register_runtime_close(resources: AsyncExitStack, close, *, terminate=None) -> None:
    """Preserve normal shutdown and put a separate limit on each failed close."""

    async def release(_kind, error, _traceback):
        if not isinstance(error, (RuntimeRoleRefused, asyncio.CancelledError)):
            await close()
            return
        try:
            task = asyncio.create_task(close())
            done, _ = await asyncio.wait((task,), timeout=_FAILED_STARTUP_CLOSE_SECONDS)
            if not done:
                # Do not wait for another graceful-close budget per resource.
                task.cancel()
                task.add_done_callback(_consume_result)
                if terminate is not None:
                    terminate()
                logger.warning("Runtime resource close timed out")
            elif not task.cancelled():
                task.result()
        except Exception:  # noqa: BLE001 — keep closing, never echo driver text
            logger.warning("Runtime cleanup could not close a resource")

    resources.push_async_exit(release)


async def qualify_runtime(engine, *, expected: str, stop=None, retain=None):
    """One deadline for checkout, query and API release. Only a verified worker
    keeps the connection for its election. No late result can grant readiness.
    """
    driver = None
    abandoned = False

    def terminate():
        if driver is not None:
            driver.terminate()

    async with AsyncExitStack() as cleanup:

        async def sample():
            nonlocal driver
            conn = await engine.connect()
            registered = not abandoned
            if registered:
                register_runtime_close(cleanup, conn.close, terminate=terminate)
            driver = (await conn.get_raw_connection()).driver_connection
            if abandoned:
                # Checkout or driver acquisition completed after the deadline.
                terminate()
                if not registered:
                    await conn.close()
                return None
            role = await require_runtime_role(conn, expected=expected)
            if retain is None:
                await cleanup.aclose()
            return conn, role

        if stop is not None and stop.is_set():
            raise RuntimeRoleRefused("Worker stopped during database role check")
        probe = asyncio.create_task(sample())
        stopped = asyncio.create_task(stop.wait()) if stop is not None else None
        try:
            async with runtime_role_deadline():
                await asyncio.wait(
                    (probe, stopped) if stopped else (probe,),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stop is not None and stop.is_set():
                    raise RuntimeRoleRefused(
                        "Worker stopped during database role check"
                    )
                result = probe.result()
            if retain is not None:
                retain.push_async_exit(cleanup.pop_all())
            return result
        finally:
            abandoned = True
            if stopped:
                stopped.cancel()
            if not probe.done():
                await _cancel_startup(probe, terminate)
                if not probe.done() and not asyncio.current_task().cancelling():
                    raise RuntimeRoleRefused(
                        "database role check timed out during cleanup"
                    )
            else:
                _consume_result(probe)


async def wait_for_runtime(engine, *, expected: str, stop=None, retain=None):
    """Remain unready during a database interruption. Never overlap attempts."""
    delay = 1
    while True:
        try:
            return await qualify_runtime(
                engine, expected=expected, stop=stop, retain=retain
            )
        except _DatabaseUnavailable as failure:
            logger.warning(
                "Database role check pending: %s. Retrying in %s seconds.",
                failure,
                delay,
            )
        if stop is None:
            await asyncio.sleep(delay)
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
            if stop.is_set():
                raise RuntimeRoleRefused("Worker stopped during database role check")
        delay = min(delay * 2, 30)


async def require_runtime_role(conn, *, expected: str) -> dict:
    """Check both identities and require affirmative, complete policy evidence."""
    try:
        row = (await conn.execute(text(_ROLE_EVIDENCE_SQL))).mappings().first()
    except Exception as exc:
        raise _startup_failure(exc) from None
    if expected not in ("svc_ingress", "svc_worker") or not isinstance(row, Mapping):
        raise RuntimeRoleRefused("database role evidence missing")
    if row.get("user") != expected or row.get("login") != expected:
        raise RuntimeRoleRefused(f"expected login and role {expected}")
    if row.get("enabled") is not True:
        raise RuntimeRoleRefused("row security disabled")
    for flag, reason in (
        ("rolsuper", "superuser login"),
        ("rolbypassrls", "login bypasses row security"),
        ("owns_tables", "login owns tables"),
        ("privileged", "privileged role membership"),
        ("bypassrls", "row security inactive"),
    ):
        if row.get(flag) is not False:
            raise RuntimeRoleRefused(
                reason if row.get(flag) is True else "database role evidence missing"
            )
    if row.get("protected") is not True:
        # Only checked-in names can appear in the process diagnostic.
        absent = row.get("unprotected")
        tables = [
            name
            for name in _RLS_RELATIONS
            if isinstance(absent, list) and name in absent
        ]
        detail = ": " + ", ".join(tables) if tables else ""
        raise RuntimeRoleRefused("missing table or row protection" + detail)
    return {"user": row["user"], "bypassrls": row["bypassrls"]}


async def connection_role(conn) -> Optional[dict]:
    """`{"user": <login>, "bypassrls": <bool>}` for *conn*, or None.

    Non-production diagnostic only. Production gates startup on the detailed
    sample from `require_runtime_role`.
    """
    try:
        row = (await conn.execute(text(CONNECTION_ROLE_SQL))).first()
    except Exception:  # noqa: BLE001 — see docstring: diagnostic only
        logger.warning("connection role could not be sampled")
        return None
    if row is None:
        return None
    role = {"user": str(row[0]), "bypassrls": bool(row[1])}
    if role["bypassrls"]:
        logger.warning(
            "row-level security does not bind the database login %s: it has"
            " BYPASSRLS, is a superuser or owns tables. %s is meant to name"
            " svc_ingress on the API and svc_worker on the worker.",
            role["user"],
            DATABASE_URL_VAR,
        )
    return role


def engine_url_refusal(url: str) -> Optional[str]:
    """Why the worker must not open its engine on *url*, or None.

    *url* is ``engine_url_from_env``'s answer, the string the engine gets,
    which has refused a URL SQLAlchemy cannot read already and kept the last
    of each repeated query parameter. Its hosts are read the way SQLAlchemy's
    asyncpg dialect hands them to asyncpg (``_hosts``). Every host it names
    counts, so a URL that names a pooled host anywhere is refused, even where
    another one would be used.

    A URL that names no host cannot be classified, and is refused too: asyncpg
    would take one from the environment (``PGHOST``, a service file, a local
    socket), when the worker's database comes from ``TARGET_DATABASE_URL``
    alone.

    Each answer names the variable, never its value.
    """
    hosts = _hosts(make_url(url))
    if not hosts:
        return (
            f"{DATABASE_URL_VAR} names no host, so the driver would take one"
            " from the environment (PGHOST, a service file or a local socket),"
            f" and the worker's database comes from {DATABASE_URL_VAR} alone."
            " Name the host in it; for a local socket, ?host=<the socket"
            " directory>."
        )
    if any(is_pooled_host(host) for host in hosts):
        return pooled_endpoint_refusal(DATABASE_URL_VAR)
    return None

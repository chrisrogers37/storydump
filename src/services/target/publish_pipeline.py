"""The checkpointed publish-pipeline executor body.

The `publish_pipeline` job kind's executor: claimed via `fn_claim_job` by the
composition root (this module is the callable it dispatches to), run here
as a transaction-per-checkpoint ladder over
``post_intents.publish_step``, finalized via `finalize_job` in the terminal
domain transaction.

## The ladder, and where each transaction ends

A database transaction NEVER spans a provider call —
"open, write the checkpoint/permit, commit, then talk to the provider". The
egress floor enforces it from the other side for floor-routed calls; the
injected adapters here are called with no UoW open, which the gate proves by
running the real ladder.

    [flip tx] approved → publishing (CTE: cap debit + key-4), step none
   ... media_fetch + transit.upload (no tx open)
    [checkpoint] transit_asset_ref + step transit_uploaded
    [permit tx] container_create permit (lease CAS inside acquire_permit)
   ... meta.create_container (no tx open)
    [checkpoint] resolve permit + ig_container_id + step container_created
   ... meta.container_status poll (no tx open)
    [checkpoint] step container_ready
    [permit tx] publish permit — acquire_permit itself advances step
                  publish_called (the permit IS the durable record)
   ... meta.publish (no tx open)
    [terminal tx] resolve permit + state posted + effect_confirmed +
                  ig_media_id + times_posted/recent-lock/last_posted_at +
                  finalize_job — ONE transaction ("the domain
                  transaction and job finalization commit together")
   ... best-effort transit.destroy (after commit)

Every checkpoint transaction re-CASes the lease (`assert_lease`),
so a fenced worker can neither advance the ladder nor record outcomes.

**The transit copy goes when the story ends**, not when the sweep comes by,
on the worker's paths: posted, failed, cancelled, or met terminal by a job —
the job an ended review mints (`command_executors._destroy_copy`) exists for
exactly this, since the API holds no transit credentials. Each is a best-effort
destroy after the terminal commit (`_destroy_transit_best_effort`); the sweep is
the guarantee, and the only path for a retried story's old copy and for the app's
own post confirmed from review.

## Ordering decisions that are derivations, not choices

**Pre-check → flip → transit → container → publish.** The advisory
pre-check sits "immediately before the flip transaction" AND is valued
as "skipping doomed container/transit work" — both hold only if the flip
precedes that work. The intent is `publishing` throughout the ladder.

**A story never waits inside the slot (the float).**
Every wait between attempts — a refused fetch's round spent, a container Meta
cannot find, a rate limit, a pending poll, error 9 — steps the intent back
`publishing → approved` (edge `post_intent_transitions`) with `publish_step`, the transit asset and
the cap debit intact, so key 4 is held only for the seconds of a call and any
number of stories wait side by side; re-entry is `flip_to_publishing`, made
re-entrant (no second debit). Error 9's permit resolves `failed` (Meta saying
the publish definitively did not happen — a "confirmed-safe failure"), so
the next attempt permits generation+1 and calls again, and the card says when
("✅ Approved · posts tomorrow 09:00").

**A deferral restores the attempt the claim consumed** (`reschedule_job`
docstring carries the derivation); a retryable failure keeps it, and
attempts exhausted on a retryable class is poison → `review_required`
(debit retained — only resolve-failed refunds from there).

**Ambiguity is typed, not parsed**: an exception from `meta.publish` that is
NOT a :class:`MetaError` is a lost response — the permit stays unresolved in
spirit and is marked `ambiguous` via the same `resume_unresolved` door a
crash-resume uses; the intent parks `publishing_ambiguous`, ZERO retries, the
reconciler owns it. Anything else the adapter answered, definitively but for
one kind.

**An unclear answer** is an error that does not say whether the story went out
(`meta_adapter.says_no`). Its permit ends `ambiguous` too, but the story stays on
its ladder, because its container can tell. The next attempt reads that before
anything else: PUBLISHED confirms the story; FINISHED or a dead container ends
the call as `failed`, and the ladder goes on. A status that cannot be read is
read again, and a story whose attempts are exhausted goes to its people. Until
the container has told, no copy, container or publish call is made.

**Generations derive from `provider_operations`** (MAX per op kind), never
from a second counter: the ops table is the durable record, and
`uq_ops_business_key` makes a wrong derivation loud instead of double-calling.

## What this module deliberately does not do

No claim loop, no process root, no adapter construction and no heartbeat
wiring — all four belong to `src/worker.py`, the composition root,
which wires the REAL Graph adapter (`instagram_graph`) into the seam
`meta_adapter` declares. What this module owns is the ladder between them:
it is handed `meta` and never builds one, which is why the same body runs
against the stub in the gate and against Meta in production.
Unexpected
exceptions PROPAGATE — a crashed worker must look crashed, so the lease
expires, the reaper re-readies, and resume-from-checkpoint does its job;
a blanket except here would convert crash-safety into silent corruption.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import text

from src.exceptions.base import StorydumpError
from src.services.target import (
    audit,
    auto_approval,
    given_up,
    intent_ledger,
    jobs,
    media_validation,
    outbox,
    owner_publication,
    prompts,
    provider_ops,
    publish_cap,
    readers,
    refusal_evidence,
)
from src.services.target.media_adapters import (
    MediaError,
    MediaCredentialDead,
    MediaSourceGone,
    MediaLostResponse,
    MediaTerminalError,
)
from src.services.target.jobs import assert_lease, finalize_job, reschedule_job
from src.services.target.meta_adapter import (
    OAUTH_ERROR_CODE,
    MetaCapDeferral,
    MetaError,
    MetaLostResponse,
    MetaRetryableError,
    MetaTerminalError,
    says_no,
)
from src.services.target import source_policy, media_adapters
from src.services.target.source_read_admission import SourceReadRefused
from src.services.target.publish_cap import FlipOutcome, IntentNotApproved
from src.services.target.unit_of_work import apply_gucs, unit_of_work
from src.services.target.usage_precheck import DEFER
from src.utils.datetime_utils import ms_since, utcnow

logger = logging.getLogger(__name__)

#: Bulk lane: backoff 1/5/15/60 min for retryable failures — the
#: ladder `jobs.BACKOFF_SECONDS` owns, as floats because this pipeline's rungs
#: go straight into `timedelta(seconds=…)`.
DEFAULT_BACKOFF_SECONDS = tuple(float(s) for s in jobs.BACKOFF_SECONDS["bulk"])

#: For rendering a retention window in days.
SECONDS_PER_DAY = 86400

#: Readiness poll: bounded segments so a lease (bulk 120 s) never covers an
#: unbounded wait — "container poll segments ≤ 60 s" is the lease rationale.
#: PINNED, not parameters (the seam rule: leaving half an inequality
#: configurable is the gap) — a composition root must not be able to breach
#: the lease arithmetic silently. Worst case: 4 × 2 s of sleep per segment.
POLL_INTERVAL_S = 2.0
POLL_BUDGET = 5

#: Container status vocabulary. Before the publish
#: call FINISHED means "ready to be published"; PUBLISHED cannot precede a
#: publish permit and is treated as ready so the publish call arbitrates.
_READY_STATUSES = ("FINISHED", "PUBLISHED")
_DEAD_STATUSES = ("ERROR", "EXPIRED")

# Outcome vocabulary — what one run of the executor did, for logs and tests.
POSTED = "posted"
#: Meta's "the media could not be fetched from this uri" (9004/2207052): on a
#: first container attempt it is the fetch racing the asset's first serving.
FETCH_FAILED_CODE = 9004
DEFERRED_CAP = "deferred_cap"
#: Key 4 (`uq_publish_exclusive`): a sibling of the real account is publishing
#: right now. The story waits this long and tries again — seconds, because a
#: publish takes seconds; a cap denial waits for the next product slot
#: instead, which is hours.
DEFERRED_BUSY = "deferred_busy"
#: A busy re-check backs off (the float): a flat 20 s behind a long
#: hold would turn N waiting siblings into thousands of claims a day each.
BUSY_RETRY_SECONDS = (20, 40, 60)
#: The float. Meta's "media could not be fetched" (9004) is a refusal of a
#: fresh asset's first fetch about a quarter of the time, remembered per url
#: for a minute or two, never the file. A refused fetch is retried AT ONCE
#: with a url Meta has never seen (`FRESH_URLS_PER_ROUND` per run), then the
#: story steps back out of the account's slot and waits its own ladder — six
#: waits, 33.5 minutes — before the workspace's review card. The waits are
#: counted on the story (`attempts_by_step.fetch_waits`), never on the job's
#: attempts.
FRESH_URLS_PER_ROUND = 3
FETCH_RETRY_SECONDS = (30, 60, 120, 300, 600, 900)
#: Meta's "The requested resource does not exist" (24/2207006) at the publish
#: call, about a container it had just reported ready: the container is
#: recreated from the same upload after a short wait — never re-published by
#: an id Meta says it cannot find.
CONTAINER_GONE_CODE = 24
CONTAINER_GONE_RETRY_SECONDS = (10, 30, 60)
DEFERRED_META_CAP = "deferred_meta_cap"
PARKED_AMBIGUOUS = "parked_ambiguous"
PARKED_MANUAL = "parked_manual"
#: Its item left the library after the approval (`_park_if_removed`).
PARKED_REMOVED = "parked_removed"
#: Approved longer ago than the TTL, so it asks again (`_park_if_stale`).
PARKED_STALE = "parked_stale"
PARKED_CHANGED = "parked_changed"
RETRY_SCHEDULED = "retry_scheduled"
POISONED = "poisoned"
FAILED = "failed"
CANCELLED = "cancelled"
#: The workspace is paused (Settings › General): the job waits, the intent
#: stays `approved`, no cap is spent. Re-checked every `PAUSE_RECHECK_SECONDS`.
DEFERRED_PAUSED = "deferred_paused"
#: Dry run (Settings › General): the intent completes as if published —
#: the cap, the rotation, the card's line — and nothing reaches Instagram.
POSTED_DRY_RUN = "posted_dry_run"
PAUSE_RECHECK_SECONDS = 300


class _Ctx:
    """One run's working set: the job, the intent row, account/workspace
    effective config, and permit state — read once, threaded explicitly."""

    def __init__(self, job: dict, intent: dict, ops: list[dict]):
        self.job = job
        self.intent = intent
        # Never pass the private review hashes to media_fetch.
        self.publication = intent.pop("owner_publication", None)
        self.ops = ops
        raw = intent.get("attempts_by_step")
        if isinstance(raw, str):
            raw = json.loads(raw)
        intent["attempts_by_step"] = dict(raw or {"v": 1})
        #: The typed error a readiness poll met when it answers "unauthorized",
        #: so the caller can record it on the intent.
        self.poll_error: Optional[BaseException] = None
        #: The status a readiness poll met when it answers "dead": Meta's
        #: `status_code`, and its own reason (`ContainerStatus.reason`).
        self.dead_status: Optional[str] = None
        #: The job payload's dry-run snapshot (see `_load`).
        self.dry_run: bool = False
        self.past_posts = job.get("_past_posts_pipeline")
        #: What this run's readiness probe read of the story frame.
        self.probe: Optional[dict] = None
        #: The reason this run gave the story up on, as `last_error` records it:
        #: told after the run (`_tell_ops`).
        self.gave_up_on: Optional[dict] = None
        #: How old an approval may be when it is carried out; None for no limit.
        self.approved_ttl_seconds: Optional[int] = None

    @property
    def intent_id(self) -> str:
        return str(self.intent["id"])

    @property
    def workspace_id(self) -> str:
        return str(self.job["workspace_id"])

    @property
    def tz(self) -> str:
        """The story's effective zone. `_load`'s SELECT always projects
        `eff_tz` (`COALESCE(a.tz, w.tz)`, :395), so the fallback is for a NULL
        column, not a missing key."""
        return str(self.intent.get("eff_tz") or "UTC")

    def count(self, key: str) -> int:
        """A per-class counter on the story (`attempts_by_step`, the float)."""
        return int((self.intent.get("attempts_by_step") or {}).get(key) or 0)

    def counters(self) -> dict:
        return dict(self.intent.get("attempts_by_step") or {"v": 1})

    def unresolved(self, op_kind: str) -> Optional[dict]:
        for op in self.ops:
            if op["op_kind"] == op_kind and op["state"] == "permitted":
                return op
        return None

    def next_generation(self, op_kind: str) -> int:
        gens = [op["generation"] for op in self.ops if op["op_kind"] == op_kind]
        return (max(gens) + 1) if gens else 1

    async def verify_publication(self, session) -> None:
        if self.publication is not None:
            await owner_publication.verify_publication(
                session, job=self.job, intent=self.intent, pin=self.publication
            )

    def checkpoint(self, stage: str, ref: str) -> Optional[str]:
        if self.publication is None:
            return None
        self.publication = owner_publication.checkpoint(
            self.publication, stage, ref, self.intent["provider_account_ref"]
        )
        return json.dumps(self.publication)

    def latest(self, op_kind: str) -> Optional[dict]:
        rows = [op for op in self.ops if op["op_kind"] == op_kind]
        return max(rows, key=lambda r: r["generation"]) if rows else None

    @property
    def unclear(self) -> Optional[dict]:
        """The publish call Meta answered without saying whether the story went
        out, until its container has told (module docstring)."""
        call = self.latest("publish")
        return call if call is not None and call["state"] == "ambiguous" else None


@asynccontextmanager
async def _leased_tx(uow, job: dict):
    """One checkpoint transaction: canonical source prefix, then lease
    re-CAS, so a fenced worker cannot write past this line — or
    reach the provider work behind it. The bare ``uow.begin()`` blocks
    in this module are the ones whose writes carry their OWN lease CAS
    (`finalize_job`); the distinction is deliberate.
    """
    async with uow.begin() as session:
        # Source/mix/workspace/account/credential/generation locks precede
        # item/intent and the lease, including cold entry and cleanup.
        from src.services.target import instagram_publish

        payload = job.get("payload") or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        if payload.get("intent_id"):
            await instagram_publish.lock_pipeline(
                session,
                workspace_id=str(job["workspace_id"]),
                intent_id=str(payload["intent_id"]),
                capability=getattr(job.get("_past_posts_pipeline"), "capability", None),
            )
        await assert_lease(session, job["id"], job["lease_token"])
        yield session


class TransitNotReady(StorydumpError):
    """The story frame did not serve within the readiness budget."""


async def run_publish_pipeline(
    job: dict,
    *,
    engine,
    meta,
    transit,
    media_fetch: Callable[[dict], Any],
    precheck=None,
    past_posts=None,
    ops_notice=None,
    approved_ttl_seconds: Optional[int] = None,
    backoff_seconds: tuple = DEFAULT_BACKOFF_SECONDS,
    now_fn: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> str:
    """Drive one claimed `publish_pipeline` job to this run's outcome.

    *job* is the claimed row (as `fn_claim_job` returns it). *meta*,
    *transit* and *media_fetch* are the injected provider seams (module
    docstring), and *ops_notice* tells the operators what the run gives up
    (`_tell_ops`). An approval older than *approved_ttl_seconds* is not carried
    out but asks again. Returns one of the outcome constants; raises on
    anything unexpected — a crashed run must look crashed.
    """
    job = dict(job)
    job["_past_posts_pipeline"] = past_posts
    job["_past_posts_engine"] = engine
    uow = unit_of_work(engine, str(job["workspace_id"]), actor_kind="system")
    ctx = await _load(uow, job)
    if ctx is None:
        async with uow.begin() as session:
            await finalize_job(session, job["id"], job["lease_token"], "failed")
        return FAILED
    ctx.approved_ttl_seconds = approved_ttl_seconds

    try:
        return await _run_claim(
            uow,
            ctx,
            engine=engine,
            meta=meta,
            transit=transit,
            media_fetch=media_fetch,
            precheck=precheck,
            past_posts=past_posts,
            ops_notice=ops_notice,
            backoff_seconds=backoff_seconds,
            now_fn=now_fn,
            sleep=sleep,
        )
    except owner_publication.PublicationChanged:
        # A different file cannot become authorized by another retry. End the
        # job but retain the original decision for any human-requested retry.
        async with _leased_tx(uow, ctx.job) as session:
            row = await readers.row(
                session,
                "SELECT state, cancel_requested FROM post_intents WHERE id=:i",
                i=ctx.intent_id,
            )
            if row["state"] == "approved" and row["cancel_requested"]:
                await _cancel_in(session, ctx)
            else:
                notice = "The reviewed Story could not be verified. Check the file and destination before trying again."
                if row["state"] not in (
                    "approved",
                    "publishing",
                ) or not await park_for_review(
                    session,
                    workspace_id=ctx.workspace_id,
                    intent_id=ctx.intent_id,
                    from_state=row["state"],
                    tz=ctx.tz,
                    notice=UNCLEAR_NOTICE if ctx.unclear else notice,
                    error=_review_error(
                        "PublicationChanged",
                        notice,
                        "publish_unclear" if ctx.unclear else "not_admitted",
                        reason="reviewed Story could not be verified",
                    ),
                ):
                    raise
                await finalize_job(
                    session, job["id"], job["lease_token"], "review_required"
                )
                return PARKED_CHANGED
        await _destroy_transit_best_effort(ctx, transit)
        return CANCELLED


async def _run_claim(
    uow,
    ctx,
    *,
    engine,
    meta,
    transit,
    media_fetch,
    precheck,
    past_posts,
    ops_notice,
    backoff_seconds,
    now_fn,
    sleep,
) -> str:
    job = ctx.job

    async def refused(exc) -> str:
        """The wait or the end a past post's refusal brings, told if it is the
        end."""
        outcome = await _past_posts_refusal(
            uow,
            ctx,
            exc.reason,
            backoff_seconds,
            now_fn,
            transit=transit,
            evidence=refusal_evidence.of(exc),
        )
        await _tell_ops(ctx, ops_notice)
        return outcome

    state = ctx.intent["state"]

    # -- routing by intent state ------------------------------------------------
    if state in (*intent_ledger.TERMINAL_STATES, "review_required"):
        # Terminal, or operator-owned (review_required): this job has nothing
        # to execute. finalize_job's own token CAS is the fence here.
        if state in intent_ledger.TERMINAL_STATES:
            # The whole of the job an ended review mints (`_destroy_copy`): destroyed
            # before the finalize, so a crash between the two re-runs an
            # idempotent destroy rather than losing it. Never for
            # `review_required`, whose copy is the operator's call; a retry
            # starts a fresh upload, and its old copy is the sweep's.
            await _destroy_transit_best_effort(ctx, transit)
        async with uow.begin() as session:
            await finalize_job(session, job["id"], job["lease_token"], "cancelled")
        return CANCELLED
    if state == "publishing_ambiguous":
        # The reconciler owns it; this job's resume duty is already done.
        async with uow.begin() as session:
            await finalize_job(session, job["id"], job["lease_token"], "succeeded")
        return PARKED_AMBIGUOUS
    if state not in ("approved", "publishing"):
        raise ValueError(f"intent {ctx.intent_id} in unexpected state {state!r}")

    if ctx.publication is not None:
        # A lost answer and a status poll take precedence over new content
        # checks. A changed setting must not turn reconciliation into a dry run.
        if (
            ctx.unresolved("publish") is not None
            or ctx.intent["publish_step"] == "publish_called"
        ):
            ctx.dry_run = False
        elif not ctx.intent["cancel_requested"] and not ctx.intent.get("is_paused"):
            try:
                async with _leased_tx(uow, ctx.job) as session:
                    if state == "approved":
                        if await _park_if_removed(session, ctx):
                            return PARKED_REMOVED
                        if await _park_if_by_hand(session, ctx):
                            return PARKED_MANUAL
                    await ctx.verify_publication(session)
            except IntentNotApproved as changed:
                return await _after_admission_race(uow, ctx, transit, changed)

    if state == "approved":
        if ctx.intent["cancel_requested"]:
            return await _honour_cancel(uow, ctx, transit)
        if _by_hand(ctx, ctx.intent):
            # Go straight to review, before any capture or provider read.
            # Admission honours this observation even if the switch flips back
            # or the link goes.
            return await _commit_admission(uow, ctx, backoff_seconds, now_fn, transit)
        # Preparing a past post can let go of its container, which an unclear
        # publish call still needs.
        if (
            ctx.publication is None
            and ctx.intent.get("provider") == "instagram_past_posts"
            and not ctx.unclear
        ):
            from src.services.target import instagram_publish

            if past_posts is None:
                return await refused(
                    instagram_publish.PastPostsEffectRefused(
                        "past_posts_pipeline_not_configured"
                    )
                )
            try:
                await past_posts.prepare_capture(
                    engine=engine,
                    job=job,
                    intent_id=ctx.intent_id,
                    allow_fetch=not ctx.dry_run,
                )
            except (
                instagram_publish.PastPostsEffectRefused,
                media_adapters.MediaSourceFenceDrop,
                source_policy.MediaAdmissionPending,
                SourceReadRefused,
            ) as exc:
                return await refused(exc)
        if ctx.intent.get("is_paused") and not ctx.intent["cancel_requested"]:
            # Pause Posting holds an approved intent here, before the cap is
            # spent: the job waits and re-checks; the card keeps its line. A
            # cancel asked for meanwhile is honoured by `_admit`, not held.
            return await _defer_paused(uow, ctx, now_fn)
        outcome = await _admit(
            uow, ctx, meta, precheck, backoff_seconds, now_fn, transit=transit
        )
        if outcome is not None:
            return outcome
        # Flip committed — the ladder proceeds as a publishing intent (the
        # SQL predicates enforce state DB-side; nothing re-reads the snapshot).
        if ctx.dry_run:
            # Dry Run: everything a post does to the workspace — the cap
            # debit above, the rotation, the card — and no provider call.
            return await _confirm_dry_run(
                uow,
                ctx,
                now_fn=now_fn,
            )

    if state == "publishing" and ctx.intent["publish_step"] == "none" and not ctx.ops:
        # Flipped, nothing else done yet — the point a crash between the flip
        # and the dry-run confirm (or a pause landing mid-hold) re-enters.
        # A dry-run job must confirm as a dry run HERE, never fall into the
        # real ladder below; a paused workspace holds here too.
        if ctx.dry_run:
            return await _confirm_dry_run(
                uow,
                ctx,
                now_fn=now_fn,
            )
        if ctx.intent.get("is_paused") and not ctx.intent["cancel_requested"]:
            return await _defer_paused(uow, ctx, now_fn)
    elif state == "publishing" and ctx.dry_run:
        raise ValueError(
            f"intent {ctx.intent_id}: a dry-run job at step"
            f" {ctx.intent['publish_step']!r} — a dry run never climbs the ladder"
        )

    # -- resume protocol: unresolved permits FIRST ------------------------------
    pending_publish = ctx.unresolved("publish")
    if pending_publish is not None:
        return await _park(uow, ctx, pending_publish["id"])
    pending_container = ctx.unresolved("container_create")
    if pending_container is not None:
        async with _leased_tx(uow, ctx.job) as session:
            verdict = await provider_ops.resume_unresolved(
                session,
                op={"id": pending_container["id"], "op_kind": "container_create"},
                intent_id=ctx.intent_id,
            )
        if verdict != "repermit":
            raise ValueError(
                f"resume of container permit {pending_container['id']} returned "
                f"{verdict!r} — the container arm always repermits"
            )
        # An orphaned container is inert — continue this run from the create
        # (the next generation derives from MAX over committed ops rows).

    from src.services.target import instagram_publish

    try:
        if (
            ctx.publication is None
            and ctx.intent.get("provider") == "instagram_past_posts"
        ):
            if past_posts is None:
                raise instagram_publish.PastPostsEffectRefused(
                    "past_posts_pipeline_not_configured"
                )
            completed_publish = ctx.latest("publish")
            if ctx.unclear is None and not (
                ctx.intent["publish_step"] == "publish_called"
                and completed_publish is not None
                and completed_publish["state"] == "succeeded"
            ):
                await past_posts.prepare_resume(
                    engine=engine, job=job, intent_id=ctx.intent_id, transit=transit
                )
                ctx = await _load(uow, job)
        outcome = await _ladder(
            uow,
            ctx,
            engine=engine,
            meta=meta,
            transit=transit,
            media_fetch=media_fetch,
            backoff_seconds=backoff_seconds,
            now_fn=now_fn,
            sleep=sleep,
        )
    except (
        instagram_publish.PastPostsEffectRefused,
        media_adapters.MediaSourceFenceDrop,
        source_policy.MediaAdmissionPending,
        SourceReadRefused,
    ) as exc:
        return await refused(exc)
    await _tell_ops(ctx, ops_notice)
    return outcome


async def _load(uow, job: dict) -> Optional[_Ctx]:
    payload = job["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    intent_id = payload.get("intent_id")
    async with _leased_tx(uow, job) as session:
        row = (
            (
                await session.execute(
                    text(
                        "SELECT i.id, i.state, i.publish_step, i.cancel_requested,"
                        "       i.media_item_id, i.ig_account_id, i.ig_container_id,"
                        "       i.transit_asset_ref, i.cap_consumed_on, i.attempts_by_step,"
                        "       CASE WHEN i.owner_publication IS NULL THEN a.provider_account_ref"
                        "            ELSE i.provider_account_ref END AS provider_account_ref,"
                        "       i.owner_publication, i.workspace_id,"
                        "       w.is_paused, w.api_publishing_enabled,"
                        "       m.source_id, m.mime_type,"
                        "       m.link_url IS NOT NULL AS has_link,"
                        "       s.provider, s.config AS source_config, s.state AS source_state,"
                        "       COALESCE(a.posts_per_day, w.posts_per_day) AS eff_ppd,"
                        "       COALESCE(a.tz, w.tz) AS eff_tz,"
                        "       a.next_slot_at, w.repost_ttl_days,"
                        "       m.media_kind, m.provider_file_ref, m.file_name,"
                        # The rule that approved it, which its lines name;
                        # NULL for a person.
                        "       i.approval_rule"
                        "  FROM post_intents i"
                        "  JOIN ig_accounts a ON a.id = i.ig_account_id"
                        "  JOIN workspaces w ON w.id = i.workspace_id"
                        "  JOIN media_items m ON m.id = i.media_item_id"
                        "  LEFT JOIN media_sources s ON s.id = m.source_id"
                        "       AND s.workspace_id = m.workspace_id"
                        " WHERE i.id = :intent"
                    ),
                    {"intent": str(intent_id)},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            logger.error(
                "publish_pipeline job %s: intent %s not found", job["id"], intent_id
            )
            return None
        ops = (
            (
                await session.execute(
                    text(
                        "SELECT id, op_kind, state, generation, business_key,"
                        "       response_ref"
                        "  FROM provider_operations WHERE intent_id = :intent"
                    ),
                    {"intent": str(intent_id)},
                )
            )
            .mappings()
            .all()
        )
    ctx = _Ctx(job, dict(row), [dict(o) for o in ops])
    # The dry-run decision is the JOB's, snapshotted by `approve` when the
    # tapper was told "dry run" — never the workspace's live flag, which may
    # have moved since (a rehearsal that posts for real, or the reverse).
    ctx.dry_run = bool(payload.get("dry_run"))
    return ctx


def _local_date(ctx: _Ctx, now_fn) -> date:
    """The debit day, in the account's effective tz — service-side, with
    the fn_safe_tz rule applied at this site: an unresolvable zone
    degrades to UTC rather than aborting."""
    tz_name = ctx.tz
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001 — the rule IS "degrade, never abort"
        tz = timezone.utc
    return now_fn().astimezone(tz).date()


def _slot_at(ctx: _Ctx, now_fn) -> Optional[datetime]:
    """The account's next product slot when the clock has stamped one that
    is still ahead; None when it has not (the caller waits one fallback rung
    and says nothing on the card — a wait of a minute is not a wait the user
    should know about)."""
    slot = ctx.intent["next_slot_at"]
    if slot is not None and slot > now_fn():
        return slot
    return None


def _next_slot(
    ctx: _Ctx, now_fn, backoff_seconds
) -> tuple[Optional[datetime], datetime]:
    """The deferral target, as `(slot, run_at)`.

    `slot` is the account's next product slot when the clock has stamped one
    and None otherwise — the three callers each branch their card line on it,
    which is why this returns the pair rather than the target alone. `run_at`
    is that slot, or one backoff rung.
    """
    slot = _slot_at(ctx, now_fn)
    return slot, slot or now_fn() + timedelta(seconds=backoff_seconds[0])


async def _audit_deferral(
    session, ctx: _Ctx, *, reason: str, next_run_at: datetime, state: str
) -> None:
    """The 'cap_deferred' audit row — a direct (non-trigger) audit
    write, so it reads the actor GUCs exactly the way the
    triggers do rather than trusting parameters (`audit.ACTOR_FROM_GUCS`)."""
    await audit.record(
        session,
        workspace_id=ctx.workspace_id,
        entity_kind="post_intent",
        entity_id_sql=":intent",
        from_state=state,
        to_state=state,
        intent=ctx.intent_id,
        detail={
            "v": 1,
            "event": "cap_deferred",
            "reason": reason,
            "next_run_at": next_run_at.isoformat(),
        },
    )


async def _admit(
    uow, ctx: _Ctx, meta, precheck, backoff_seconds, now_fn, transit=None
) -> Optional[str]:
    """The admission gate for an `approved` intent: cancel honor, the
    advisory pre-check, then the flip. Returns an outcome to stop with,
    or None to continue into the ladder.

    Those three are the three helpers below it. Each stage owns its own
    transaction, and the pre-check's provider read stays outside every one of
    them."""
    if ctx.intent["cancel_requested"]:
        return await _honour_cancel(uow, ctx, transit)
    stop = await _advisory_precheck(uow, ctx, meta, precheck, backoff_seconds, now_fn)
    if stop is not None:
        return stop
    return await _commit_admission(uow, ctx, backoff_seconds, now_fn, transit)


async def _advisory_precheck(
    uow, ctx: _Ctx, meta, precheck, backoff_seconds, now_fn
) -> Optional[str]:
    """The advisory pre-check, immediately before the flip:
    Meta's own answer about the account's remaining quota. Returns
    `DEFERRED_META_CAP` to stop with, or None to go on to the flip."""
    # A story re-entering from a wait (the float) carries its
    # debit; the advisory pre-check would send it to the next slot with an
    # asset the sweep reaps — it was admitted once, and that answer stands.
    if (
        precheck is not None
        and not ctx.dry_run
        and ctx.intent.get("cap_consumed_on") is None
    ):
        # A provider read — deliberately OUTSIDE any transaction
        # ("immediately before the flip transaction"). Never for a dry run:
        # nothing reaches Instagram in a rehearsal, and Meta's cap must not
        # hold one that spends none of it. The workspace names
        # whose credential pays for the read: every other Meta call
        # in this pipeline passes it, and unscoped the token read crosses
        # tenants by ordering.
        verdict = await precheck.check(
            meta,
            ctx.intent["provider_account_ref"],
            workspace_id=ctx.workspace_id,
        )
        if verdict == DEFER:
            slot, run_at = _next_slot(ctx, now_fn, backoff_seconds)
            async with uow.begin() as session:
                await reschedule_job(
                    session,
                    ctx.job["id"],
                    ctx.job["lease_token"],
                    run_at=run_at,
                    restore_attempt=True,
                )
                await _audit_deferral(
                    session,
                    ctx,
                    reason="meta_advisory",
                    next_run_at=run_at,
                    state="approved",
                )
                if slot is not None:
                    # Meta's quota is a wait of hours like the cap's: said on
                    # the card.
                    await _say_waiting(session, ctx, next_run_at=slot)
            return DEFERRED_META_CAP
    return None


def _by_hand(ctx: _Ctx, facts) -> Optional[str]:
    """What leaves an approved story to a person after all, by the rule its
    approval was given under (`auto_approval.blocked_by`): the publishing
    switch went off, or its item got a link to add. None for neither, and for a
    dry run, which keeps the mode it was approved in. A login that is gone is
    met, and told, at the first call that needs it."""
    if ctx.dry_run:
        return None
    return auto_approval.blocked_by(
        api_publishing_enabled=bool(facts["api_publishing_enabled"]),
        has_login=True,
        dry_run=False,
        has_link=bool(facts["has_link"]),
    )


#: What the chats of a story whose item left the library hear.
ITEM_REMOVED_NOTICE = (
    "This Story's item was removed from the library, so it wasn't posted."
    " Choose Give up to end it. If you post it in Instagram yourself, choose"
    " I posted it myself."
)

#: How a story :func:`_by_hand` stops goes to review: its chats' notice, and the
#: error it records (type, message, and the kind its card's reason is told by).
_BY_HAND_REVIEWS = {
    "api_off": (
        "Direct publishing was off when this Story was ready. "
        "To post it yourself, choose Give up in Queue, wait for confirmation "
        "and check Instagram first. Give up stops only this attempt. "
        "Storydump may pick the same file again in a later slot. "
        "To retry, turn publishing back on and reopen Queue.",
        ("PublishingDisabled", "direct publishing was off", "publishing_disabled"),
    ),
    "link": (
        "This Story has a link to add, and Storydump can't add links, so it"
        " wasn't posted. Post it in Instagram with the link, which is in the"
        " Queue, then choose I posted it myself.",
        ("LinkToAdd", "the item had a link to add", "link_to_add"),
    ),
}


async def _park_if_by_hand(session, ctx: _Ctx) -> bool:
    """Stop a waiting approval before it spends a new debit or starts an attempt.

    The lease transaction already locks the workspace and intent. Read the
    switch and the item's link again here because preparation and the quota read
    ran outside it. After the flip, a publishing intent owns its permits and
    recovery as usual, and goes out as it was.
    """
    block = _by_hand(ctx, ctx.intent)
    if block is None:
        now = await readers.row(
            session,
            "SELECT w.api_publishing_enabled, m.link_url IS NOT NULL AS has_link"
            "  FROM workspaces w"
            "  JOIN media_items m ON m.workspace_id = w.id AND m.id = :media"
            " WHERE w.id = :ws",
            ws=ctx.workspace_id,
            media=str(ctx.intent["media_item_id"]),
        )
        block = _by_hand(ctx, now)
    if block is None:
        return False
    notice, error = _BY_HAND_REVIEWS[block]
    await _park_unstarted(session, ctx, notice=notice, error=error)
    return True


async def _park_unstarted(session, ctx: _Ctx, *, notice: str, error: tuple) -> None:
    """Hand back an approved story that is not started, with *error* (type,
    message, and the kind its card's reason is told by) and *notice*, and end
    its job. A cancel that was asked for comes first."""
    if await session.scalar(
        text("SELECT cancel_requested FROM post_intents WHERE id = :intent"),
        {"intent": ctx.intent_id},
    ):
        # Use the flip's existing late-cancel path, including refund and cleanup.
        raise IntentNotApproved("cancel requested before manual review")
    error_type, message, kind = error
    # A story the switch stopped is offered no "It posted"
    # (`intent_ledger.STOPPED_BY_SWITCH_SQL`). One with an unclear call may be
    # out, so it parks with that question instead.
    unclear = ctx.unclear is not None
    parked = await park_for_review(
        session,
        workspace_id=ctx.workspace_id,
        intent_id=ctx.intent_id,
        from_state="approved",
        tz=ctx.tz,
        notice=UNCLEAR_NOTICE if unclear else notice,
        error=_review_error(
            error_type, message, "publish_unclear" if unclear else kind
        ),
    )
    if not parked:
        raise IntentNotApproved("story moved before manual review")
    await finalize_job(
        session, ctx.job["id"], ctx.job["lease_token"], "review_required"
    )


async def _park_if_removed(session, ctx: _Ctx) -> bool:
    """Hand back a story whose item left the library after its approval, with the
    folder it came from (`intent_ledger.ITEM_REMOVED_SQL`), a dry run's too.

    Read in the transaction that would start the story, and after a pause, so
    the item it has now decides: a folder that was picked again, or another
    connected one that lists the item, still posts it. Like the switch and the
    link, a removal stops nothing once the story is `publishing`: a call to
    Instagram cannot be taken back, and a story that waits between two tries has
    stepped back and is asked again here.
    """
    if not await session.scalar(
        text(
            f"SELECT {intent_ledger.ITEM_REMOVED_SQL} AS removed FROM media_items m"
            " WHERE m.id = :media AND m.workspace_id = :ws"
        ),
        {"media": str(ctx.intent["media_item_id"]), "ws": ctx.workspace_id},
    ):
        return False
    await _park_unstarted(
        session,
        ctx,
        notice=ITEM_REMOVED_NOTICE,
        error=("ItemRemoved", "the item was removed from the library", "item_removed"),
    )
    return True


async def _park_if_stale(session, ctx: _Ctx) -> bool:
    """Hand an approval older than the TTL back to its workspace, as the reaper
    does. After a long pause this job can meet the story before the reaper's
    next beat, and nothing approved so long ago goes out unasked.
    """
    ttl = ctx.approved_ttl_seconds
    if ttl is None or not await session.scalar(
        text(
            f"SELECT {_PAST_TTL_SQL} AND NOT i.cancel_requested"
            "  FROM post_intents i WHERE i.id = :intent AND i.workspace_id = :ws"
        ),
        {"ttl": int(ttl), "intent": ctx.intent_id, "ws": ctx.workspace_id},
    ):
        return False
    parked = await _park_stale(
        session,
        workspace_id=ctx.workspace_id,
        intent_id=ctx.intent_id,
        tz=ctx.tz,
        older_than_seconds=ttl,
        unclear=ctx.unclear is not None,
    )
    if not parked:
        raise IntentNotApproved("story moved before review")
    await finalize_job(
        session, ctx.job["id"], ctx.job["lease_token"], "review_required"
    )
    return True


async def _commit_admission(
    uow, ctx: _Ctx, backoff_seconds, now_fn, transit
) -> Optional[str]:
    """Return a removed item's story, a manual or a stale one to review, or flip
    `approved → publishing` with the cap debit and account lock. Only a
    successful flip returns None. A late cancel takes precedence over review. A
    busy account or spent cap reschedules the job. On a race, roll back and
    follow the intent's state.
    """
    try:
        async with _leased_tx(uow, ctx.job) as session:
            # First: no switch turned on and no link taken away brings the item
            # back.
            if await _park_if_removed(session, ctx):
                return PARKED_REMOVED
            if await _park_if_by_hand(session, ctx):
                return PARKED_MANUAL
            if await _park_if_stale(session, ctx):
                return PARKED_STALE
            if (
                ctx.publication is not None
                and ctx.intent["publish_step"] != "publish_called"
            ):
                await ctx.verify_publication(session)
            flip = await publish_cap.flip_to_publishing(
                session,
                intent_id=ctx.intent_id,
                workspace_id=ctx.workspace_id,
                ig_account_id=str(ctx.intent["ig_account_id"]),
                local_date=_local_date(ctx, now_fn),
                effective_cap=int(ctx.intent["eff_ppd"]),
            )
            if flip is FlipOutcome.PROCEED:
                deferred = None
                if ctx.count("busy_waits"):
                    await _bump(session, ctx, busy_waits=0)
            elif flip is FlipOutcome.CANCELLED:
                # The flip refused a cancel that landed after `_load`'s
                # snapshot: the same honor as the snapshot's,
                # in this transaction.
                deferred = CANCELLED
                await _cancel_in(session, ctx)
            else:
                busy = flip is FlipOutcome.BUSY
                slot = None
                if busy:
                    waits = ctx.count("busy_waits")
                    seconds = BUSY_RETRY_SECONDS[
                        min(waits, len(BUSY_RETRY_SECONDS) - 1)
                    ]
                    run_at = now_fn() + timedelta(seconds=seconds)
                    await _bump(session, ctx, busy_waits=waits + 1)
                else:
                    slot, run_at = _next_slot(ctx, now_fn, backoff_seconds)
                await reschedule_job(
                    session,
                    ctx.job["id"],
                    ctx.job["lease_token"],
                    run_at=run_at,
                    restore_attempt=True,
                )
                await _audit_deferral(
                    session,
                    ctx,
                    reason="exclusive" if busy else "cap",
                    next_run_at=run_at,
                    state="approved",
                )
                if slot is not None:
                    # A wait of hours is said on the card; a wait of seconds —
                    # the busy re-check, the one-minute fallback when no slot
                    # is stamped — is not. The day's
                    # count is at its cap, so a slot later today cannot post:
                    # the line promises tomorrow.
                    await _say_waiting(session, ctx, next_run_at=slot, day_spent=True)
                deferred = DEFERRED_BUSY if busy else DEFERRED_CAP
    except IntentNotApproved as changed:
        return await _after_admission_race(uow, ctx, transit, changed)
    if deferred == CANCELLED:
        await _destroy_transit_best_effort(ctx, transit)
    return deferred


async def _after_admission_race(uow, ctx, transit, changed):
    # (1,0): a race moved the intent while we held the job. The UoW
    # rolled back (debit included). Route on what it became.
    async with _leased_tx(uow, ctx.job) as session:
        row = (
            await session.execute(
                text(
                    "SELECT state, cancel_requested FROM post_intents"
                    " WHERE id = :intent"
                ),
                {"intent": ctx.intent_id},
            )
        ).one()
        if row.state in intent_ledger.TERMINAL_STATES:
            await finalize_job(
                session, ctx.job["id"], ctx.job["lease_token"], "cancelled"
            )
        elif row.state == "approved" and row.cancel_requested:
            # The cancel landed inside the flip's window: the flip's own
            # WHERE refused it and the debit rolled back. The route is the
            # cancel's — the refund and the destroy a stepped-back story carries
            # — never a crash rung.
            await _cancel_in(session, ctx)
        else:
            raise changed
    # Either way the story is terminal now: its transit copy goes.
    await _destroy_transit_best_effort(ctx, transit)
    return CANCELLED


async def _cancel_in(session, ctx: _Ctx) -> None:
    """`approved → cancelled` in the caller's transaction, with the refund a
    stepped-back story carries taken FIRST (the terminal freeze forbids a
    refund after the flip) and the job finalized. A story with an unclear call
    may be out, so it ends as one a member gives up in review does
    (`command_executors._give_up`): the debit stays, the call ends `failed`."""
    if ctx.intent.get("cap_consumed_on") is not None and ctx.unclear is None:
        await publish_cap.refund_cap(
            session,
            intent_id=ctx.intent_id,
            workspace_id=ctx.workspace_id,
            ig_account_id=str(ctx.intent["ig_account_id"]),
        )
    cancelled = (
        await session.execute(
            text(
                "UPDATE post_intents SET state = 'cancelled'"
                " WHERE id = :intent AND state = 'approved' RETURNING id"
            ),
            {"intent": ctx.intent_id},
        )
    ).fetchone()
    if cancelled is None:
        # The reaper's cancel leg (`fn_reaper_sweep` cancel leg) ends a flagged story that owes no
        # refund; a sweep landing after this job's load leaves the row already
        # `cancelled`, and the job's work is done. A debited row only gets here
        # with an unclear call: any other's refund above meets the terminal
        # freeze first.
        state = await intent_ledger.current_state(session, ctx.intent_id)
        if state != "cancelled":
            raise ValueError(
                f"intent {ctx.intent_id} left 'approved' during cancel honor"
            )
    await _settle_unclear(session, ctx, outcome="failed", verdict="cancelled")
    await finalize_job(session, ctx.job["id"], ctx.job["lease_token"], "cancelled")


async def _settle_unclear(session, ctx: _Ctx, *, outcome: str, **evidence) -> None:
    """End the story's unclear publish call, if it has one, with *evidence* of
    how it went beside what Meta answered."""
    call = ctx.unclear
    if call is None:
        return
    await provider_ops.resolve_permit(
        session,
        op_id=call["id"],
        outcome=outcome,
        response_ref={**_response(call), **evidence},
        from_state="ambiguous",
    )
    call["state"] = outcome


def _response(op: Optional[dict]) -> dict:
    """What an operation recorded (`response_ref`), empty for none."""
    ref = (op or {}).get("response_ref") or {}
    return json.loads(ref) if isinstance(ref, str) else ref


async def _destroy_transit_best_effort(ctx: _Ctx, transit) -> None:
    """Once the story's end has committed — posted, failed, cancelled, given
    up — its transit asset is destroyed best-effort; the
    sweep is the guarantee. Never inside a transaction — a provider call. No
    ref (the fetch rung failed, a dry run) is a no-op, and a failed destroy
    is logged and swallowed: the story's outcome is already the database's.

    The ref stays on the row: every caller runs after a terminal commit, and
    the terminal freeze makes the row immutable."""
    ref = ctx.intent.get("transit_asset_ref")
    if ctx.intent.get("provider") == "instagram_past_posts":
        if ctx.past_posts is not None:
            await ctx.past_posts.cleanup_owned(
                engine=ctx.job["_past_posts_engine"],
                workspace_id=ctx.workspace_id,
                intent_id=ctx.intent_id,
                transit=transit,
            )
        return
    if not ref or transit is None:
        return
    try:
        await transit.destroy(ref, media_kind=ctx.intent["media_kind"])
    except Exception:  # noqa: BLE001 — the sweep owns what this misses
        logger.warning(
            "publish_pipeline intent %s: transit destroy failed;"
            " the sweep will reap it",
            ctx.intent_id,
            exc_info=True,
        )


async def _honour_cancel(uow, ctx: _Ctx, transit) -> str:
    """The snapshot's cancel (`cancel_requested` seen at `_load`)."""
    async with _leased_tx(uow, ctx.job) as session:
        await _cancel_in(session, ctx)
    await _destroy_transit_best_effort(ctx, transit)
    return CANCELLED


async def _park(uow, ctx: _Ctx, op_id) -> str:
    """An unresolved publish permit is NEVER re-called. Park."""
    async with _leased_tx(uow, ctx.job) as session:
        verdict = await provider_ops.resume_unresolved(
            session,
            op={"id": op_id, "op_kind": "publish"},
            intent_id=ctx.intent_id,
        )
        await finalize_job(session, ctx.job["id"], ctx.job["lease_token"], "succeeded")
    if verdict != "parked":
        raise ValueError(
            f"resume of publish permit {op_id} returned {verdict!r} — the "
            "publish arm always parks"
        )
    return PARKED_AMBIGUOUS


@dataclass(frozen=True)
class _Wait:
    """How a float is audited: its class, its rung index and the story's
    counters, carried as one object through the call sites of
    `_retry_or_poison`.

    *kind* is the class recorded on the wait (the `wait=` string).
    *attempt* is the count that indexes the rung (a class's own, e.g.
    `fetch_waits`; the job's attempts when None), *spent* says the class's
    ladder is exhausted (the job's budget when None), *counters* merge into
    `attempts_by_step`, and *restore_attempt* keeps the job's attempt for the
    classes whose bound is their own ladder.
    """

    kind: str = "retry"
    attempt: Optional[int] = None
    spent: Optional[bool] = None
    counters: Optional[dict] = None
    restore_attempt: bool = False


async def _retry_or_poison(
    uow,
    ctx: _Ctx,
    backoff_seconds,
    now_fn,
    *,
    resolve_op_id=None,
    resolve_outcome: str = "failed",
    resolve_response: Optional[dict] = None,
    step_back_to: Optional[str] = None,
    error: dict,
    poison_now: bool = False,
    wait: _Wait = _Wait(),
    notice: Optional[str] = None,
    spec_drift: bool = False,
) -> str:
    """The retryable-failure edge: reschedule on the ladder while the budget
    holds; poison (`publishing → review_required`, debit retained) when it
    is spent. *error* is why, the story's `last_error` from now on: every
    failure records its own, so the card of a story this poisons never shows
    an earlier attempt's (`_review_error` when no provider error explains it).
    *resolve_op_id* records a definitive failure on the permit in the same
    transaction, or with *resolve_outcome* `ambiguous` an unclear answer;
    *step_back_to* rewinds the ladder (the dead- or gone-container case).
    A story this poisons while a publish call is unclear may be out: it goes
    to its people with that question, not as a failure.

    The float: every wait STEPS BACK — `publishing → approved` in
    this same transaction, progress and debit kept, so the account's slot is
    free while the story waits — and is audited with its class, its rung and
    the story's counters. That description is *wait*, a `_Wait`; the outcome
    keywords above it say what happened, which is a different thing and stays
    spelled out.
    """
    attempts = int(ctx.job["attempts"])
    # *poison_now*: the failure cannot be retried into success (a dead
    # credential) — skip the ladder, hand the intent to a human at once.
    spent = wait.spent
    if spent is None:
        spent = attempts >= int(ctx.job["max_attempts"])
    exhausted = poison_now or spent
    if spec_drift and exhausted and error is not None:
        # The story ends on a refusal of Meta's that may be about its file:
        # recorded with our facts on the permit, else beside the reason.
        drift = _note_drift(ctx, error["error"])
        if resolve_op_id is not None:
            resolve_response = {**(resolve_response or {}), "spec_drift": drift}
        else:
            error = {**error, "error": {**error["error"], "spec_drift": drift}}
    if exhausted and (resolve_outcome == "ambiguous" or ctx.unclear is not None):
        why = refusal_evidence.evidence("publish_unclear")
        error = {**error, "error": {**error["error"], "refusal": why}}
        notice = UNCLEAR_NOTICE
    now = now_fn()
    async with _leased_tx(uow, ctx.job) as session:
        # The reason, on the row, for whichever surface reads it next —
        # the operator's review queue or the customer notice. Written
        # before the flip; `review_required` is not terminal-frozen.
        await session.execute(
            text(
                "UPDATE post_intents SET last_error = CAST(:e AS jsonb) WHERE id = :intent"
            ),
            {"e": json.dumps(error), "intent": ctx.intent_id},
        )
        if resolve_op_id is not None:
            await provider_ops.resolve_permit(
                session,
                op_id=resolve_op_id,
                outcome=resolve_outcome,
                response_ref=resolve_response,
            )
        if wait.counters:
            await _bump(session, ctx, **wait.counters)
        # `step_back_to` is the caller saying the artifacts BEYOND that rung are
        # abandoned — the dead- and gone-container paths. So it is also the
        # signal for whether `ig_container_id` still points at anything, and
        # it is the right discriminator on BOTH branches below.
        #
        # It must NOT be a blanket clear on poison. Poison is shared by every
        # retryable class: a poison after a failed PUBLISH leaves a container
        # that is still live and reusable, and nulling its id there would throw
        # away a valid pointer. Only a caller that rewound past the container
        # rung is telling us the container is gone.
        drop_container = ", ig_container_id = NULL" if step_back_to else ""
        # A step back to `none` is the caller saying the UPLOAD is abandoned
        # too (the swept asset): the ref goes with the container, and the next
        # run uploads afresh.
        if step_back_to == "none":
            drop_container += ", transit_asset_ref = NULL"
        if exhausted:
            moved = (
                await session.execute(
                    text(
                        "UPDATE post_intents SET state = 'review_required'"
                        + drop_container
                        + " WHERE id = :intent AND state = 'publishing' RETURNING id"
                    ),
                    {"intent": ctx.intent_id},
                )
            ).fetchone()
            if moved is None:
                raise ValueError(
                    f"intent {ctx.intent_id} left 'publishing' during poison"
                )
            # Said at once, not six hours later: the courtesy every park is
            # owed (`tell_review`), so a chat that holds no card of the story
            # gets its review card. The reconciler's own notice reads the
            # latch and stays silent; the latch is stamped only when an
            # audience heard, so a workspace with no push binding at poison
            # time keeps its six-hour backstop (`reconciler.py`).
            await tell_review(
                session,
                workspace_id=ctx.workspace_id,
                intent_id=ctx.intent_id,
                tz=ctx.tz,
                notice=notice or _poison_notice(ctx, now),
                at=now,
            )
            await finalize_job(
                session, ctx.job["id"], ctx.job["lease_token"], "review_required"
            )
            ctx.gave_up_on = error["error"]
            return POISONED
        if step_back_to is not None:
            await session.execute(
                text(
                    "UPDATE post_intents SET publish_step = :step"
                    + drop_container
                    + " WHERE id = :intent AND state = 'publishing'"
                ),
                {"step": step_back_to, "intent": ctx.intent_id},
            )
        index = (wait.attempt if wait.attempt is not None else attempts) - 1
        rung = backoff_seconds[max(0, min(index, len(backoff_seconds) - 1))]
        run_at = now + timedelta(seconds=rung)
        await reschedule_job(
            session,
            ctx.job["id"],
            ctx.job["lease_token"],
            run_at=run_at,
            restore_attempt=wait.restore_attempt,
        )
        # The wait itself: out of the slot, on the record.
        await _step_back(session, ctx)
        if not ctx.counters().get("float_since"):
            await _bump(session, ctx, float_since=now.isoformat())
        await _audit_wait(
            session,
            ctx,
            wait=wait.kind,
            rung=index + 1,
            seconds=rung,
            next_run_at=run_at,
        )
    return RETRY_SCHEDULED


def _poison_notice(ctx: _Ctx, now: datetime) -> str:
    """The one sentence the workspace hears when a story parks:
    how long Instagram was tried when the float's start is on the row."""
    since = ctx.counters().get("float_since")
    if since:
        try:
            started = datetime.fromisoformat(str(since))
            minutes = max(1, int((now - started).total_seconds() // 60))
            return (
                f"A story couldn't be posted after {minutes} minutes of trying and"
                " needs attention: choose on its card, or open the Queue on the web."
            )
        except (ValueError, TypeError):
            pass
    return (
        "A story couldn't be posted after several tries and needs"
        " attention: choose on its card, or open the Queue on the web."
    )


#: The sentence the workspace hears when a story's frame is outside Meta's
#: story spec (`media_validation.judge_derivation`): its card says which line
#: and what was measured.
SPEC_REFUSED_NOTICE = (
    "A story couldn't be posted: its file is outside Instagram's story"
    " limits. Its card says why: choose there, or open the Queue on the web."
)

#: The sentence the workspace hears when a story parks that may be out
#: (`_Ctx.unclear`): it must not say that the story couldn't be posted.
UNCLEAR_NOTICE = (
    "A story needs attention: Instagram didn't say whether it was posted. Check"
    " your story first, then choose on its card, or open the Queue on the web."
)


async def _bump(session, ctx: _Ctx, **changes) -> dict:
    """Merge *changes* into the story's `attempts_by_step`, on the row (`||`,
    never a wholesale write from this copy, so a key another writer adds
    while the job holds the story survives) and on the context."""
    merged = {**ctx.counters(), **changes}
    await session.execute(
        text(
            "UPDATE post_intents SET attempts_by_step ="
            " COALESCE(attempts_by_step, '{}'::jsonb) || CAST(:c AS jsonb)"
            " WHERE id = :intent"
        ),
        {"c": json.dumps(changes), "intent": ctx.intent_id},
    )
    ctx.intent["attempts_by_step"] = merged
    return merged


async def _step_back(session, ctx: _Ctx) -> None:
    """`publishing → approved` (edge `post_intent_transitions`): the story waits outside the
    account's slot with its progress and its debit intact. A zero-row update
    is a race the caller must hear about, as every checkpoint's is."""
    moved = (
        await session.execute(
            text(
                "UPDATE post_intents SET state = 'approved'"
                " WHERE id = :intent AND state = 'publishing' RETURNING id"
            ),
            {"intent": ctx.intent_id},
        )
    ).fetchone()
    if moved is None:
        raise ValueError(f"intent {ctx.intent_id} left 'publishing' during a wait")
    ctx.intent["state"] = "approved"


async def _audit_wait(
    session, ctx: _Ctx, *, wait: str, rung: int, seconds: float, next_run_at: datetime
) -> None:
    """The wait's own audit row: the trigger's `publishing →
    approved` row carries no detail, so the class, the rung and the story's
    counters ride a direct row in `_audit_deferral`'s shape."""
    await audit.record(
        session,
        workspace_id=ctx.workspace_id,
        entity_kind="post_intent",
        entity_id_sql=":intent",
        from_state="approved",
        to_state="approved",
        intent=ctx.intent_id,
        detail={
            "v": 1,
            "event": "float_wait",
            "class": wait,
            "rung": rung,
            "seconds": seconds,
            "next_run_at": next_run_at.isoformat(),
            "counters": ctx.counters(),
        },
    )


async def _say_waiting(
    session, ctx: _Ctx, *, next_run_at: datetime, day_spent: bool = False
) -> None:
    """A wait the user should know about — hours, a cap — is said on the
    card's line ("✅ Approved · posts tomorrow 09:00"); no notice. A wait
    of seconds says nothing. *day_spent* is the local cap's case: a slot
    later today cannot post, so the line promises tomorrow."""
    line = prompts.waiting_line(
        next_run_at,
        tz=ctx.tz,
        now=datetime.now(timezone.utc),
        day_spent=day_spent,
        rule=ctx.intent.get("approval_rule"),
    )
    await outbox.restate_everywhere(
        session,
        workspace_id=ctx.workspace_id,
        intent_id=ctx.intent_id,
        outcome_text=line,
    )


async def _permit(engine, ctx: _Ctx, *, op_kind: str, generation: int) -> dict:
    """The permit transaction on its OWN connection: tenant + actor GUCs
    applied transaction-locally, then `acquire_permit` (which owns the commit).
    Never inside a UoW — the permit tx must commit before the provider call,
    and `acquire_permit` commits the connection it is handed."""
    async with engine.connect() as conn:
        await apply_gucs(conn, tenant_id=ctx.workspace_id, actor_kind="system")
        if ctx.publication is not None:
            from src.services.target import instagram_publish

            # Keep the source lock through the permit commit and its lease CAS.
            await instagram_publish.lock_pipeline(
                conn,
                workspace_id=ctx.workspace_id,
                intent_id=ctx.intent_id,
                capability=getattr(ctx.past_posts, "capability", None),
            )
            await ctx.verify_publication(conn)
        return await provider_ops.acquire_permit(
            conn,
            workspace_id=ctx.workspace_id,
            intent_id=ctx.intent_id,
            job_id=ctx.job["id"],
            lease_token=ctx.job["lease_token"],
            op_kind=op_kind,
            generation=generation,
            past_posts_capability=getattr(ctx.past_posts, "capability", None),
        )


async def _route_readiness(
    uow, ctx: _Ctx, meta, sleep, backoff_seconds, now_fn, *, transit
) -> Optional[str]:
    """One bounded readiness segment, routed. Returns the outcome to stop
    with, or None when the container is ready and the caller continues.

    Both rungs that poll a container — `container_created` and `publish_called`
    — route the verdict here, the `ContainerDead` error dict included.
    A verdict that means one thing on one rung and another on the next is
    exactly the drift a second copy produces, so the routing lives once.

    The poll also answers for an unclear publish call (`_Ctx.unclear`). Meta
    answered that call, so it is over, and FINISHED says that it did not land.
    Of a call whose answer was lost it cannot say that (`reconciler.py`).

    No transaction is open across the poll: `_await_ready` is the provider
    call and every branch below opens its own.
    """
    verdict = await _await_ready(ctx, meta, sleep)
    if verdict == "published":
        return await _confirm(uow, ctx, transit=transit, now_fn=now_fn)
    if ctx.unclear is not None and verdict in ("ready", "dead"):
        async with _leased_tx(uow, ctx.job) as session:
            await _settle_unclear(
                session,
                ctx,
                outcome="failed",
                status_code=str(ctx.dead_status or "FINISHED"),
            )
    if verdict == "dead":
        # The container is definitively gone; a NEW one needs a fresh
        # create (and a fresh generation) from the still-valid transit
        # asset — step back, retry on the ladder.
        status_code = str(ctx.dead_status)
        status = getattr(ctx.dead_status, "reason", None)
        return await _retry_or_poison(
            uow,
            ctx,
            backoff_seconds,
            now_fn,
            step_back_to="transit_uploaded",
            error={
                "v": 1,
                "error": {
                    "type": "ContainerDead",
                    "code": None,
                    "message": "Meta reported the container ERROR or EXPIRED —"
                    " the media at the delivery URL could not be processed",
                    "status_code": status_code,
                    "status": status,
                    # Why, in Instagram's own status, for the review card's
                    # line (`prompt_rendering.outcome_line`) should the ladder
                    # be spent.
                    "refusal": refusal_evidence.evidence(
                        "container_dead", status_code=status_code, status=status
                    ),
                },
            },
            # A container Meta would not process; an EXPIRED one only waited
            # too long.
            spec_drift=status_code == "ERROR",
        )
    if verdict == "unauthorized":
        return await _retry_or_poison(
            uow,
            ctx,
            backoff_seconds,
            now_fn,
            error=_error_of(ctx.poll_error),
            poison_now=True,
        )
    if verdict == "pending":
        return await _retry_or_poison(
            uow,
            ctx,
            backoff_seconds,
            now_fn,
            error=_review_error(
                "ContainerNotReady",
                "the container was not reported ready before the poll ran out",
                "container_pending",
                tries=int(ctx.job["attempts"]),
            ),
        )
    return None


async def _reviewed_media(uow, ctx: _Ctx, media_fetch) -> bytes:
    """Verify the download outside a transaction and recheck its authority
    before uploading or reusing an earlier transit copy."""
    async with _leased_tx(uow, ctx.job) as session:
        await ctx.verify_publication(session)
    try:
        media = await media_fetch(dict(ctx.intent))
    except (MediaError, MediaLostResponse, StorydumpError, httpx.HTTPError):
        raise owner_publication.PublicationChanged from None
    owner_publication.verify_media(ctx.publication, media)
    async with _leased_tx(uow, ctx.job) as session:
        await ctx.verify_publication(session)
    return media


async def _ladder(
    uow,
    ctx: _Ctx,
    *,
    engine,
    meta,
    transit,
    media_fetch,
    backoff_seconds,
    now_fn,
    sleep,
) -> str:
    """The checkpoint ladder for a `publishing` intent, entered at
    ``publish_step`` and driven forward one checkpoint at a time."""
    step = ctx.intent["publish_step"]

    if ctx.publication is not None and step not in ("none", "publish_called"):
        # A resumed upload or container is usable only for the same file.
        await _reviewed_media(uow, ctx, media_fetch)

    if step == "none":
        # The fetch and the upload are provider calls too (Drive, Cloudinary),
        # and a typed failure out of this rung would otherwise reach the
        # loop's blanket reschedule — every minute, forever, the intent stuck
        # in `publishing` with its cap debit and `uq_publish_exclusive` held,
        # so every later intent on the account is deferred. A
        # file that is gone or too large is terminal: fail + refund. Every
        # other TYPED failure (Drive's, the transit store's, the floor's, the
        # transport's) rides the ladder and, exhausted, lands on a human. An
        # untyped exception still propagates: a crash must look like a crash.
        try:
            media = (
                await _reviewed_media(uow, ctx, media_fetch)
                if ctx.publication is not None
                else await media_fetch(dict(ctx.intent))
            )
            ref = await transit.upload(
                media,
                workspace_id=ctx.workspace_id,
                media_kind=ctx.intent["media_kind"],
            )
        except MediaTerminalError as exc:
            logger.warning(
                "publish_pipeline intent %s: media unavailable (%s) — failing",
                ctx.intent_id,
                type(exc).__name__,
            )
            return await _fail_terminal(
                uow, ctx, op_id=None, exc=exc, transit=transit, now_fn=now_fn
            )
        except (MediaError, MediaLostResponse, StorydumpError, httpx.HTTPError) as exc:
            logger.warning(
                "publish_pipeline intent %s: fetch/upload failed (%s) — retrying",
                ctx.intent_id,
                type(exc).__name__,
            )
            return await _retry_or_poison(
                uow, ctx, backoff_seconds, now_fn, error=_error_of(exc)
            )
        async with _leased_tx(uow, ctx.job) as session:
            advanced = (
                await session.execute(
                    text(
                        "UPDATE post_intents SET transit_asset_ref = :ref,"
                        " owner_publication = CAST(:pin AS jsonb),"
                        " publish_step = 'transit_uploaded'"
                        " WHERE id = :intent AND state = 'publishing' RETURNING id"
                    ),
                    {
                        "ref": ref,
                        "intent": ctx.intent_id,
                        "pin": ctx.checkpoint("transit", ref),
                    },
                )
            ).fetchone()
        if advanced is None:
            raise ValueError(f"intent {ctx.intent_id} left 'publishing' mid-ladder")
        ctx.intent["transit_asset_ref"] = ref
        step = "transit_uploaded"

    if step == "transit_uploaded":
        # The fresh-url round: a refused fetch is retried AT ONCE
        # with a url Meta has never seen for this story — variant n, where n is
        # the story's refusal count, so no round re-offers a refused url — up
        # to FRESH_URLS_PER_ROUND per run; then the story steps back and waits.
        # A fresh url for a VIDEO is a fresh encode — tens of seconds, not the
        # probe's budget — so a refused video offers no fresh urls: it steps
        # back at once and offers the same url after the wait, accepted at
        # +30 s in 10 of 17 trials.
        fresh_budget = (
            FRESH_URLS_PER_ROUND if ctx.intent["media_kind"] == "image" else 0
        )
        fresh_this_run = 0
        while True:
            if ctx.publication is not None and fresh_this_run:
                await _reviewed_media(uow, ctx, media_fetch)
            variant = ctx.count("fetch_refusals") if fresh_budget else 0
            # The frame must SERVE before Meta is told to fetch it (Meta's
            # fetch arrives within a second of the container call, and a frame
            # not yet serving is a lost post). A transit store without a
            # readiness probe is taken as ready.
            ready = getattr(transit, "ready", None)
            readiness = (
                await ready(
                    ctx.intent["transit_asset_ref"],
                    media_kind=ctx.intent["media_kind"],
                    sleep=sleep,
                    variant=variant,
                )  # the budget is the store's, per media kind
                if ready is not None
                else None
            )
            # What the worker itself saw of the frame, kept beside Meta's
            # answer on the permit.
            probe = getattr(readiness, "observation", None)
            ctx.probe = probe
            if ready is not None and not readiness:
                logger.warning(
                    "publish_pipeline intent %s: the story frame is not serving yet —"
                    " retrying on the ladder rather than handing Meta a dead URL"
                    " (the probe saw %s)",
                    ctx.intent_id,
                    probe,
                )
                not_ready = _error_of(
                    TransitNotReady("story frame not serving within budget")
                )
                not_ready["error"]["probe"] = probe
                # A 404 after the probe's budget is an asset the CDN does not
                # know — swept while the story waited past the transit TTL (a
                # weekend without slots, a long pause) — so the story
                # steps back to step `none` without its ref and the next run
                # uploads again. Any other answer is "not yet": the asset and
                # the step stay.
                gone = bool(probe) and probe.get("status") in (404, 410)
                return await _retry_or_poison(
                    uow,
                    ctx,
                    backoff_seconds,
                    now_fn,
                    error=not_ready,
                    step_back_to="none" if gone else None,
                )
            # What the probe read of the frame is judged against Meta's story
            # spec before Meta is told to fetch it. No retry re-encodes the
            # file, so a breach parks the story at once, its reason on its
            # card.
            try:
                media_validation.judge_derivation(probe, ctx.intent["media_kind"])
            except media_validation.UnsupportedMedia as exc:
                logger.warning(
                    "publish_pipeline intent %s: the story frame is outside"
                    " Meta's story spec (%s, measured %s) — parked for review"
                    " before any container call",
                    ctx.intent_id,
                    exc,
                    exc.measured,
                )
                # The check and its values, where the card reads a refusal.
                refused = _error_of(exc)
                refused["error"]["refusal"] = refusal_evidence.evidence(
                    "local_validation",
                    state="unsupported",
                    check=str(exc),
                    measured=exc.measured,
                    matrix_version=media_validation.MATRIX_VERSION,
                )
                return await _retry_or_poison(
                    uow,
                    ctx,
                    backoff_seconds,
                    now_fn,
                    error=refused,
                    poison_now=True,
                    notice=SPEC_REFUSED_NOTICE,
                )
            generation = ctx.next_generation("container_create")
            permit = await _permit(
                engine, ctx, op_kind="container_create", generation=generation
            )
            # The next fresh url's permit must see this one:
            # `next_generation` reads `ctx.ops`, loaded once.
            ctx.ops.append(
                {
                    "id": permit["id"],
                    "op_kind": "container_create",
                    "generation": generation,
                    "state": "permitted",
                }
            )
            media_url = transit.delivery_url(
                ctx.intent["transit_asset_ref"],
                media_kind=ctx.intent["media_kind"],
                variant=variant,
            )
            started = time.perf_counter()
            try:
                container_id = await meta.create_container(
                    ctx.intent["provider_account_ref"],
                    media_url=media_url,
                    media_kind=ctx.intent["media_kind"],
                    workspace_id=ctx.workspace_id,
                )
            except MetaTerminalError as exc:
                if exc.code == FETCH_FAILED_CODE:
                    elapsed_ms = ms_since(started)
                    refusals = ctx.count("fetch_refusals") + 1
                    record = _permit_record(
                        {
                            "v": 1,
                            "error": exc.code,
                            "fetch_failed": True,
                            "url_variant": variant,
                        },
                        exc=exc,
                        elapsed_ms=elapsed_ms,
                        probe=probe,
                    )
                    if fresh_this_run < fresh_budget:
                        fresh_this_run += 1
                        logger.warning(
                            "publish_pipeline intent %s: Meta could not fetch the frame"
                            " (code %s/%s, trace %s, %d ms; the probe saw %s) — a fresh"
                            " url at once (%d of %d this round)",
                            ctx.intent_id,
                            exc.code,
                            exc.subcode,
                            exc.detail.get("fbtrace_id"),
                            elapsed_ms,
                            probe,
                            fresh_this_run,
                            fresh_budget,
                        )
                        async with _leased_tx(uow, ctx.job) as session:
                            await provider_ops.resolve_permit(
                                session,
                                op_id=permit["id"],
                                outcome="failed",
                                response_ref=record,
                            )
                            await session.execute(
                                text(
                                    "UPDATE post_intents SET last_error = CAST(:e AS jsonb)"
                                    " WHERE id = :intent"
                                ),
                                {
                                    "e": json.dumps(_error_of(exc)),
                                    "intent": ctx.intent_id,
                                },
                            )
                            await _bump(session, ctx, fetch_refusals=refusals)
                        ctx.ops[-1]["state"] = "failed"
                        continue
                    waits = ctx.count("fetch_waits") + 1
                    logger.warning(
                        "publish_pipeline intent %s: Meta could not fetch the frame"
                        " (code %s/%s, trace %s, %d ms) — the round is spent; wait %d",
                        ctx.intent_id,
                        exc.code,
                        exc.subcode,
                        exc.detail.get("fbtrace_id"),
                        elapsed_ms,
                        waits,
                    )
                    return await _retry_or_poison(
                        uow,
                        ctx,
                        FETCH_RETRY_SECONDS,
                        now_fn,
                        resolve_op_id=permit["id"],
                        resolve_response=record,
                        error=_error_of(exc),
                        wait=_Wait(
                            kind="fetch",
                            attempt=waits,
                            spent=waits > len(FETCH_RETRY_SECONDS),
                            counters={
                                "fetch_refusals": refusals,
                                "fetch_waits": min(waits, len(FETCH_RETRY_SECONDS)),
                            },
                            restore_attempt=True,
                        ),
                        spec_drift=_about_the_file(exc),
                    )
                return await _fail_terminal(
                    uow,
                    ctx,
                    op_id=permit["id"],
                    exc=exc,
                    transit=transit,
                    now_fn=now_fn,
                    record=_permit_record(
                        {"url_variant": variant},
                        exc=exc,
                        elapsed_ms=ms_since(started),
                        probe=probe,
                    ),
                )
            except MetaError as exc:
                logger.warning(
                    "publish_pipeline intent %s: %s code=%s — %s",
                    ctx.intent_id,
                    type(exc).__name__,
                    exc.code,
                    "handing to a human" if _dead_credential(exc) else "retrying",
                )
                return await _retry_or_poison(
                    uow,
                    ctx,
                    backoff_seconds,
                    now_fn,
                    resolve_op_id=permit["id"],
                    resolve_response=_permit_record(
                        {"v": 1, "error": exc.code, "url_variant": variant},
                        exc=exc,
                        elapsed_ms=ms_since(started),
                        probe=probe,
                    ),
                    error=_error_of(exc),
                    poison_now=_dead_credential(exc),
                    spec_drift=_about_the_file(exc),
                )
            except MetaLostResponse:
                # Lost response on a RECOVERABLE effect: resolve it
                # the way a crash-resume would — failed/lost_response — and
                # retry on the ladder. Never intent-level ambiguity for a
                # container. (Anything untyped propagates: a crash must look
                # like a crash.)
                return await _retry_or_poison(
                    uow,
                    ctx,
                    backoff_seconds,
                    now_fn,
                    resolve_op_id=permit["id"],
                    resolve_response=_permit_record(
                        {"v": 1, "error": "lost_response", "url_variant": variant},
                        elapsed_ms=ms_since(started),
                        probe=probe,
                    ),
                    error=_review_error(
                        "MetaLostResponse",
                        "the container create's answer was lost",
                        "answer_lost",
                        tries=int(ctx.job["attempts"]),
                    ),
                )
            elapsed_ms = ms_since(started)
            async with _leased_tx(uow, ctx.job) as session:
                await provider_ops.resolve_permit(
                    session,
                    op_id=permit["id"],
                    outcome="succeeded",
                    response_ref=_permit_record(
                        {"v": 1, "container_id": container_id, "url_variant": variant},
                        elapsed_ms=elapsed_ms,
                        probe=probe,
                    ),
                )
                advanced = (
                    await session.execute(
                        text(
                            "UPDATE post_intents SET ig_container_id = :cid,"
                            " owner_publication = CAST(:pin AS jsonb),"
                            " publish_step = 'container_created'"
                            " WHERE id = :intent AND state = 'publishing' RETURNING id"
                        ),
                        {
                            "cid": container_id,
                            "intent": ctx.intent_id,
                            "pin": ctx.checkpoint("container", container_id),
                        },
                    )
                ).fetchone()
            if advanced is None:
                raise ValueError(f"intent {ctx.intent_id} left 'publishing' mid-ladder")
            ctx.ops[-1]["state"] = "succeeded"
            ctx.intent["ig_container_id"] = container_id
            step = "container_created"
            break

    if step == "container_created":
        stop = await _route_readiness(
            uow, ctx, meta, sleep, backoff_seconds, now_fn, transit=transit
        )
        if stop is not None:
            return stop
        async with _leased_tx(uow, ctx.job) as session:
            ready = (
                await session.execute(
                    text(
                        "UPDATE post_intents SET publish_step = 'container_ready'"
                        " WHERE id = :intent AND state = 'publishing' RETURNING id"
                    ),
                    {"intent": ctx.intent_id},
                )
            ).fetchone()
        if ready is None:
            raise ValueError(f"intent {ctx.intent_id} left 'publishing' mid-ladder")
        step = "container_ready"

    if step == "publish_called":
        # Resume behind a RESOLVED publish permit (an unresolved one parked
        # above). `failed` = a definitive non-effect (error 9 / retryable):
        # re-arm through the readiness check so a dead container is caught
        # before a fresh permit. `succeeded` here is unreachable — the same
        # transaction that records success advances the step.
        # `ambiguous` = an unclear answer, which the same check settles before
        # anything is sent again.
        latest = ctx.latest("publish")
        if latest is not None and latest["state"] == "succeeded":
            raise ValueError(
                f"intent {ctx.intent_id}: publish permit succeeded but step "
                "is still publish_called — the terminal tx writes both"
            )
        if ctx.publication is not None:
            if latest is None:
                raise owner_publication.PublicationChanged
            owner_publication.verify_checkpoints(ctx.publication, ctx.intent)
        stop = await _route_readiness(
            uow, ctx, meta, sleep, backoff_seconds, now_fn, transit=transit
        )
        if stop is not None:
            return stop
        # Instagram has now answered the previous call. Never issue a fresh
        # permit from that answer alone.
        if ctx.publication is not None:
            await _reviewed_media(uow, ctx, media_fetch)
        step = "container_ready"

    if step == "container_ready":
        generation = ctx.next_generation("publish")
        permit = await _permit(engine, ctx, op_kind="publish", generation=generation)
        try:
            media_id = await meta.publish(
                ctx.intent["provider_account_ref"],
                ctx.intent["ig_container_id"],
                workspace_id=ctx.workspace_id,
            )
        except MetaCapDeferral as exc:
            # Error 9: a cap, not a fault. Definitive non-effect →
            # resolve failed; defer to the next slot; the debit stands.
            slot, run_at = _next_slot(ctx, now_fn, backoff_seconds)
            async with _leased_tx(uow, ctx.job) as session:
                await provider_ops.resolve_permit(
                    session,
                    op_id=permit["id"],
                    outcome="failed",
                    response_ref={
                        "v": 1,
                        "error": exc.code,
                        "reason": "meta_publish_cap",
                    },
                )
                await reschedule_job(
                    session,
                    ctx.job["id"],
                    ctx.job["lease_token"],
                    run_at=run_at,
                    restore_attempt=True,
                )
                # A wait of hours leaves the slot (a story never waits
                # inside it); the container is kept. Said on the card when the
                # wait is a slot, not the one-minute fallback.
                await _step_back(session, ctx)
                await _audit_deferral(
                    session,
                    ctx,
                    reason="error_9",
                    next_run_at=run_at,
                    state="approved",
                )
                if slot is not None:
                    await _say_waiting(session, ctx, next_run_at=slot)
            return DEFERRED_META_CAP
        except MetaTerminalError as exc:
            return await _fail_terminal(
                uow, ctx, op_id=permit["id"], exc=exc, transit=transit
            )
        except MetaError as exc:
            unclear = ctx.count("unclear")
            # After an unclear call "cannot find the container" is unclear too:
            # the container may be gone because that call posted the story.
            if not says_no(exc) or (unclear and exc.code == CONTAINER_GONE_CODE):
                logger.warning(
                    "publish_pipeline intent %s: Meta's answer to the publish call"
                    " does not say whether the story was posted (code %s/%s, trace %s)",
                    ctx.intent_id,
                    exc.code,
                    exc.subcode,
                    exc.detail.get("fbtrace_id"),
                )
                return await _retry_or_poison(
                    uow,
                    ctx,
                    backoff_seconds,
                    now_fn,
                    resolve_op_id=permit["id"],
                    resolve_outcome="ambiguous",
                    resolve_response=_permit_record(
                        {"v": 1, "error": exc.code}, exc=exc
                    ),
                    error=_error_of(exc),
                    wait=_Wait(kind="unclear", counters={"unclear": unclear + 1}),
                )
            if exc.code == CONTAINER_GONE_CODE:
                gone = ctx.count("container_gone") + 1
                logger.warning(
                    "publish_pipeline intent %s: Meta cannot find the container it"
                    " reported ready (code %s/%s, trace %s) — recreating it, wait %d",
                    ctx.intent_id,
                    exc.code,
                    exc.subcode,
                    exc.detail.get("fbtrace_id"),
                    gone,
                )
                return await _retry_or_poison(
                    uow,
                    ctx,
                    CONTAINER_GONE_RETRY_SECONDS,
                    now_fn,
                    resolve_op_id=permit["id"],
                    resolve_response=_permit_record(
                        {"v": 1, "error": exc.code, "container_gone": True}, exc=exc
                    ),
                    error=_error_of(exc),
                    step_back_to="transit_uploaded",
                    wait=_Wait(
                        kind="container",
                        attempt=gone,
                        spent=gone > len(CONTAINER_GONE_RETRY_SECONDS),
                        counters={
                            "container_gone": min(
                                gone, len(CONTAINER_GONE_RETRY_SECONDS)
                            )
                        },
                        restore_attempt=True,
                    ),
                )
            logger.warning(
                "publish_pipeline intent %s: %s code=%s — %s",
                ctx.intent_id,
                type(exc).__name__,
                exc.code,
                "handing to a human" if _dead_credential(exc) else "retrying",
            )
            return await _retry_or_poison(
                uow,
                ctx,
                backoff_seconds,
                now_fn,
                resolve_op_id=permit["id"],
                resolve_response=_permit_record({"v": 1, "error": exc.code}, exc=exc),
                error=_error_of(exc),
                poison_now=_dead_credential(exc),
                spec_drift=_about_the_file(exc),
            )
        except MetaLostResponse:
            # Lost response on the IRREVERSIBLE effect. The call may have
            # landed; nobody knows. Park with zero retries; the reconciler
            # owns it from here. (Anything untyped propagates — the resume
            # protocol reaches this same park from the unresolved permit.)
            return await _park(uow, ctx, permit["id"])
        return await _confirm(
            uow,
            ctx,
            permit=permit,
            media_id=media_id,
            transit=transit,
            now_fn=now_fn,
        )

    if step == "effect_confirmed":
        raise ValueError(
            f"intent {ctx.intent_id}: step effect_confirmed with state "
            "publishing — the terminal tx writes both together"
        )
    raise ValueError(f"intent {ctx.intent_id}: unknown publish_step {step!r}")


def _dead_credential(exc: BaseException) -> bool:
    """A missing or dead Instagram token: no retry mints one, so the ladder
    is skipped and the intent goes to a human with the reason on it."""
    return isinstance(exc, MetaRetryableError) and exc.code == OAUTH_ERROR_CODE


def _permit_record(
    base: dict,
    *,
    exc: Optional[BaseException] = None,
    elapsed_ms: Optional[int] = None,
    probe: Optional[dict] = None,
) -> dict:
    """The container permit's `response_ref`: the outcome, how
    long Meta took to answer, what the worker's own probe had just seen of
    the frame and, on a refusal, Meta's whole answer — so the next refused
    fetch is a ledger query, not a day's forensics over a removed deploy's
    logs."""
    record = dict(base)
    if elapsed_ms is not None:
        record["elapsed_ms"] = elapsed_ms
    if probe is not None:
        record["probe"] = probe
    if exc is not None:
        detail = getattr(exc, "detail", None) or {}
        record["meta"] = {
            "subcode": getattr(exc, "subcode", None),
            "user_title": detail.get("error_user_title"),
            "user_msg": detail.get("error_user_msg"),
            "fbtrace_id": detail.get("fbtrace_id"),
            "http_status": detail.get("http_status"),
        }
    return record


def _review_error(error_type: str, message: str, kind: str, **facts) -> dict:
    """What `post_intents.last_error` records for a route into review that no
    provider error explains: its own reason and what the route counted
    (`refusal_evidence.review_error`), replacing an earlier attempt's, so the
    card of a story it parks says why it is in review."""
    return {
        "v": 1,
        "error": refusal_evidence.review_error(error_type, message, kind, **facts),
    }


def _error_of(exc: BaseException) -> dict:
    """What `post_intents.last_error` records for a retry or a poison: the
    type, the provider code (and subcode and trace id when Meta gave them),
    and the (already redacted) message — so the operator surface can say
    WHY, not just that."""
    if isinstance(
        exc, (MediaError, MediaLostResponse, MediaCredentialDead, MediaSourceGone)
    ):
        # Provider exception text and metadata may contain tokens or signed
        # URLs. A media failure records only its routing class.
        return {"v": 1, "error": {"type": type(exc).__name__}}
    error: dict = {
        "type": type(exc).__name__,
        "code": getattr(exc, "code", None),
        # NUL would make PostgreSQL refuse the jsonb inside the retry's own
        # transaction — a crash where a retry was meant.
        "message": str(exc).replace("\x00", "")[:500],
    }
    subcode = getattr(exc, "subcode", None)
    if subcode is not None:
        error["subcode"] = subcode
    trace = (getattr(exc, "detail", None) or {}).get("fbtrace_id")
    if trace:
        error["fbtrace_id"] = trace
    return {"v": 1, "error": error}


#: Meta's error codes that say nothing about the file: the account's own
#: (`given_up.THE_ACCOUNTS_OWN`: a dead or missing token, a session or
#: permission answer, the posting cap), the adapter's own 0 (no call was made:
#: the egress floor refused it, or the key ring would not load;
#: `instagram_graph`), a capability answer (3), a limit (341, 368) and
#: throttling (Graph's 4, 17, 32 and 613, and Instagram's 80002). Any other
#: refusal that ends a story whose frame passed our checks is a drift
#: (`_about_the_file`).
NOT_ABOUT_THE_FILE = given_up.THE_ACCOUNTS_OWN | {0, 3, 4, 17, 32, 341, 368, 613, 80002}


def _about_the_file(exc: BaseException) -> bool:
    """Whether a refusal of Meta's may be about the file: any but those that
    say nothing about it (`NOT_ABOUT_THE_FILE`)."""
    return isinstance(exc, MetaError) and exc.code not in NOT_ABOUT_THE_FILE


def _note_drift(ctx: _Ctx, answer: dict) -> dict:
    """This run's `spec_drift`: what our checks read of the story's frame and
    the limits they held it to, beside Meta's *answer* (the reason as
    `last_error` records it) — the sign that Meta's spec moved under a number
    of ours, logged here and recorded by the caller. The frame is this run's
    probe, else the one the story's container permit recorded."""
    probe = ctx.probe
    if probe is None:
        probe = _response(ctx.latest("container_create")).get("probe") or {}
    drift = {
        "ours": {
            "length": probe.get("length"),
            "container": probe.get("container"),
            "derivation": probe.get("derivation"),
            "limits": media_validation.derivation_limits(ctx.intent["media_kind"]),
        },
        "meta": answer,
    }
    logger.warning(
        "publish_pipeline intent %s: Meta refused a file our checks passed; they"
        " read %s",
        ctx.intent_id,
        drift["ours"],
    )
    return drift


async def _tell_ops(ctx: _Ctx, ops_notice) -> None:
    """After the run, what it gave up, for the operators
    (`WorkerDeps.ops_notice`). Never raises: the job is already finalized."""
    if ctx.gave_up_on is not None:
        await given_up.tell(
            ops_notice,
            f"publish_pipeline intent {ctx.intent_id}",
            given_up.of_story,
            ctx.gave_up_on,
        )


async def _await_ready(ctx: _Ctx, meta, sleep) -> str:
    """One bounded readiness segment: 'ready' | 'dead' | 'unauthorized' |
    'pending' | 'published'.

    'unauthorized' is the fourth and it is not a variant of 'pending': a dead
    credential is what no rung of the ladder can mend, so it leaves at once
    for the human instead of spending the poll budget (see below).

    'published' is only said on the `publish_called` rung, where this very
    container has had its publish call.
    """
    for attempt in range(POLL_BUDGET):
        try:
            status = await meta.container_status(
                ctx.intent["ig_container_id"],
                provider_account_ref=ctx.intent["provider_account_ref"],
                workspace_id=ctx.workspace_id,
            )
        except (MetaError, MetaLostResponse) as exc:
            # A poll has no effect to lose: a typed failure here is one more
            # "not ready yet" rung on the attempts ladder, bounded at a human —
            # except a dead credential, which no rung can mend: it goes to the
            # human at once, as it does at the effects.
            if _dead_credential(exc):
                ctx.poll_error = exc
                return "unauthorized"
            logger.warning(
                "publish_pipeline intent %s: readiness poll failed (%s) — pending",
                ctx.intent_id,
                type(exc).__name__,
            )
            return "pending"
        if status == "PUBLISHED" and ctx.intent["publish_step"] == "publish_called":
            return "published"
        if status in _READY_STATUSES:
            return "ready"
        if status in _DEAD_STATUSES:
            ctx.dead_status = status
            return "dead"
        if attempt + 1 < POLL_BUDGET:
            await sleep(POLL_INTERVAL_S)
    return "pending"


async def _defer_paused(uow, ctx: _Ctx, now_fn) -> str:
    """The workspace is paused: reschedule without spending an attempt. A
    fresh `approved` row carries nothing; a stepped-back one (the float)
    carries its progress and its debit and waits with them; from the
    post-flip hold (step `none`, no permits) the row is `publishing` with its
    debit — it steps back and waits with it, so no wait holds the slot;
    the re-entrant flip takes it in again. Resume is a fresh run."""
    async with _leased_tx(uow, ctx.job) as session:
        if ctx.intent["state"] == "publishing":
            await _step_back(session, ctx)
        await reschedule_job(
            session,
            ctx.job["id"],
            ctx.job["lease_token"],
            run_at=now_fn() + timedelta(seconds=PAUSE_RECHECK_SECONDS),
            restore_attempt=True,
        )
    logger.info(
        "publish_pipeline intent %s: workspace paused — held %ss",
        ctx.intent_id,
        PAUSE_RECHECK_SECONDS,
    )
    return DEFERRED_PAUSED


async def _confirm_dry_run(uow, ctx: _Ctx, *, now_fn) -> str:
    """The dry-run terminal transaction: the `posted` row with
    `published_via = 'dry_run'` (no container, no media id from Meta), the
    same rotation effects a real post has (`times_posted`, the recent lock,
    `last_posted_at`), the card restated with the dry-run line, the job
    finalized — one transaction, nothing spoken to any provider."""
    transaction = (
        _leased_tx(uow, ctx.job) if ctx.publication is not None else uow.begin()
    )
    async with transaction as session:
        await ctx.verify_publication(session)
        moved = (
            await session.execute(
                text(
                    "UPDATE post_intents SET state = 'posted', last_error = NULL,"
                    " publish_step = 'effect_confirmed',"
                    " published_via = 'dry_run', ig_media_id = 'dry-run'"
                    " WHERE id = :intent AND state = 'publishing' RETURNING id"
                ),
                {"intent": ctx.intent_id},
            )
        ).fetchone()
        if moved is None:
            raise ValueError(f"intent {ctx.intent_id} left 'publishing' during dry run")
        # The effect list, in the ledger's one spelling (shared with the
        # manual path and the review card's "it posted").
        await intent_ledger.posted_effects(
            session,
            workspace_id=ctx.workspace_id,
            media_item_id=str(ctx.intent["media_item_id"]),
            ig_account_id=str(ctx.intent["ig_account_id"]),
            intent_id=ctx.intent_id,
            # The raw column, as `command_executors._posted_effects` passes it:
            # NULL means "no workspace value", and `posted_effects` owns the
            # fallback (`DEFAULT_REPOST_TTL_DAYS`) for all three of its writers.
            # Resolving it here with a default of this function's own would
            # make a worker publish lock for 7 days and a human's "mark as
            # posted" for 30, for the same `kind`.
            ttl_days=ctx.intent["repost_ttl_days"],
        )
        line = prompts.outcome_line(
            "dry_run",
            by=None,
            at=now_fn(),
            tz=ctx.tz,
            rule=ctx.intent.get("approval_rule"),
        )
        await outbox.restate_everywhere(
            session,
            workspace_id=ctx.workspace_id,
            intent_id=ctx.intent_id,
            outcome_text=line,
        )
        await finalize_job(session, ctx.job["id"], ctx.job["lease_token"], "succeeded")
    return POSTED_DRY_RUN


async def _fail_terminal(
    uow,
    ctx: _Ctx,
    *,
    op_id: Optional[str],
    exc: BaseException,
    transit,
    now_fn=None,
    record: Optional[dict] = None,
) -> str:
    """`publishing → failed` on a definitive permanent failure: permit failed
    (when a permit exists — the fetch rung has none) + state flip with the
    reason + cap refund + job failed, ONE transaction (the refund
    rides the terminal flip's transaction). The card is restated and the
    workspace told in the same transaction. Nothing here locks the file: no
    answer Meta gives about a fetch is the file's own, and a file that is
    gone or too large is Drive's.

    After the commit the story's transit copy is destroyed best-effort, as a
    posted one's is: a failed story is not retried from its asset, and the
    sweep would otherwise hold it for up to two days."""
    at = now_fn() if now_fn is not None else datetime.now(timezone.utc)
    if _about_the_file(exc):
        # Meta refused it for good: recorded with our facts on the permit.
        drift = _note_drift(ctx, _error_of(exc)["error"])
        record = {**(record or {}), "spec_drift": drift}
    async with _leased_tx(uow, ctx.job) as session:
        if op_id is not None:
            await provider_ops.resolve_permit(
                session,
                op_id=op_id,
                outcome="failed",
                response_ref={
                    # The container rung passes Meta's answer, the call's
                    # duration and the probe's observation; the
                    # fixed keys come last so the record can never rename
                    # the outcome.
                    **(record or {}),
                    "v": 1,
                    "error": getattr(exc, "code", type(exc).__name__),
                    "terminal": True,
                },
            )
        # Refund BEFORE the flip: the terminal-freeze trigger makes the row
        # immutable the moment state='failed' lands in this transaction, so a
        # refund stamped after it is refused. Same-tx; the ORDER
        # inside the tx is the trigger's to dictate.
        await publish_cap.refund_cap(
            session,
            intent_id=ctx.intent_id,
            workspace_id=ctx.workspace_id,
            ig_account_id=str(ctx.intent["ig_account_id"]),
        )
        moved = (
            await session.execute(
                text(
                    # The reason rides the flip's own statement: the terminal
                    # freeze makes the row immutable once `failed` lands.
                    "UPDATE post_intents SET state = 'failed',"
                    " last_error = CAST(:e AS jsonb)"
                    " WHERE id = :intent AND state = 'publishing' RETURNING id"
                ),
                {"intent": ctx.intent_id, "e": json.dumps(_error_of(exc))},
            )
        ).fetchone()
        if moved is None:
            raise ValueError(f"intent {ctx.intent_id} left 'publishing' during fail")
        await _restate_and_notify(
            session,
            workspace_id=ctx.workspace_id,
            intent_id=ctx.intent_id,
            state="failed",
            at=at,
            tz=ctx.tz,
            notice=_failure_notice(exc),
        )
        await finalize_job(session, ctx.job["id"], ctx.job["lease_token"], "failed")
    await _destroy_transit_best_effort(ctx, transit)
    ctx.gave_up_on = _error_of(exc)["error"]
    return FAILED


def _failure_notice(exc: BaseException) -> str:
    """The workspace's sentence for a terminal publish failure — the thing
    that failed and what to do, never the machine detail."""
    if isinstance(exc, MediaTerminalError):
        return (
            "A story didn't post: its media is unavailable or too large"
            " for Instagram. Open the Queue on the web to see which."
        )
    return "A story didn't post. Open the Queue on the web to see which."


async def _restate_and_notify(
    session,
    *,
    workspace_id: str,
    intent_id: str,
    state: str,
    at,
    tz: str,
    notice: str,
) -> int:
    """Restate every card of the intent with the outcome line (the tap
    already superseded the card, so only a restate by ref can reach it) and
    write ONE notification per push binding, in the caller's transaction.
    Returns how many bindings could hear it — zero means nobody was told,
    and the caller must not pretend otherwise (`tell_review`'s latch).

    The card's keyboard is the sender's to render, from the story as it is
    when the edit goes: a parked story's card keeps its review
    buttons because it is `review_required`. Its line says why, as the card
    rendered again does (`prompts.settled_line`)."""
    bindings = await prompts.push_bindings(session, workspace_id)
    why = {}
    if bindings and state == "review_required":
        settled = await intent_ledger.settlement(
            session, workspace_id=workspace_id, intent_id=intent_id
        )
        why = {k: settled.get(k) for k in ("refusal", "not_posted_line")}
    line = prompts.outcome_line(state, by=None, at=at, tz=tz, **why)
    for binding_id in bindings:
        await outbox.restate_cards(
            session,
            workspace_id=workspace_id,
            binding_id=binding_id,
            intent_id=intent_id,
            outcome_text=line,
        )
    await outbox.fanout_notification(
        session,
        workspace_id=workspace_id,
        bindings=bindings,
        text=notice,
        intent_id=intent_id,
    )
    return len(bindings)


# -- the float's safety nets ------------------------------------------------
# An approval is never silently undone: the only exits from Approved are
# Posted and Needs review. A dead job and the reaper's safety net end on the
# review card with its buttons and one honest line.

_INTENT_FOR_PARK = (
    "SELECT i.state, i.workspace_id, COALESCE(a.tz, w.tz) AS tz"
    "  FROM post_intents i"
    "  JOIN ig_accounts a ON a.id = i.ig_account_id"
    "  JOIN workspaces w ON w.id = i.workspace_id"
    " WHERE i.id = :intent"
)

#: An approval older than :ttl seconds: not carried out, but asked about again.
_PAST_TTL_SQL = "i.entered_state_at < clock_timestamp() - make_interval(secs => :ttl)"


async def flip_to_review(
    session, *, intent_id: str, from_state: str, error: Optional[dict] = None
) -> bool:
    """`from_state → review_required` (edges `intent_ledger.py` and `post_intent_transitions`), in the caller's
    transaction. *error*, when given, becomes the story's `last_error` in the
    same statement: why it went into review, which its card says
    (`intent_ledger.settlement`), in place of an earlier attempt's. False when
    the row had already moved on."""
    sets, params = (
        "state = 'review_required'",
        {"intent": intent_id, "from_state": from_state},
    )
    if error is not None:
        sets, params["e"] = sets + ", last_error = CAST(:e AS jsonb)", json.dumps(error)
    moved = (
        await session.execute(
            text(
                f"UPDATE post_intents SET {sets}"
                " WHERE id = :intent AND state = :from_state RETURNING id"
            ),
            params,
        )
    ).fetchone()
    return moved is not None


async def tell_review(
    session,
    *,
    workspace_id: str,
    intent_id: str,
    tz: str,
    notice: str,
    at: Optional[datetime] = None,
) -> None:
    """The courtesy a story parked for review is owed: its card restated with
    the review keyboard, its review card in every chat that holds no card of
    it (`prompts.prompt_review`; a story parked before it was served has none
    anywhere), one notice per push binding, and the `customer_notified` latch
    when anyone heard — in the caller's transaction. *at* is when it was
    parked, for its card's line: now, when not given."""
    told = await _restate_and_notify(
        session,
        workspace_id=workspace_id,
        intent_id=intent_id,
        state="review_required",
        at=at or utcnow(),
        tz=tz,
        notice=notice,
    )
    await prompts.prompt_review(session, workspace_id=workspace_id, intent_id=intent_id)
    if told:
        await session.execute(
            text(
                "UPDATE post_intents SET "
                + intent_ledger.EVIDENCE_MERGE.format(
                    seed="{}", key="customer_notified", value="true"
                )
                + " WHERE id = :intent"
            ),
            {"intent": intent_id},
        )


async def park_for_review(
    session,
    *,
    workspace_id: str,
    intent_id: str,
    from_state: str,
    tz: str,
    notice: str,
    error: Optional[dict] = None,
) -> bool:
    """`from_state → review_required` with *error* as its reason
    (`flip_to_review`), and the courtesy it is owed (`tell_review`), together
    in the caller's transaction. False when the row had already moved on."""
    if not await flip_to_review(
        session, intent_id=intent_id, from_state=from_state, error=error
    ):
        return False
    await tell_review(
        session,
        workspace_id=workspace_id,
        intent_id=intent_id,
        tz=tz,
        notice=notice,
    )
    return True


async def flip_exhausted(
    session,
    job: dict,
    *,
    from_states=("publishing", "approved"),
    trying_to: str = refusal_evidence.PUBLISH_TRYING_TO,
) -> Optional[dict]:
    """A job whose budget is spent on untyped crashes: the story it carried is
    flipped to review from wherever it stood among *from_states* — for a
    `publish_pipeline` job, `publishing` mid-ladder or `approved` between
    attempts; for a past-posts story's prepare job, any state it waits in.
    Its notice and its card's reason say what the job was *trying_to* do.
    Returns the `tell_review` arguments for its courtesy, or None when
    nothing was parked: no story, a story already settled, or an `intent_id`
    that is not a uuid (logged)."""
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    intent_id = payload.get("intent_id")
    if not intent_id:
        return None
    try:
        uuid.UUID(str(intent_id))
    except ValueError:
        logger.warning(
            "job %s: payload intent_id %r is not a uuid; no story parked",
            job.get("id"),
            intent_id,
        )
        return None
    row = (
        (await session.execute(text(_INTENT_FOR_PARK), {"intent": str(intent_id)}))
        .mappings()
        .first()
    )
    if row is None or row["state"] not in from_states:
        return None
    tries = (
        int(job.get("attempts") or job.get("max_attempts") or 0)
        or jobs.LANE_BUDGETS["bulk"][0]
    )
    if not await flip_to_review(
        session,
        intent_id=str(intent_id),
        from_state=row["state"],
        error=_review_error(
            "JobBudgetSpent",
            "the job's budget is spent",
            "budget_spent",
            tries=tries,
            trying_to=trying_to,
        ),
    ):
        return None
    return {
        "workspace_id": str(row["workspace_id"]),
        "intent_id": str(intent_id),
        "tz": str(row["tz"] or "UTC"),
        "notice": (
            f"We hit a fault on our side {tries} times trying to {trying_to}:"
            " choose on its card, or open the Queue on the web."
        ),
    }


async def park_stale_approved(session, *, older_than_seconds: int, limit: int) -> int:
    """The reaper's safety net: an `approved` story the pipeline
    has not finished within the TTL is parked for review — never expired,
    which would undo a decision the workspace made without a word. A
    floating story re-enters `approved` at every hop, so its clock restarts
    and it never reaches the TTL; a paused workspace's stories wait on
    purpose and are not listed until it resumes. Returns how many rows were
    moved.

    The reap job is a system singleton (`app.tenant_id = ''`), under which a
    plain SELECT here matches nothing on the deployed `svc_worker` connection
    (`p_tenant`). So the stale rows are listed through
    `fn_reaper_stale_approved` (`post_intent_transitions`, SECURITY DEFINER) and each row's tenant
    is asserted before it is touched, under a savepoint per row (one story's
    fault must not roll back the door's sweep), and the session's own scope
    is restored after — the settled-cards sweep reads across tenants in this
    same transaction next. A story flagged `cancel_requested` has no job
    left to honour the flag: the reaper does — the refund it carries first,
    then `cancelled` — rather than park a story the workspace gave up on."""
    rows = (
        await session.execute(
            text(
                "SELECT o_intent_id, o_workspace_id"
                "  FROM fn_reaper_stale_approved(make_interval(secs => :ttl), :lim)"
            ),
            {"ttl": int(older_than_seconds), "lim": int(limit)},
        )
    ).all()
    if not rows:
        return 0
    before = (
        await session.execute(
            text(
                "SELECT current_setting('app.tenant_id', true),"
                " current_setting('app.actor_kind', true)"
            )
        )
    ).one()
    before_tenant, before_actor = before[0] or "", before[1] or None
    moved = 0
    for intent_id, workspace_id in rows:
        try:
            async with session.begin_nested():
                moved += await _park_or_cancel_stale(
                    session,
                    intent_id=str(intent_id),
                    workspace_id=str(workspace_id),
                    older_than_seconds=older_than_seconds,
                )
        except Exception:  # noqa: BLE001 — isolated, logged, the sweep goes on
            logger.exception(
                "reaper: stale approved story %s skipped this tick", intent_id
            )
            continue
    await apply_gucs(session, tenant_id=before_tenant, actor_kind=before_actor)
    return moved


async def park_stale_approved_subject(
    session, *, workspace_id: str, intent_id: str, older_than_seconds: int
) -> int:
    """One cleanup subject under the canonical prefix, with a fresh TTL check.

    The outer reaper closes discovery before opening this tenant transaction.
    Cleanup requires no source authorization and therefore works while Off.
    """
    from src.services.target.instagram_publish import lock_pipeline

    await lock_pipeline(
        session, workspace_id=workspace_id, intent_id=intent_id, effects=False
    )
    eligible = await session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM post_intents i JOIN workspaces w ON w.id=i.workspace_id "
            "WHERE i.workspace_id=:ws AND i.id=:id AND i.state='approved' AND NOT w.is_paused "
            f"AND {_PAST_TTL_SQL})"
        ),
        dict(ws=workspace_id, id=intent_id, ttl=int(older_than_seconds)),
    )
    if not eligible:
        return 0
    return await _park_or_cancel_stale(
        session,
        workspace_id=workspace_id,
        intent_id=intent_id,
        older_than_seconds=older_than_seconds,
    )


async def _park_or_cancel_stale(
    session, *, intent_id: str, workspace_id: str, older_than_seconds: int
) -> int:
    """One stale approved story, under its own tenant: cancelled with its
    refund when the workspace had asked for that, parked for review
    otherwise. Returns 1 when the row moved."""
    await apply_gucs(session, tenant_id=workspace_id, actor_kind="reaper")
    row = (
        (
            await session.execute(
                text(
                    "SELECT i.cancel_requested, i.cap_consumed_on, i.ig_account_id,"
                    "       COALESCE(a.tz, w.tz) AS tz,"
                    "       (SELECT o.state FROM provider_operations o"
                    "         WHERE o.workspace_id = i.workspace_id"
                    "           AND o.intent_id = i.id AND o.op_kind = 'publish'"
                    "         ORDER BY o.generation DESC LIMIT 1) AS publish_call"
                    "  FROM post_intents i"
                    "  JOIN ig_accounts a ON a.id = i.ig_account_id"
                    "  JOIN workspaces w ON w.id = i.workspace_id"
                    " WHERE i.id = :intent AND i.state = 'approved'"
                ),
                {"intent": intent_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return 0
    if row["cancel_requested"]:
        if row["cap_consumed_on"] is not None:
            await publish_cap.refund_cap(
                session,
                intent_id=intent_id,
                workspace_id=workspace_id,
                ig_account_id=str(row["ig_account_id"]),
            )
        cancelled = (
            await session.execute(
                text(
                    "UPDATE post_intents SET state = 'cancelled'"
                    " WHERE id = :intent AND state = 'approved' RETURNING id"
                ),
                {"intent": intent_id},
            )
        ).fetchone()
        return 1 if cancelled else 0
    parked = await _park_stale(
        session,
        workspace_id=workspace_id,
        intent_id=intent_id,
        tz=str(row["tz"] or "UTC"),
        older_than_seconds=older_than_seconds,
        unclear=row["publish_call"] == "ambiguous",
    )
    return 1 if parked else 0


async def _park_stale(
    session,
    *,
    workspace_id: str,
    intent_id: str,
    tz: str,
    older_than_seconds: int,
    unclear: bool,
) -> bool:
    """An approval that was not carried out within the TTL, back with its
    workspace. One whose latest publish call is *unclear* (`_Ctx.unclear`) may
    be out, so it parks with that question. False when the row had already
    moved on."""
    if unclear:
        notice, kind, facts = UNCLEAR_NOTICE, "publish_unclear", {}
    else:
        days = max(1, round(int(older_than_seconds) / SECONDS_PER_DAY))
        notice = (
            f"This story was approved more than {days} days ago and hasn't gone out"
            " yet: choose on its card, or open the Queue on the web."
        )
        kind, facts = "approved_stale", {"days": days}
    return await park_for_review(
        session,
        workspace_id=workspace_id,
        intent_id=intent_id,
        from_state="approved",
        tz=tz,
        notice=notice,
        error=_review_error(
            "ApprovedStale", "the story stayed approved past the TTL", kind, **facts
        ),
    )


async def _confirm(
    uow,
    ctx: _Ctx,
    *,
    permit: Optional[dict] = None,
    media_id: Optional[str] = None,
    transit,
    now_fn=None,
) -> str:
    """The terminal domain transaction (the publishing→posted row):
    permit outcome + posted flip (one statement, so `ck_posted_complete`
    holds at the row) + times_posted/recent-lock/last_posted_at + job
    finalization. After commit: best-effort inline transit destroy —
    no job; the sweep is the guarantee.

    Without a *permit* it is the container that said PUBLISHED, on a run after
    the call. An unclear call ends `succeeded` on that word, and the story has
    no media id, as when the reconciler confirms one."""
    async with uow.begin() as session:
        if permit is None:
            await _settle_unclear(
                session, ctx, outcome="succeeded", status_code="PUBLISHED"
            )
        else:
            await provider_ops.resolve_permit(
                session,
                op_id=permit["id"],
                outcome="succeeded",
                response_ref={"v": 1, "media_id": media_id},
            )
        moved = (
            await session.execute(
                text(
                    "UPDATE post_intents SET state = 'posted', last_error = NULL,"
                    " publish_step = 'effect_confirmed', ig_media_id = :mid"
                    " WHERE id = :intent AND state = 'publishing' RETURNING id"
                ),
                {"mid": media_id, "intent": ctx.intent_id},
            )
        ).fetchone()
        if moved is None:
            raise ValueError(f"intent {ctx.intent_id} left 'publishing' during confirm")
        # The effect list, in the ledger's one spelling (shared with the
        # manual path and the review card's "it posted").
        await intent_ledger.posted_effects(
            session,
            workspace_id=ctx.workspace_id,
            media_item_id=str(ctx.intent["media_item_id"]),
            ig_account_id=str(ctx.intent["ig_account_id"]),
            intent_id=ctx.intent_id,
            # The raw column, as `command_executors._posted_effects` passes it:
            # NULL means "no workspace value", and `posted_effects` owns the
            # fallback (`DEFAULT_REPOST_TTL_DAYS`) for all three of its writers.
            # Resolving it here with a default of this function's own would
            # make a worker publish lock for 7 days and a human's "mark as
            # posted" for 30, for the same `kind`.
            ttl_days=ctx.intent["repost_ttl_days"],
        )
        # The card said "✅ Approved by … — posting shortly"; now it says
        # posted. The tap already superseded the card (its buttons are gone),
        # so this is a RESTATE, not a supersede: every card of the intent that
        # still has a message to edit, in every push binding, gains the
        # terminal line — in THIS transaction, so a rolled-back confirm takes
        # the edit with it.
        line = prompts.outcome_line(
            "posted",
            by=None,
            at=(now_fn() if now_fn is not None else datetime.now(timezone.utc)),
            tz=ctx.tz,
            rule=ctx.intent.get("approval_rule"),
        )
        await outbox.restate_everywhere(
            session,
            workspace_id=ctx.workspace_id,
            intent_id=ctx.intent_id,
            outcome_text=line,
        )
        await finalize_job(session, ctx.job["id"], ctx.job["lease_token"], "succeeded")
    await _destroy_transit_best_effort(ctx, transit)
    return POSTED


def _review_notice(evidence) -> str:
    """The notice of a past post parked for review: why it was refused, in
    plain words, when its refusal says (`refusal_evidence.plain`)."""
    said = refusal_evidence.plain(evidence)
    refused = f" Refused: {said}." if said else ""
    return (
        "This story from your Instagram past posts needs review before another"
        f" attempt.{refused} Open the Queue to choose."
    )


async def _past_posts_refusal(
    uow, ctx, reason, backoff_seconds, now_fn, *, transit=None, evidence=None
):
    """Wait, or park the story for review, on a past post's refusal. The
    refused fetch's evidence, when the refusal carries one, rides with the
    reason: `last_error -> 'error' -> 'refusal'`, the audit detail's `refusal`
    and the review notice (`refusal_evidence`)."""
    if reason == "selected_asset_changed":
        reason = "past_posts_content_changed"
    if reason == "asset_unavailable":
        reason = "past_posts_content_unavailable"
    if reason in (
        "source_generation_changed",
        "source_epoch_changed",
        "source_credential_changed",
    ):
        reason = "past_posts_revalidation_required"
    immediate = reason in (
        "past_posts_operation_unresolved",
        "past_posts_content_changed",
        "past_posts_content_unavailable",
        "past_posts_pipeline_not_configured",
    )
    count = ctx.count("past_posts_waits") + 1
    refusal = {"refusal": evidence} if evidence else {}
    error = {
        "v": 1,
        "error": {
            "type": "PastPostsEffectRefused",
            "reason": reason,
            "message": reason,
            **refusal,
        },
    }
    now = now_fn()
    cancelled = False
    async with _leased_tx(uow, ctx.job) as session:
        row = (
            (
                await session.execute(
                    text(
                        "SELECT state,cancel_requested,cap_consumed_on,transit_asset_ref FROM post_intents WHERE id=:id"
                    ),
                    dict(id=ctx.intent_id),
                )
            )
            .mappings()
            .first()
        )
        current = row["state"] if row else None
        if current not in ("approved", "publishing"):
            await finalize_job(
                session, ctx.job["id"], ctx.job["lease_token"], "cancelled"
            )
            return CANCELLED
        if current == "approved" and row["cancel_requested"]:
            # The cancel may have arrived after load or during preparation.
            # The existing refund/terminal authority runs in this SAME lock unit.
            ctx.intent.update(dict(row))
            await _cancel_in(session, ctx)
            cancelled = True
        else:
            await session.execute(
                text(
                    "UPDATE post_intents SET last_error=CAST(:error AS jsonb) WHERE id=:id"
                ),
                dict(id=ctx.intent_id, error=json.dumps(error)),
            )
            await _bump(session, ctx, past_posts_waits=count)
            await audit.record(
                session,
                workspace_id=ctx.workspace_id,
                entity_kind="post_intent",
                entity_id_sql="CAST(:intent AS uuid)",
                intent=ctx.intent_id,
                from_state=current,
                to_state=current,
                detail={"reason": reason, **refusal},
            )
            if immediate or count > len(backoff_seconds):
                await park_for_review(
                    session,
                    workspace_id=ctx.workspace_id,
                    intent_id=ctx.intent_id,
                    from_state=current,
                    tz=ctx.tz,
                    notice=_review_notice(evidence),
                )
                await finalize_job(
                    session, ctx.job["id"], ctx.job["lease_token"], "review_required"
                )
                ctx.gave_up_on = error["error"]
                return POISONED
            if current == "publishing":
                await _step_back(session, ctx)
            run_at = now + timedelta(
                seconds=backoff_seconds[min(count - 1, len(backoff_seconds) - 1)]
            )
            await reschedule_job(
                session,
                ctx.job["id"],
                ctx.job["lease_token"],
                run_at=run_at,
                restore_attempt=True,
            )
    if cancelled:
        await _destroy_transit_best_effort(ctx, transit)
        return CANCELLED
    return RETRY_SCHEDULED

"""The RLS runtime harness against the full schema.

`test_rls_harness.py` proves the PREMISE on a one-table probe (owner bypasses,
login confined, the schema gate structurally blind, tenant context leaks
across connection reuse). This module is the other half: the DECLARED RUNTIME
LOGINS against the schema built from code under its non-superuser owner.

EXERCISED, not asserted-present: the policy census below includes all 133 rows of
`pg_policies`, asserted equal to the live catalog at (table, cmd, roles)
grain — so a smuggled permissive policy on an already-covered table is a red
test — and every census row carries a DISPOSITION naming how this module
drives it (matrix read+write as both logins, a door's definer body, a direct
machinery probe) or disclosing that it is evaluated-but-not-effect-driven in
this world (the zero-row sweeps). Maintenance witnesses identify their exercised
commands and explicitly disclose granted commands they do not exercise. Only
owner sessions assume the maintenance role for isolated probes. Every zero/denial assertion is
paired with a positive control on its own axis.

Two schema truths asserted rather than assumed:
- ABSENT tenant context yields an EMPTY SET on the tenant tables (the
  policies read the GUC via ``NULLIF(current_setting(..., true), '')``) —
  deliberately different from the probe harness's 42704 — EXCEPT ``jobs``,
  whose policy is ``workspace_id = T OR workspace_id IS NULL`` by design:
  absent context sees exactly the system rows, and the matrix pins that.
- Governance mutations (workspaces, workspace_members, channel_bindings,
  ig_accounts, oauth_credentials) require the actor GUCs; write probes set
  them the way every runtime unit of work does.

Out of CI reach, stated rather than faked: the clause "runtime
deployment env contains connection strings for exactly svc_ingress and
svc_worker" is a deployment property (an ops gate), and whether any prod path
connects as an owner-equivalent role needs prod credentials the test
suite does not hold.
"""

import hashlib
import uuid
from dataclasses import dataclass, field

import psycopg2
import psycopg2.errors
import pytest
from sqlalchemy import text

from src.services.target import sessions
from tests.scripts.conftest import (
    NOLOGIN_ROLES,
    SERVICE_ROLES,
    _scratch,
    as_user,
    build_world,
    ingress_engine,
    seed_workspace_chain,
    txn,
)

pytestmark = [pytest.mark.integration, pytest.mark.slow]

WS_A_NAME = "f4-tenant-a"
WS_B_NAME = "f4-tenant-b"

LOGINS = ("svc_worker", "svc_ingress")
T = ("svc_ingress", "svc_worker")  # the tenant-policy TO-list, alphabetical

#: THE ORACLE — every policy in `07_row_security.sql`/`auth_plane.py` at (policy, table, cmd, roles) grain,
#: with its disposition in this module. Asserted equal to pg_policies by
#: test_the_census_matches_the_catalog_exactly; dispositions are asserted
#: complete (every row has one) and honest (the disclosed set is pinned).
#: Disposition vocabulary:
#: matrix — read AND write driven as both logins via the isolation matrix
#: matrix-read — read-only policy driven via the matrix SELECT leg
#: insert-pair — INSERT policy driven by an own-succeeds/foreign-refused pair
#: door:<fn> — evaluated inside that SECURITY DEFINER body; "armed" doors
#: move rows under it, the rest evaluate it over this world
#: door-read:<fn> — SELECT driven by an allowed login through a definer
#: maintenance — read or write driven as svc_maintenance
#: trigger-only:<fn> — driven by a trigger through its definer
#: unevaluated — retained policy without an exercised command in this module
#: machinery — driven by a direct probe as the granted login
#: auth — driven by the auth-plane sweep and owner-read policy tests
POLICY_CENSUS = {
    ("p_tenant_workspaces", "workspaces", "ALL", T): "matrix",
    ("p_clock_ws", "workspaces", "SELECT", ("svc_clock",)): "door:fn_clock_tick",
    (
        "p_maint_ws",
        "workspaces",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_offboard_finalize",
    (
        "p_member_ws",
        "workspaces",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    ("p_tenant", "workspace_members", "ALL", T): "matrix",
    (
        "p_member_members",
        "workspace_members",
        "ALL",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    ("p_tenant", "workspace_invitations", "ALL", T): "matrix",
    (
        "p_maint_invites",
        "workspace_invitations",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_reaper_sweep",
    (
        "p_member_invites",
        "workspace_invitations",
        "ALL",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    ("p_user_plane", "users", "ALL", T): "matrix-userplane",
    ("p_user_plane", "user_identities", "ALL", T): "matrix-userplane",
    ("p_user_plane", "onboarding_sessions", "ALL", T): "matrix-userplane",
    (
        "p_maint_onboard",
        "onboarding_sessions",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_reaper_sweep",
    ("p_tenant", "channel_bindings", "ALL", T): "matrix",
    (
        "p_member_binds",
        "channel_bindings",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    ("p_tenant", "ig_accounts", "ALL", T): "matrix",
    ("p_clock_acct_s", "ig_accounts", "SELECT", ("svc_clock",)): "door:fn_clock_tick",
    ("p_clock_acct_u", "ig_accounts", "UPDATE", ("svc_clock",)): "door:fn_clock_tick",
    # fleet health functions: the one table svc_maintenance lacked for the estate-health doors
    # (fn_health_destinations and fn_health_scheduling_lag read it).
    (
        "p_maint_accts",
        "ig_accounts",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_health_destinations",
    # worker sweep functions: the three tables svc_maintenance lacked for the worker's doors.
    (
        "p_maint_bindings",
        "channel_bindings",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_sender_sweep",
    (
        "p_maint_media",
        "media_items",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_prompts_due",
    (
        "p_maint_sources",
        "media_sources",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_stranded_sources",
    # `fn_reaper_sweep` deadline leg: the reaper re-arms the source of a sync it ends past its deadline.
    (
        "p_maint_sources_rearm",
        "media_sources",
        "UPDATE",
        ("svc_maintenance",),
    ): "door:fn_reaper_sweep",
    # `fn_activation_funnel`: the two tables svc_maintenance lacked for the activation funnel.
    (
        "p_maint_users",
        "users",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_activation_funnel",
    (
        "p_maint_members",
        "workspace_members",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_activation_funnel",
    ("p_tenant", "provider_quarantine", "ALL", T): "matrix",
    (
        "p_claim_quar",
        "provider_quarantine",
        "SELECT",
        ("svc_claim",),
    ): "door:fn_claim_job",
    ("p_tenant", "media_sources", "ALL", T): "matrix",
    ("p_clock_src_s", "media_sources", "SELECT", ("svc_clock",)): "door:fn_clock_tick",
    ("p_clock_src_u", "media_sources", "UPDATE", ("svc_clock",)): "door:fn_clock_tick",
    ("p_tenant", "oauth_credentials", "ALL", T): "matrix",
    (
        "p_clock_cred_s",
        "oauth_credentials",
        "SELECT",
        ("svc_clock",),
    ): "door:fn_clock_tick",
    (
        "p_clock_cred_u",
        "oauth_credentials",
        "UPDATE",
        ("svc_clock",),
    ): "door:fn_clock_tick",
    ("p_tenant", "media_items", "ALL", T): "matrix",
    ("p_tenant", "media_source_destinations", "ALL", T): "matrix",
    ("p_tenant", "instagram_past_posts_generations", "ALL", T): "matrix",
    ("p_tenant", "instagram_source_policies", "ALL", T): "matrix",
    ("p_tenant", "instagram_media_index", "ALL", T): "matrix",
    ("p_tenant", "instagram_media_assets", "ALL", T): "matrix",
    ("p_tenant", "instagram_item_tombstones", "ALL", T): "matrix",
    ("p_tenant", "instagram_artifacts", "ALL", T): "matrix",
    ("p_tenant", "instagram_intent_provenance", "ALL", T): "matrix",
    ("p_tenant", "instagram_operation_provenance", "ALL", T): "matrix",
    # `fn_source_asset_suitability`: the selected-preparation discovery door reads current bound proof.
    (
        "p_selected_preparation_read",
        "instagram_intent_provenance",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_selected_preparation_due",
    (
        "p_selected_preparation_read",
        "instagram_media_index",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_selected_preparation_due",
    (
        "p_selected_preparation_read",
        "instagram_media_assets",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_selected_preparation_due",
    # `meta_identity_mappings`: verified Meta identity mappings — the logins' own tenant rows (the
    # write half is the current flag alone, `SELF_ASSIGN`), the deauthorize
    # door's read and the reconciliation discovery's read.
    ("p_tenant", "meta_identity_mappings", "ALL", T): "matrix",
    (
        "p_maint_meta_mappings",
        "meta_identity_mappings",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_meta_subject_mappings",
    (
        "p_clock_meta_mappings",
        "meta_identity_mappings",
        "SELECT",
        ("svc_clock",),
    ): "door:fn_past_posts_reconcile_jobs",
    # past-posts lifecycle cleanup: the redaction door reads and deletes immutable captures of fenced
    # generations (the intent provenance read is `fn_source_asset_suitability`'s policy).
    (
        "p_maint_redact_read",
        "instagram_operation_provenance",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_past_posts_redact_generation_records",
    (
        "p_maint_redact_delete",
        "instagram_operation_provenance",
        "DELETE",
        ("svc_maintenance",),
    ): "door:fn_past_posts_redact_generation_records",
    (
        "p_maint_redact_delete",
        "instagram_intent_provenance",
        "DELETE",
        ("svc_maintenance",),
    ): "door:fn_past_posts_redact_generation_records",
    (
        "p_maint_redact_read",
        "instagram_artifacts",
        "SELECT",
        ("svc_maintenance",),
    ): "door:fn_past_posts_redact_generation_records",
    (
        "p_maint_redact_delete",
        "instagram_artifacts",
        "DELETE",
        ("svc_maintenance",),
    ): "door:fn_past_posts_redact_generation_records",
    ("p_tenant", "post_locks", "ALL", T): "matrix",
    (
        "p_maint_locks",
        "post_locks",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_reaper_sweep",
    ("p_tenant", "category_post_case_mix", "ALL", T): "matrix",
    ("p_tenant", "post_intents", "ALL", T): "matrix",
    (
        "p_maint_intents",
        "post_intents",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_reconciler_sweep",
    (
        "p_transitions_read",
        "post_intent_transitions",
        "SELECT",
        (
            "svc_claim",
            "svc_clock",
            "svc_ingress",
            "svc_maintenance",
            "svc_membership",
            "svc_worker",
        ),
    ): "matrix-read",
    ("p_audit_ins", "audit_events", "INSERT", T): "insert-pair",
    ("p_audit_sel", "audit_events", "SELECT", T): "matrix-read",
    (
        "p_audit_sys",
        "audit_events",
        "INSERT",
        ("svc_claim", "svc_clock", "svc_maintenance", "svc_membership"),
    ): "door:fn_invitation_accept",
    (
        "p_audit_retention_sel",
        "audit_events",
        "SELECT",
        ("svc_maintenance",),
    ): "door-read:fn_activation_funnel",
    (
        "p_audit_retention_del",
        "audit_events",
        "DELETE",
        ("svc_maintenance",),
    ): "unevaluated",
    ("p_tenant", "daily_post_counts", "ALL", T): "matrix",
    (
        "p_maint_dpc",
        "daily_post_counts",
        "ALL",
        ("svc_maintenance",),
    ): "door-read:fn_health_publish_attempts",
    ("p_jobs", "jobs", "ALL", T): "matrix",
    ("p_claim_jobs", "jobs", "ALL", ("svc_claim",)): "door:fn_claim_job",
    ("p_clock_jobs", "jobs", "ALL", ("svc_clock",)): "door:fn_clock_tick",
    ("p_maint_jobs", "jobs", "ALL", ("svc_maintenance",)): "maintenance",
    ("p_tenant", "channel_outbox", "ALL", T): "matrix",
    (
        "p_maint_outbox",
        "channel_outbox",
        "ALL",
        ("svc_maintenance",),
    ): "door-read:fn_health_outbox_pending",
    (
        "p_member_outbox",
        "channel_outbox",
        "INSERT",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    ("p_tenant", "provider_operations", "ALL", T): "matrix",
    (
        "p_maint_ops",
        "provider_operations",
        "ALL",
        ("svc_maintenance",),
    ): "maintenance",
    ("p_dedup", "command_dedup", "ALL", ("svc_ingress",)): "machinery",
    (
        "p_maint_dedup",
        "command_dedup",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_auth_plane_sweep",
    ("p_rate", "rate_counters", "ALL", T): "machinery",
    (
        "p_maint_rate",
        "rate_counters",
        "ALL",
        ("svc_maintenance",),
    ): "door:fn_retention_batch",
    ("p_auth_ingress_sessions", "session_tokens", "ALL", ("svc_ingress",)): "auth",
    ("p_auth_sweep_sessions", "session_tokens", "ALL", ("svc_maintenance",)): "auth",
    ("p_auth_ingress_states", "oauth_states", "ALL", ("svc_ingress",)): "auth",
    ("p_auth_sweep_states", "oauth_states", "ALL", ("svc_maintenance",)): "auth",
    ("p_auth_ingress_svctok", "service_tokens", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_read_self", "owner_read_people", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_read_bound", "owner_read_connections", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_read_bound", "owner_read_calls", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_change_bound", "owner_changes", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_change_decide", "owner_changes", "UPDATE", ("svc_ingress",)): "auth",
    ("p_owner_read_reserve", "owner_read_issued", "INSERT", ("svc_ingress",)): "auth",
    (
        "p_owner_read_internal",
        "owner_read_connections",
        "ALL",
        ("svc_membership",),
    ): "door:fn_owner_read_route",
    ("p_owner_read_bound", "owner_read_exchanges", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_read_bound", "owner_read_refreshes", "ALL", ("svc_ingress",)): "auth",
    ("p_owner_read_self", "owner_read_retirements", "SELECT", ("svc_ingress",)): "auth",
    (
        "p_owner_read_lookup",
        "owner_read_exchanges",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_owner_read_exchange_route",
    (
        "p_owner_read_lookup",
        "owner_read_refreshes",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_owner_read_exchange_route",
    (
        "p_owner_read_retire",
        "owner_read_retirements",
        "INSERT",
        ("svc_membership",),
    ): "trigger-only:trg_owner_read_epoch_retire",
    (
        "p_owner_read_prune",
        "owner_read_connections",
        "ALL",
        ("svc_maintenance",),
    ): "maintenance",
    (
        "p_owner_read_prune",
        "owner_read_exchanges",
        "SELECT",
        ("svc_maintenance",),
    ): "maintenance",
    (
        "p_owner_read_prune",
        "owner_read_retirements",
        "ALL",
        ("svc_maintenance",),
    ): "maintenance",
    # OAuth past-posts choice: an Instagram connect's applied result, the API's alone — its
    # callback inserts one and the initiating member session reads it.
    (
        "p_ingress_connection_results",
        "oauth_connection_results",
        "ALL",
        ("svc_ingress",),
    ): "insert-pair",
    # workspace member removal: the removals record, the membership doors' alone (workspace_membership removal checks revoked the
    # logins' read and dropped their policy).
    (
        "p_member_removals",
        "workspace_member_removals",
        "ALL",
        ("svc_membership",),
    ): "door:fn_member_remove",
    # `fn_signup_admitted`: the owner's sign-up admissions — global, and read only by the door.
    (
        "p_member_admissions",
        "signup_admissions",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_signup_admitted",
    # `waitlist_entries`: the marketing waitlist — the API may add an address, nothing else.
    (
        "p_ingress_waitlist",
        "waitlist_entries",
        "INSERT",
        ("svc_ingress",),
    ): "machinery",
    # `fn_identity_unlink`: a person's own Telegram unlink — the door's read and delete.
    (
        "p_member_identities",
        "user_identities",
        "ALL",
        ("svc_membership",),
    ): "door:fn_identity_unlink",
    # invitation legitimacy checks: the doors read an inviter's account state — users' id and state
    # only, by column grant.
    (
        "p_member_users",
        "users",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_invitation_accept",
    # signup admission functions: the admission doors write the admissions and read the waitlist —
    # global tables the runtime logins still hold no grant on.
    (
        "p_member_admissions_ins",
        "signup_admissions",
        "INSERT",
        ("svc_membership",),
    ): "door:fn_signup_admit",
    # Enrollment is global. Only the membership doors read or change the policy
    # and append its decision history.
    (
        "p_enrollment_policy_member",
        "enrollment_policy",
        "ALL",
        ("svc_membership",),
    ): "door:fn_enrollment_change",
    (
        "p_enrollment_decisions_member",
        "enrollment_decisions",
        "ALL",
        ("svc_membership",),
    ): "door:fn_enrollment_change",
    # `trg_signup_admission_consume`'s trigger-only definer (`TRIGGER_DEFINERS`) updates through it too,
    # with no policy of its own.
    (
        "p_member_admissions_upd",
        "signup_admissions",
        "UPDATE",
        ("svc_membership",),
    ): "door:fn_signup_link",
    (
        "p_member_waitlist",
        "waitlist_entries",
        "SELECT",
        ("svc_membership",),
    ): "door:fn_waitlist",
}

# Meta deletion receipt functions: the Meta deletion receipts are the doors' alone — svc_maintenance's
# receive, status, scope and progress doors, and the clock's cleanup sweep.
for _name, _table in (
    ("p_maint_meta_receipts", "meta_deletion_receipts"),
    ("p_maint_meta_scopes", "meta_deletion_receipt_scopes"),
    ("p_maint_meta_generations", "meta_deletion_receipt_generations"),
    ("p_maint_meta_capabilities", "meta_deletion_receipt_capabilities"),
):
    POLICY_CENSUS[(_name, _table, "ALL", ("svc_maintenance",))] = (
        "door:fn_meta_deletion_receive"
    )
for _name, _table, _cmd in (
    ("p_clock_meta_receipts_s", "meta_deletion_receipts", "SELECT"),
    ("p_clock_meta_receipts_u", "meta_deletion_receipts", "UPDATE"),
    ("p_clock_meta_scopes_s", "meta_deletion_receipt_scopes", "SELECT"),
    ("p_clock_meta_scopes_u", "meta_deletion_receipt_scopes", "UPDATE"),
    ("p_clock_meta_generations", "meta_deletion_receipt_generations", "SELECT"),
):
    POLICY_CENSUS[(_name, _table, _cmd, ("svc_clock",))] = (
        "door:fn_meta_receipt_cleanup_jobs"
    )

# approval rules: metadata and row-lock predicates evaluated by the canonical job doors.
_SOURCE_READ_ROLES = ("svc_claim", "svc_clock", "svc_maintenance")
for _table in (
    "workspaces",
    "ig_accounts",
    "media_sources",
    "oauth_credentials",
    "instagram_past_posts_generations",
    "category_post_case_mix",
    "media_source_destinations",
):
    POLICY_CENSUS[("p_source_read", _table, "SELECT", _SOURCE_READ_ROLES)] = (
        "door:fn_claim_job"
    )
for _table in (
    "workspaces",
    "ig_accounts",
    "media_sources",
    "oauth_credentials",
    "instagram_past_posts_generations",
):
    POLICY_CENSUS[("p_source_read_lock", _table, "UPDATE", _SOURCE_READ_ROLES)] = (
        "door:fn_claim_job"
    )

#: The shared tenant-GUC tables. Ingress-only owner reads require an actor
#: as well as a tenant and have their own matrix in TestOwnerReadPolicies.
GUC_TABLES = sorted(
    {
        table
        for (_, table, _, roles), _d in POLICY_CENSUS.items()
        if roles == T
        and table
        not in ("users", "user_identities", "onboarding_sessions", "rate_counters")
    }
    | {"audit_events"}
)

#: Tables whose ALL-policy rows the matrix WRITE leg drives (self-assign
#: UPDATE). audit_events is INSERT/SELECT-only for the logins by grant.
MATRIX_WRITE_TABLES = sorted(set(GUC_TABLES) - {"audit_events"})

#: The column the write leg self-assigns where the logins' UPDATE grant is a
#: column grant: a mapping's current flag is the only column they may write
#: (`meta_identity_mappings`). Every other table self-assigns its tenant key.
SELF_ASSIGN = {"meta_identity_mappings": "is_current"}

#: Governance tables (`intent_ledger.py`'s tg_audit_* attach list): mutations need actors.
GOVERNANCE = {
    "workspaces",
    "workspace_members",
    "channel_bindings",
    "ig_accounts",
    "oauth_credentials",
}

# These witnesses partition each affected policy's granted commands. An ALL
# policy can have a read witness without claiming that its delete path runs.
MAINTENANCE_COMMAND_COVERAGE = {
    "p_audit_retention_sel": ({"SELECT"}, set()),
    "p_audit_retention_del": (set(), {"DELETE"}),
    "p_maint_dpc": ({"SELECT"}, {"DELETE"}),
    "p_maint_jobs": ({"SELECT", "UPDATE"}, {"INSERT", "DELETE"}),
    "p_maint_outbox": ({"SELECT"}, {"DELETE"}),
    "p_maint_ops": ({"SELECT"}, {"DELETE"}),
}


#: Doors: name -> (permitted login, exercising call). One registry, so the
#: pairing cannot drift; the catalog census asserts the keyset and grants.
DOORS = {
    "fn_owner_read_exchange_route": (
        "svc_ingress",
        "SELECT * FROM fn_owner_read_exchange_route('code',repeat('0',64),'fixture','https://fixture.invalid/mcp')",
    ),
    # Owner only. The empty set denies both runtime logins.
    "fn_owner_read_prune": ((), "SELECT fn_owner_read_prune()"),
    "fn_owner_read_route": (
        "svc_ingress",
        "SELECT * FROM fn_owner_read_route(repeat('0', 64), 'mcp', 'https://fixture.invalid/mcp')",
    ),
    "fn_selected_preparation_due": (
        "svc_worker",
        "SELECT * FROM fn_selected_preparation_due(0)",
    ),
    "fn_mix_conversion_jobs": (
        "svc_worker",
        "SELECT fn_mix_conversion_jobs(0, 'synthetic-run', repeat('a',64))",
    ),
    "fn_claim_job": (
        "svc_worker",
        "SELECT * FROM fn_claim_job('interactive', 'f4-runner', interval '2 minutes', 4)",
    ),
    "fn_extend_leases": (
        "svc_worker",
        "SELECT fn_extend_leases(ARRAY[]::uuid[], interval '2 minutes')",
    ),
    "fn_clock_tick": (
        "svc_worker",
        "SELECT * FROM fn_clock_tick(5, interval '5 minutes',"
        " '{\"reap_expired\": 1}'::jsonb)",
    ),
    "fn_reconciler_sweep": (
        "svc_worker",
        "SELECT * FROM fn_reconciler_sweep(5, ARRAY[interval '1 minute'], interval '1 day')",
    ),
    "fn_reaper_sweep": (
        "svc_worker",
        "SELECT * FROM fn_reaper_sweep(5, interval '1 day', interval '1 day')",
    ),
    # The fourteenth door (`post_intent_transitions`): the
    # reaper's listing of stale approved stories, read across tenants for the
    # reap executor's per-row park.
    "fn_reaper_stale_approved": (
        "svc_worker",
        "SELECT * FROM fn_reaper_stale_approved(interval '3 days', 5)",
    ),
    # The reaper's listing of late past-posts cadence stories, read across
    # tenants for the reap executor's per-story park.
    "fn_reaper_late_past_posts": (
        "svc_worker",
        "SELECT * FROM fn_reaper_late_past_posts(interval '1 hour', 5)",
    ),
    "fn_retention_batch": (
        "svc_worker",
        "SELECT * FROM fn_retention_batch('rate_counters', interval '90 days', 5)",
    ),
    "fn_offboard_finalize": (
        "svc_worker",
        "SELECT fn_offboard_finalize('00000000-0000-0000-0000-000000000000'::uuid, interval '1 day')",
    ),
    "fn_auth_plane_sweep": (
        "svc_worker",
        "SELECT fn_auth_plane_sweep(interval '1 day', interval '1 day', interval '1 day', 100)",
    ),
    "fn_resolve_binding": (
        "svc_ingress",
        "SELECT * FROM fn_resolve_binding('telegram_group', '-1000')",
    ),
    "fn_group_member_seen": (
        "svc_ingress",
        "SELECT * FROM fn_group_member_seen('telegram_group', '-1000',"
        " '00000000-0000-0000-0000-000000000000'::uuid)",
    ),
    "fn_invitation_accept": (
        "svc_ingress",
        "SELECT * FROM fn_invitation_accept('nope',"
        " '00000000-0000-0000-0000-000000000000'::uuid, 'telegram', NULL, 1, 'web')",
    ),
    # The tenth door (`fn_memberships_for_caller`): a user-plane READ, so its exercising call
    # carries no arguments — the caller is app.actor_user_id, read inside the
    # body, and an unclaimed session reads zero rows rather than anyone's.
    # The thirteenth door (`fn_channel_join` / `fn_channel_leave`): the revoke for every join edge. Three
    # uuids that name nobody. The door checks its caller first (workspace_membership removal checks), so
    # in an unclaimed session the body raises (by message); the call only runs
    # as the denied login, whose missing EXECUTE refuses it before the body.
    "fn_member_remove": (
        "svc_ingress",
        "SELECT * FROM fn_member_remove('00000000-0000-4000-8000-000000000001'::uuid,"
        " '00000000-0000-4000-8000-000000000002'::uuid,"
        " '00000000-0000-4000-8000-000000000003'::uuid)",
    ),
    "fn_memberships_for_caller": (
        "svc_ingress",
        "SELECT * FROM fn_memberships_for_caller()",
    ),
    # `fn_signup_admitted`: may a new Google account create its user? One boolean
    # for one address — an address nobody admitted or invited answers false.
    "fn_signup_admitted": (
        "svc_ingress",
        "SELECT fn_signup_admitted('nobody@example.com')",
    ),
    # `fn_identity_unlink`: a person unlinks their own Telegram identity. A uuid
    # that names nobody answers not_linked, never a raise.
    "fn_identity_unlink": (
        "svc_ingress",
        "SELECT fn_identity_unlink('00000000-4000-4000-8000-000000000099'::uuid,"
        " 'telegram')",
    ),
    # invitee invitation functions: an invited person's own invitations, and a fresh link.
    # An address nobody invited lists nothing and rotates nothing.
    "fn_invitations_for": (
        "svc_ingress",
        "SELECT * FROM fn_invitations_for("
        "'00000000-4000-4000-8000-000000000099'::uuid, 'nobody@example.com', 20)",
    ),
    "fn_invitation_for_link": (
        "svc_ingress",
        "SELECT * FROM fn_invitation_for_link('x',"
        " '00000000-4000-4000-8000-000000000099'::uuid, 'nobody@example.com')",
    ),
    "fn_invitation_reissue": (
        "svc_ingress",
        "SELECT * FROM fn_invitation_reissue("
        "'00000000-4000-4000-8000-000000000099'::uuid, 'nobody@example.com', 'x')",
    ),
    # signup admission functions: admitting from the waitlist. The list, the
    # admission and the claim are the API's; storing the link the email
    # carried is the worker's. Each call runs only as the login denied it, so
    # nothing is ever admitted, stored or claimed here.
    "fn_waitlist": (
        "svc_ingress",
        "SELECT * FROM fn_waitlist(20, NULL)",
    ),
    "fn_signup_admit": (
        "svc_ingress",
        "SELECT fn_signup_admit('nobody@example.com')",
    ),
    "fn_enrollment_view": (
        "svc_ingress",
        "SELECT fn_enrollment_view()",
    ),
    "fn_enrollment_change": (
        "svc_ingress",
        "SELECT fn_enrollment_change("
        "'00000000-0000-4000-8000-000000000001'::uuid,"
        " 'owner', '00000000-0000-4000-8000-000000000002'::uuid,"
        " 1, 'pause', 'incident', NULL, NULL, NULL)",
    ),
    "fn_signup_link": (
        "svc_worker",
        "SELECT fn_signup_link('nobody@example.com', 'x')",
    ),
    "fn_signup_claim": (
        "svc_ingress",
        "SELECT fn_signup_claim('x')",
    ),
    # The estate-health doors (fleet health functions): the estate-wide reads behind
    # /health/posting and /health/scheduling, each a health-module query.
    # The four posting/lag reads are the API's alone; the three backpressure
    # reads are shared with the worker, whose status line renders the same
    # snapshot — the one place a door has TWO permitted logins; the read that
    # NAMES the waiting tenant is the worker's alone; the Meta callback's
    # account lookup (the third tenant-less read on the API) is the API's.
    "fn_health_posting_freshness": (
        "svc_ingress",
        "SELECT * FROM fn_health_posting_freshness()",
    ),
    "fn_health_publish_attempts": (
        "svc_ingress",
        "SELECT * FROM fn_health_publish_attempts()",
    ),
    "fn_health_destinations": (
        "svc_ingress",
        "SELECT * FROM fn_health_destinations()",
    ),
    "fn_health_scheduling_lag": (
        "svc_ingress",
        "SELECT * FROM fn_health_scheduling_lag()",
    ),
    "fn_health_ready_lanes": (
        ("svc_ingress", "svc_worker"),
        "SELECT * FROM fn_health_ready_lanes()",
    ),
    "fn_health_outbox_pending": (
        ("svc_ingress", "svc_worker"),
        "SELECT fn_health_outbox_pending()",
    ),
    "fn_health_oldest_tenant_wait": (
        ("svc_ingress", "svc_worker"),
        "SELECT * FROM fn_health_oldest_tenant_wait()",
    ),
    "fn_health_oldest_tenant_wait_named": (
        "svc_worker",
        "SELECT * FROM fn_health_oldest_tenant_wait_named()",
    ),
    "fn_meta_accounts_for_ref": (
        "svc_ingress",
        "SELECT * FROM fn_meta_accounts_for_ref('no-such-ref')",
    ),
    # The worker's doors (worker sweep functions): the tenant-less
    # sweeps' reads. The sender sweep is one door (its INSERT … SELECT is one
    # statement); the other four return rows with their workspace ids and the
    # worker writes per workspace under that tenant.
    "fn_sender_sweep": (
        "svc_worker",
        # a bound of 0: the probe proves EXECUTE, it must not mint a job
        "SELECT fn_sender_sweep('tg:', 3, 600, 30, 0)",
    ),
    "fn_prompts_due": (
        "svc_worker",
        "SELECT * FROM fn_prompts_due(50)",
    ),
    "fn_prompts_pending": (
        "svc_worker",
        "SELECT * FROM fn_prompts_pending(50)",
    ),
    "fn_settled_cards": (
        "svc_worker",
        "SELECT * FROM fn_settled_cards(ARRAY['posted'], 50)",
    ),
    "fn_stranded_sources": (
        "svc_worker",
        "SELECT * FROM fn_stranded_sources(0, 10)",
    ),
    # `fn_planned_serve` / `fn_planned_misses`: the planned stories that will not be served —
    # the prompt sweeper's miss leg reads them and ends each under its tenant.
    "fn_planned_misses": (
        "svc_worker",
        "SELECT * FROM fn_planned_misses(50, interval '1 hour')",
    ),
    # outbox failure records: the outbox's delivery failures and deliveries in
    # a window, estate-wide, behind /health/delivery. Counts only, shared with
    # the worker like the backpressure reads.
    "fn_health_outbox_failures": (
        ("svc_ingress", "svc_worker"),
        "SELECT * FROM fn_health_outbox_failures(3600)",
    ),
    "fn_health_outbox_sent": (
        ("svc_ingress", "svc_worker"),
        "SELECT fn_health_outbox_sent(3600)",
    ),
    # `fn_activation_funnel`: the activation funnel, counts only across every
    # workspace. The worker's login alone, the one the psql escape hatch
    # connects as; no API principal until an operator principal exists.
    "fn_activation_funnel": (
        "svc_worker",
        "SELECT * FROM fn_activation_funnel(now() - interval '30 days')",
    ),
    # `users.activation_nudge_at`: who is owed the activation nudge, user ids and a
    # stage. The worker's login alone, which runs the sweep; never the API's.
    "fn_activation_stalled": (
        "svc_worker",
        "SELECT * FROM fn_activation_stalled("
        "now() - interval '30 days', interval '72 hours', 20)",
    ),
    # Meta callback functions: the Meta callbacks' tenant-free doors are
    # the API's; the receipt scope reads, progress, redaction and the two
    # job-minting doors are the worker's. No call writes: the reads name
    # nobody, and the writers get an invalid input, an empty scope or a bound
    # of 0.
    "fn_meta_subject_mappings": (
        "svc_ingress",
        "SELECT * FROM fn_meta_subject_mappings('instagram:1', '1')",
    ),
    "fn_meta_deletion_receive": (
        "svc_ingress",
        "SELECT * FROM fn_meta_deletion_receive('nope', ARRAY[]::text[], 1, '1',"
        " NULL, 'x', 300)",
    ),
    "fn_meta_deletion_status": (
        "svc_ingress",
        "SELECT * FROM fn_meta_deletion_status(repeat('0', 64))",
    ),
    "fn_meta_receipt_scope": (
        "svc_worker",
        "SELECT * FROM fn_meta_receipt_scope("
        "'00000000-0000-0000-0000-000000000000'::uuid)",
    ),
    "fn_meta_receipt_progress": (
        "svc_worker",
        "SELECT fn_meta_receipt_progress("
        "'00000000-0000-0000-0000-000000000000'::uuid,"
        " '00000000-0000-0000-0000-000000000000'::uuid,"
        " '00000000-0000-0000-0000-000000000000'::uuid, 'nope', '{}'::jsonb, NULL, 60)",
    ),
    "fn_past_posts_redact_generation_records": (
        "svc_worker",
        "SELECT * FROM fn_past_posts_redact_generation_records("
        "'00000000-0000-0000-0000-000000000000'::uuid, ARRAY[]::uuid[])",
    ),
    "fn_meta_receipt_cleanup_jobs": (
        "svc_worker",
        "SELECT fn_meta_receipt_cleanup_jobs(0)",
    ),
    "fn_past_posts_reconcile_jobs": (
        "svc_worker",
        "SELECT fn_past_posts_reconcile_jobs(0, 'synthetic-run', repeat('a', 64))",
    ),
}

#: SECURITY DEFINER functions that are no door: a trigger runs them, and
#: EXECUTE on them is granted to no role. name -> (owner, tables whose
#: triggers run it). Kept apart from `DOORS` rather than added to it, because
#: PostgreSQL asks for EXECUTE on a trigger's function when the trigger is created, never
#: when a write fires it.
TRIGGER_DEFINERS = {
    "trg_owner_read_epoch_retire": ("svc_membership", ("owner_read_people",)),
    "trg_meta_generation_guard": (
        "svc_maintenance",
        ("instagram_past_posts_generations",),
    ),
    # `trg_signup_admission_consume`: an account created at an admitted address uses
    # the admission up, whichever login inserts the user.
    "trg_users_consume_admission": ("svc_membership", ("users",)),
    "trg_owner_read_connections_retire": (
        "svc_membership",
        ("session_tokens", "users", "workspaces"),
    ),
}


def _exec(dsn, sql, params=None, tenant=None, actor=False, fetch=False):
    """One statement on a fresh connection. ``tenant`` sets the tenant GUC;
    ``actor`` additionally sets the actor GUCs the way every runtime unit of
    work does (governance triggers refuse anonymous mutations)."""
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            if tenant is not None:
                cur.execute("SET app.tenant_id = %s", (str(tenant),))
            if actor:
                cur.execute("SET app.actor_kind = 'user'")
                cur.execute("SET app.actor_user_id = %s", (str(uuid.uuid4()),))
            cur.execute(sql, params)
            if fetch:
                return cur.fetchall()
            return cur.rowcount
    finally:
        conn.close()


def _scalar(dsn, sql, params=None, tenant=None):
    return _exec(dsn, sql, params=params, tenant=tenant, fetch=True)[0][0]


def _external_ref(name: str) -> str:
    return "-100" + str(int(hashlib.sha256(name.encode()).hexdigest()[:8], 16))


def _seed_tenant(conn, name: str) -> dict:
    """One tenant's satellite set over the shared parent chain — every
    GUC-reading table populated. Seeded as the window actor (the table
    owner); owner bypass is the sanctioned seeding path the probe harness
    proved, and the SUBJECT here is the logins."""
    ids = seed_workspace_chain(conn, name)
    ws, iga, mi = ids["ws"], ids["iga"], ids["media"]
    from tests.scripts.test_instagram_catalog_gate import (
        insert_asset,
        seed_past_posts_evidence,
    )

    with conn.cursor() as cur:
        past_posts = seed_past_posts_evidence(cur, ids)
        insert_asset(cur, past_posts, item=past_posts["item"])
        # `meta_identity_mappings`: one verified mapping on the past-posts source's credential, so the
        # mappings' matrix positives read a row of the tenant's own.
        cur.execute(
            "INSERT INTO meta_identity_mappings (workspace_id, ig_account_id,"
            " credential_id, authorization_id, app_identity, subject_ref,"
            " account_ref, method, authorized_at, verified_at)"
            " VALUES (%s, %s, %s, %s, 'instagram:1', %s, %s, 'oauth_exchange',"
            " now(), now())",
            (
                ws,
                iga,
                past_posts["credential"],
                str(uuid.uuid4()),
                str(int(hashlib.sha256(name.encode()).hexdigest()[:12], 16)),
                str(int(hashlib.sha256(name.encode()).hexdigest()[12:24], 16)),
            ),
        )
    conn.commit()
    ids["invite_hash"] = hashlib.sha256(f"invite-{name}".encode()).hexdigest()
    with conn.cursor() as cur:
        cur.execute(
            # invitation legitimacy checks: an invitation admits only while its inviter is still an
            # owner or admin there, so the seeded one is the owner's.
            "INSERT INTO workspace_invitations (workspace_id, token_hash,"
            " delivery_channel, expires_at, role, invited_by_user_id)"
            " VALUES (%s, %s, 'telegram', now() + interval '7 days', 'member', %s)",
            (ws, ids["invite_hash"], ids["user"]),
        )
        cur.execute(
            "INSERT INTO channel_bindings (workspace_id, channel, external_ref)"
            " VALUES (%s, 'telegram_group', %s)",
            (ws, _external_ref(name)),
        )
        cur.execute(
            "INSERT INTO provider_quarantine"
            " (workspace_id, provider, scope_ref, quarantined_until)"
            " VALUES (%s, 'ig', %s, now() + interval '1 hour')",
            (ws, f"ig:quarantined-{name}"),
        )
        cur.execute(
            # workspace Drive grant: a gdrive credential is the WORKSPACE's — no owner column.
            "INSERT INTO oauth_credentials"
            " (workspace_id, provider, encrypted_payload)"
            " VALUES (%s, 'gdrive', 'ct')",
            (ws,),
        )
        cur.execute(
            "INSERT INTO post_locks (workspace_id, media_item_id, kind)"
            " VALUES (%s, %s, 'hold')",
            (ws, mi),
        )
        cur.execute(
            # workspace member removal: a removed person per tenant — the rows the logins are
            # denied (workspace_membership removal checks), so that denial is not an empty table read.
            "INSERT INTO workspace_member_removals (workspace_id, user_id)"
            " VALUES (%s, %s)",
            (ws, ids["user"]),
        )
        cur.execute(
            "INSERT INTO category_post_case_mix (workspace_id, category, ratio)"
            " VALUES (%s, 'cat', 0.5)",
            (ws,),
        )
        cur.execute(
            "INSERT INTO audit_events"
            " (workspace_id, entity_kind, entity_id, to_state, actor_kind)"
            " VALUES (%s, 'workspace', %s, 'seeded', 'system')",
            (ws, ws),
        )
        cur.execute(
            "INSERT INTO daily_post_counts"
            " (workspace_id, ig_account_id, local_date, count, cap_at_write)"
            " VALUES (%s, %s, current_date, 1, 25)",
            (ws, iga),
        )
        cur.execute(
            "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
            " payload, max_attempts) VALUES (%s, 'publish_pipeline',"
            " 'interactive', %s, '{\"v\": 1}', 3)",
            (ws, f"ig:{iga}"),
        )
        cur.execute("SELECT id FROM channel_bindings WHERE workspace_id = %s", (ws,))
        binding = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO channel_outbox (workspace_id, binding_id, kind, payload)"
            " VALUES (%s, %s, 'notification', '{\"v\": 1}')",
            (ws, binding),
        )
        cur.execute(
            "INSERT INTO provider_operations"
            " (workspace_id, intent_id, provider, op_kind, business_key, lease_token)"
            " VALUES (%s, %s, 'ig', 'publish', %s, %s)",
            (ws, ids["intent"], f"bk-{name}", str(uuid.uuid4())),
        )
    conn.commit()
    return ids


def _arm_world(conn, a: dict) -> None:
    """Rows that make the armed doors do observable work: a system job (also
    the p_jobs OR-IS-NULL pin), a slot-due ig_account for the clock, and a
    succeeded job old enough to be a retention sentinel. The rate-counter
    sweep must leave that job intact."""
    with conn.cursor() as cur:
        cur.execute("SET app.actor_kind = 'migration'")
        cur.execute(
            "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
            " payload, max_attempts) VALUES (NULL, 'reap_expired', 'bulk',"
            " 'system:reap', '{\"v\": 1}', 3)"
        )
        cur.execute(
            "UPDATE ig_accounts SET next_slot_at = now() - interval '1 minute'"
            " WHERE id = %s",
            (a["iga"],),
        )
        # System row (NULL workspace) ON PURPOSE: the matrix write leg
        # self-assigns every tenant row, and the touch trigger would reset
        # this row's age — order-dependence measured, not theorized.
        cur.execute(
            "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
            " payload, max_attempts, state, updated_at)"
            " VALUES (NULL, 'retention_sweep', 'bulk', %s, '{\"v\": 1}', 3,"
            " 'succeeded', now() - interval '365 days')",
            (f"old:{uuid.uuid4()}",),
        )
    conn.commit()


@pytest.fixture(scope="module")
def target(admin_conn, owner_actor):
    """The replayed full schema + passwords + two seeded tenants, once.

    Module-scoped (the per-test template idiom cannot hold a role-carrying
    template: grants to cluster roles make drop_service_roles destroy it —
    see conftest's hardened-drop notes). ``_scratch`` is driven directly the
    way the shared database fixtures do; everything after the first ``next`` sits inside
    the try so a failed replay or seed cannot leak the scratch DB and roles
    into the session (the documented cascade class)."""
    gen = _scratch(admin_conn, owner=owner_actor, roles=[])
    owner_world_db = next(gen)
    try:
        dsn = build_world(owner_world_db, owner_actor, admin_conn)
        conn = psycopg2.connect(dsn)
        try:
            a = _seed_tenant(conn, WS_A_NAME)
            b = _seed_tenant(conn, WS_B_NAME)
            _arm_world(conn, a)
        finally:
            conn.close()
        yield {
            "worker": as_user(owner_world_db, "svc_worker"),
            "ingress": as_user(owner_world_db, "svc_ingress"),
            "owner_stream": dsn,
            "a": a,
            "b": b,
        }
    finally:
        gen.close()


def _login_dsn(target, login):
    return target["worker"] if login == "svc_worker" else target["ingress"]


class TestRuntimeTenantIsolationMatrix:
    """Absent/wrong ``app.tenant_id`` cannot read or mutate as the
    exact runtime logins — driven per GUC-reading table, per login, read AND
    write, each zero paired with a positive on the same axis."""

    @pytest.mark.parametrize("login", LOGINS)
    @pytest.mark.parametrize("table", GUC_TABLES)
    def test_select_matrix(self, target, table, login):
        dsn = _login_dsn(target, login)
        key = "id" if table == "workspaces" else "workspace_id"
        own = _scalar(dsn, f"SELECT count(*) FROM {table}", tenant=target["a"]["ws"])
        assert own >= 1, (
            f"{table}/{login}: positive control found no rows under the OWN"
            f" tenant — the zero assertions would be vacuous"
        )
        foreign = _scalar(
            dsn,
            f"SELECT count(*) FROM {table} WHERE {key} = %s",
            params=(str(target["b"]["ws"]),),
            tenant=target["a"]["ws"],
        )
        assert foreign == 0, f"{table}/{login}: tenant A can see tenant B's rows"
        absent = _scalar(dsn, f"SELECT count(*) FROM {table}")
        if table == "jobs":
            # p_jobs is `workspace_id = T OR workspace_id IS NULL` BY DESIGN:
            # absent context sees exactly the system rows — pinned, not
            # accidentally satisfied by a world with no system jobs.
            system = _scalar(
                target["owner_stream"],
                "SELECT count(*) FROM jobs WHERE workspace_id IS NULL",
            )
            assert system >= 1, "the armed world must carry a system job"
            assert absent == system, (
                "jobs under absent context must see exactly the system rows"
            )
            assert own > system, "own context must add tenant rows on top"
        else:
            assert absent == 0, (
                f"{table}/{login}: absent tenant context returned rows —"
                f" NULLIF-wrapped GUC must match nothing"
            )

    @pytest.mark.parametrize("login", LOGINS)
    @pytest.mark.parametrize("table", MATRIX_WRITE_TABLES)
    def test_update_matrix(self, target, table, login):
        """The write half, generically: a self-assign UPDATE exercises USING
        and WITH CHECK on every ALL-policy without table-specific payloads.
        Governance tables get the actor GUCs, as every runtime write does."""
        dsn = _login_dsn(target, login)
        key = "id" if table == "workspaces" else "workspace_id"
        column = SELF_ASSIGN.get(table, key)
        actor = table in GOVERNANCE
        own = _exec(
            dsn,
            f"UPDATE {table} SET {column} = {column} WHERE {key} = %s",
            params=(str(target["a"]["ws"]),),
            tenant=target["a"]["ws"],
            actor=actor,
        )
        assert own >= 1, (
            f"{table}/{login}: the write positive touched no rows —"
            f" the foreign zero below would be vacuous"
        )
        foreign = _exec(
            dsn,
            f"UPDATE {table} SET {column} = {column} WHERE {key} = %s",
            params=(str(target["b"]["ws"]),),
            tenant=target["a"]["ws"],
            actor=actor,
        )
        assert foreign == 0, f"{table}/{login}: cross-tenant UPDATE moved rows"

    def test_cross_tenant_insert_is_refused_by_the_policy_not_a_missing_grant(
        self, target
    ):
        """The refusal must be RLS's (WITH CHECK), not a grant accident — the
        message is matched, and the same-verb positive proves the grant."""
        ok = _exec(
            target["worker"],
            "INSERT INTO category_post_case_mix (workspace_id, category, ratio)"
            " VALUES (%s, 'ins-own', 0.1)",
            params=(str(target["a"]["ws"]),),
            tenant=target["a"]["ws"],
        )
        assert ok == 1
        with pytest.raises(
            psycopg2.errors.InsufficientPrivilege,
            match="row-level security policy",
        ):
            _exec(
                target["worker"],
                "INSERT INTO category_post_case_mix (workspace_id, category, ratio)"
                " VALUES (%s, 'smuggled', 0.1)",
                params=(str(target["b"]["ws"]),),
                tenant=target["a"]["ws"],
            )

    def test_audit_insert_carries_the_tenant_or_is_refused(self, target):
        ok = _exec(
            target["worker"],
            "INSERT INTO audit_events (workspace_id, entity_kind, entity_id,"
            " to_state, actor_kind) VALUES (%s, 'workspace', %s, 'f4', 'user')",
            params=(str(target["a"]["ws"]), str(target["a"]["ws"])),
            tenant=target["a"]["ws"],
        )
        assert ok == 1
        with pytest.raises(
            psycopg2.errors.InsufficientPrivilege,
            match="row-level security policy",
        ):
            _exec(
                target["worker"],
                "INSERT INTO audit_events (workspace_id, entity_kind, entity_id,"
                " to_state, actor_kind) VALUES (%s, 'workspace', %s, 'f4', 'user')",
                params=(str(target["b"]["ws"]), str(target["b"]["ws"])),
                tenant=target["a"]["ws"],
            )

    def test_connection_results_are_the_apis_own_tenant_rows(self, target):
        """OAuth past-posts choice: the API inserts a result into its own tenant only and reads
        only that tenant's, never with no tenant set; a result is never
        rewritten (no UPDATE grant), and the worker holds no grant at all.
        Each refusal beside its positive on the same axis."""
        owner = target["owner_stream"]

        def seed(tenant):
            session = _exec(
                owner,
                "INSERT INTO session_tokens (user_id, token_hash, expires_at)"
                " VALUES (%s, %s, now() + interval '1 day') RETURNING id",
                params=(str(tenant["user"]), uuid.uuid4().hex),
                fetch=True,
            )[0][0]
            return (str(tenant["ws"]), str(tenant["user"]), str(session))

        insert = (
            "INSERT INTO oauth_connection_results (workspace_id, user_id,"
            " session_id, ig_account_id, outcome, history_enabled, mix_revision,"
            " mix_reset_applied, expires_at) VALUES (%s, %s, %s, %s,"
            " 'connected_history_off', false, 0, false, now() + interval '15 minutes')"
        )
        a = (*seed(target["a"]), str(target["a"]["iga"]))
        b = (*seed(target["b"]), str(target["b"]["iga"]))
        assert _exec(owner, insert, params=b) == 1
        a_ws = target["a"]["ws"]

        assert _exec(target["ingress"], insert, params=a, tenant=a_ws) == 1
        with pytest.raises(
            psycopg2.errors.InsufficientPrivilege, match="row-level security policy"
        ):
            _exec(target["ingress"], insert, params=b, tenant=a_ws)
        own = "SELECT count(*) FROM oauth_connection_results"
        assert _scalar(target["ingress"], own, tenant=a_ws) >= 1
        assert (
            _scalar(
                target["ingress"],
                own + " WHERE workspace_id = %s",
                params=(b[0],),
                tenant=a_ws,
            )
            == 0
        )
        assert _scalar(target["ingress"], own) == 0
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            _exec(
                target["ingress"],
                "UPDATE oauth_connection_results SET history_enabled = true",
                tenant=a_ws,
            )
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            _scalar(target["worker"], own, tenant=a_ws)

    def test_userplane_and_machinery_probes(self, target):
        """The `true`-predicate login policies, driven at their grants:
        user-plane reads as both logins; rate_counters as both; command_dedup
        as ingress only — svc_worker holds no grant there, which is asserted
        as the denial it is. waitlist_entries (`waitlist_entries`) is ingress's to add to and
        no one's to read: the INSERT lands and a read back is refused."""
        for login in LOGINS:
            dsn = _login_dsn(target, login)
            assert _scalar(dsn, "SELECT count(*) FROM users") >= 2
            assert (
                _exec(
                    dsn,
                    "INSERT INTO rate_counters (scope, key, window_start, count)"
                    " VALUES ('ws_admission', %s, date_trunc('hour', now()), 1)",
                    params=(f"f4:{login}",),
                )
                == 1
            )
        assert (
            _exec(
                target["ingress"],
                "INSERT INTO command_dedup"
                " (channel, principal, external_ref, fingerprint)"
                " VALUES ('web', 'f4-session', %s, 'fp')",
                params=(str(uuid.uuid4()),),
            )
            == 1
        )
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            _exec(
                target["worker"],
                "INSERT INTO command_dedup"
                " (channel, principal, external_ref, fingerprint)"
                " VALUES ('web', 'f4-worker', 'x', 'fp')",
            )
        assert (
            _exec(
                target["ingress"],
                "INSERT INTO waitlist_entries (email) VALUES (%s)",
                params=(f"f4-{uuid.uuid4().hex[:8]}@example.com",),
            )
            == 1
        )
        for login in LOGINS:
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                _scalar(
                    _login_dsn(target, login), "SELECT count(*) FROM waitlist_entries"
                )

    def test_the_census_matches_the_catalog_exactly(self, target):
        """THE completeness gate, at (policy, table, cmd, roles) grain — a
        smuggled permissive policy on an already-covered table is a census
        diff, not a silent pass (the table-granular form could not see
        that)."""
        rows = _exec(
            target["owner_stream"],
            "SELECT policyname, tablename, cmd, roles FROM pg_policies"
            " WHERE schemaname = 'public'",
            fetch=True,
        )
        catalog = {(r[0], r[1], r[2], tuple(sorted(r[3]))) for r in rows}
        census = {(p, t, c, tuple(sorted(roles))) for (p, t, c, roles) in POLICY_CENSUS}
        assert catalog == census, (
            f"policy census drift: only-in-catalog={sorted(catalog - census)},"
            f" only-in-census={sorted(census - catalog)}"
        )
        # `fn_source_asset_suitability` adds two selected-proof maintenance reads; OAuth past-posts choice the API's
        # connection results; `meta_identity_mappings` has' three, the receipt tables have'
        # nine, the redaction function has five, and `instagram_media_assets` has two.
        assert len(POLICY_CENSUS) == 133

    def test_every_census_row_has_a_disposition_and_the_split_is_honest(self):
        by_kind = {}
        for row, disp in POLICY_CENSUS.items():
            by_kind.setdefault(disp.split(":")[0], []).append(row)
        assert set(by_kind) == {
            "matrix",
            "matrix-read",
            "matrix-userplane",
            "insert-pair",
            "door",
            "door-read",
            "maintenance",
            "trigger-only",
            "unevaluated",
            "machinery",
            "auth",
        }
        # Exact split, so a re-tagged disposition is a visible diff:
        assert len(by_kind["matrix"]) == 26
        # fleet health functions: p_maint_accts; worker sweep functions: the three maintenance reads; `fn_reaper_sweep` deadline leg: the
        # reaper's source re-arm; workspace member removal: the removals record; `fn_signup_admitted`: the sign-up
        # admissions; invitation legitimacy checks: the inviter's account state; `fn_identity_unlink`: the Telegram
        # unlink; the activation funnel's two reads; the admission
        # doors' two writes and their read of the waitlist; the identity mapping functions'
        # two reads; the receipt functions' nine; the redaction function's five;
        # enrollment policy's singleton and decision history, and owner-read routing.
        assert len(by_kind["door"]) == 73
        assert len(by_kind["door-read"]) == 3
        assert len(by_kind["maintenance"]) == 5
        assert len(by_kind["trigger-only"]) == 1
        assert len(by_kind["unevaluated"]) == 1
        assert len(by_kind["auth"]) == 14
        # every door named in a disposition exists in the DOORS registry
        for row, disp in POLICY_CENSUS.items():
            if disp.startswith(("door:", "door-read:")):
                assert disp.split(":", 1)[1] in DOORS, row
            if disp.startswith("trigger-only:"):
                assert disp.split(":", 1)[1] in TRIGGER_DEFINERS, row


class TestMaintenancePolicyWitnesses:
    """Reads through runtime doors and isolated probes disclose their scope."""

    def test_granted_maintenance_commands_have_an_explicit_coverage_status(
        self, target
    ):
        affected = {
            name: (table, command, roles, disposition)
            for (name, table, command, roles), disposition in POLICY_CENSUS.items()
            if name in MAINTENANCE_COMMAND_COVERAGE
        }
        assert set(affected) == set(MAINTENANCE_COMMAND_COVERAGE)
        for name, (exercised, unevaluated) in MAINTENANCE_COMMAND_COVERAGE.items():
            table, command, roles, disposition = affected[name]
            assert roles == ("svc_maintenance",)
            granted = {
                row[0]
                for row in _exec(
                    target["owner_stream"],
                    "SELECT privilege FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) privilege WHERE has_table_privilege('svc_maintenance', %s, privilege)",
                    params=(f"public.{table}",),
                    fetch=True,
                )
            }
            if command != "ALL":
                granted &= {command}
            assert exercised.isdisjoint(unevaluated), name
            assert exercised | unevaluated == granted, (name, granted)
            assert (disposition == "unevaluated") is (not exercised), name
        retained = {
            row[0]
            for row, disposition in POLICY_CENSUS.items()
            if disposition == "door:fn_retention_batch"
        }
        assert retained == {"p_maint_rate"}

    def test_audit_select_runs_through_the_activation_door(self, target):
        before = _exec(target["worker"], DOORS["fn_activation_funnel"][1], fetch=True)
        assert before[-1][0] == 5 and before[-1][2] == 0
        connection = psycopg2.connect(target["owner_stream"])
        audit_id = None
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO audit_events (workspace_id, entity_kind, entity_id, from_state, to_state, actor_kind) VALUES (%s, 'post_intent', %s, 'awaiting_approval', 'approved', 'system') RETURNING id",
                    (str(target["a"]["ws"]), str(target["a"]["intent"])),
                )
                audit_id = cursor.fetchone()[0]
            connection.commit()
            after = _exec(
                target["worker"], DOORS["fn_activation_funnel"][1], fetch=True
            )
            assert after[-1][2] == before[-1][2] + 1
        finally:
            # Remove only this probe's sentinel as the seeding owner; this
            # cleanup does not claim to exercise the maintenance DELETE policy.
            try:
                connection.rollback()
                if audit_id is not None:
                    with connection, connection.cursor() as cursor:
                        cursor.execute(
                            "DELETE FROM audit_events WHERE id=%s", (audit_id,)
                        )
            finally:
                connection.close()

    def test_cap_select_runs_through_the_posting_attempts_door(self, target):
        expected = _exec(
            target["owner_stream"],
            "SELECT coalesce(sum(count),0), count(*) FROM daily_post_counts",
            fetch=True,
        )
        assert expected[0][0] > 0 and expected[0][1] > 0
        assert (
            _exec(target["ingress"], DOORS["fn_health_publish_attempts"][1], fetch=True)
            == expected
        )

    @pytest.mark.parametrize("login", LOGINS)
    def test_outbox_select_runs_through_the_pending_door(self, target, login):
        expected = _scalar(
            target["owner_stream"],
            "SELECT count(*) FROM channel_outbox WHERE state='pending'",
        )
        assert expected > 0
        assert (
            _scalar(_login_dsn(target, login), DOORS["fn_health_outbox_pending"][1])
            == expected
        )

    def test_maintenance_probes_read_both_tenants_and_update_jobs_without_owner_bypass(
        self, target
    ):
        before = _exec(
            target["owner_stream"],
            "SELECT id, updated_at FROM jobs ORDER BY id",
            fetch=True,
        )
        connection = psycopg2.connect(target["owner_stream"])
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE svc_maintenance")
                cursor.execute(
                    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
                )
                assert cursor.fetchone() == ("svc_maintenance", False, False)
                for table in ("jobs", "provider_operations"):
                    cursor.execute(
                        "SELECT relowner=current_user::regrole FROM pg_class WHERE oid=%s::regclass",
                        (f"public.{table}",),
                    )
                    assert cursor.fetchone() == (False,)
                    cursor.execute(
                        f"SELECT DISTINCT workspace_id FROM public.{table} WHERE workspace_id=ANY(%s::uuid[])",
                        ([str(target["a"]["ws"]), str(target["b"]["ws"])],),
                    )
                    assert {str(row[0]) for row in cursor.fetchall()} == {
                        str(target["a"]["ws"]),
                        str(target["b"]["ws"]),
                    }
                cursor.execute(
                    "UPDATE jobs SET locked_by=locked_by WHERE workspace_id=%s RETURNING id",
                    (str(target["a"]["ws"]),),
                )
                assert cursor.fetchall(), "maintenance UPDATE must touch a seeded job"
        finally:
            connection.rollback()
            connection.close()
        assert (
            _exec(
                target["owner_stream"],
                "SELECT id, updated_at FROM jobs ORDER BY id",
                fetch=True,
            )
            == before
        )


class TestAbsentContextAndConnectionReuse:
    """The real schema's absent-context shape is quiet (empty set) — asserted
    with its paired positive — and therefore the session-`SET` reuse leak the
    probe module proved reproduces here, on the production schema."""

    def test_unset_guc_is_empty_not_error_with_paired_positive(self, target):
        assert _scalar(target["worker"], "SELECT count(*) FROM media_items") == 0
        assert (
            _scalar(
                target["worker"],
                "SELECT count(*) FROM media_items",
                tenant=target["a"]["ws"],
            )
            >= 1
        )

    def test_session_set_leaks_on_the_real_schema_too(self, target):
        conn = psycopg2.connect(target["worker"])
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute("SET app.tenant_id = %s", (str(target["a"]["ws"]),))
                cur.execute("SELECT count(*) FROM media_items")
                assert cur.fetchone()[0] >= 1
            with conn.cursor() as cur:  # the next request; sets nothing
                cur.execute("SELECT count(*) FROM media_items")
                assert cur.fetchone()[0] >= 1, (
                    "expected the session GUC to persist across requests on a"
                    " reused connection — if empty, the GUC lifetime changed"
                )
        finally:
            conn.close()


class TestDoorsAreExercisedAndExclusive:
    """system-role policies are exercised only through their doors. Armed
    doors move rows and assert the counts; the zero-world sweeps assert their
    exact empty shape (disclosed as evaluated-not-effect-driven)."""

    def test_fn_claim_job_claims_and_fn_extend_leases_extends(self, target):
        claimed = _exec(target["worker"], DOORS["fn_claim_job"][1], fetch=True)
        assert claimed, "expected the seeded ready job to be claimable"
        job_id = claimed[0][0]
        lease_token = _scalar(
            target["owner_stream"],
            "SELECT lease_token FROM jobs WHERE id = %s",
            params=(str(job_id),),
        )
        assert lease_token is not None, "a claimed job must carry its lease"
        extended = _scalar(
            target["worker"],
            "SELECT fn_extend_leases(ARRAY[%s]::uuid[], interval '2 minutes')",
            params=(str(lease_token),),
        )
        assert extended == 1

    def test_fn_claim_job_skips_quarantined_serialization_keys(self, target):
        """The quarantine exclusion, driven: a ready job whose key is
        quarantined is not served."""
        q_key = f"ig:quarantined-{WS_A_NAME}"
        _exec(
            target["owner_stream"],
            "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
            " payload, max_attempts) VALUES (%s, 'publish_pipeline',"
            " 'interactive', %s, '{\"v\": 1}', 3)",
            params=(str(target["a"]["ws"]), q_key),
        )
        for _ in range(4):  # drain every claimable interactive job
            if not _exec(target["worker"], DOORS["fn_claim_job"][1], fetch=True):
                break
        held = _scalar(
            target["owner_stream"],
            "SELECT count(*) FROM jobs WHERE serialization_key = %s"
            " AND state = 'ready'",
            params=(q_key,),
        )
        assert held == 1, "the quarantined-key job must never be claimed"

    def test_fn_clock_tick_enqueues_for_the_armed_world(self, target):
        row = _exec(target["worker"], DOORS["fn_clock_tick"][1], fetch=True)
        assert len(row) == 1
        assert sum(row[0]) >= 1, (
            f"an armed world (due slot + recurring singleton) must make the"
            f" tick do observable work; got {row[0]}"
        )
        plan_jobs = _scalar(
            target["owner_stream"],
            "SELECT count(*) FROM jobs WHERE kind IN ('plan_slot', 'reap_expired')",
        )
        assert plan_jobs >= 2, "the tick's enqueues must be visible in jobs"

    def test_fn_retention_batch_reaps_only_aged_rate_counters(self, target):
        jobs_before = _exec(
            target["owner_stream"],
            "SELECT id, state, updated_at FROM jobs WHERE serialization_key LIKE 'old:%'",
            fetch=True,
        )
        assert len(jobs_before) == 1
        _exec(
            target["owner_stream"],
            "INSERT INTO rate_counters (scope, key, window_start, count) VALUES"
            " ('ws_admission', 'retention-probe-old', now() - interval '365 days', 1),"
            " ('ws_admission', 'retention-probe-recent', now(), 1)",
        )
        reaped = _exec(target["worker"], DOORS["fn_retention_batch"][1], fetch=True)
        assert reaped == [(1,)]
        assert _exec(
            target["owner_stream"],
            "SELECT key FROM rate_counters WHERE scope = 'ws_admission' AND key LIKE 'retention-probe-%'",
            fetch=True,
        ) == [("retention-probe-recent",)]
        assert (
            _exec(
                target["owner_stream"],
                "SELECT id, state, updated_at FROM jobs WHERE serialization_key LIKE 'old:%'",
                fetch=True,
            )
            == jobs_before
        )

    def test_fn_reconciler_sweep_finds_nothing_ambiguous_here(self, target):
        """Nothing in this world is ambiguous, asserted as the EXACT empty
        return (the door returns due rows; fetchall can never be None so
        is-not-None would assert nothing). Its effect path belongs to the
        intent-lifecycle world of `test_l3_permit_rail.py`."""
        assert (
            _exec(target["worker"], DOORS["fn_reconciler_sweep"][1], fetch=True) == []
        )

    def test_fn_reaper_sweep_expires_the_overdue_intents(self, target):
        """The reaper IS armed by this world: both seeded intents sit at
        their slot with no activity, so the expiry leg moves exactly those
        two — asserted by count AND by the observable state change."""
        reaped = _exec(target["worker"], DOORS["fn_reaper_sweep"][1], fetch=True)
        assert reaped == [(2,)], f"expected the two overdue intents, got {reaped}"
        expired = _scalar(
            target["owner_stream"],
            "SELECT count(*) FROM post_intents WHERE state = 'expired'",
        )
        assert expired == 2, "the reaper's count must be visible as intent state"

    def test_fn_offboard_finalize_refuses_by_name(self, target):
        """Message-match is deliberate here (the module otherwise asserts
        SQLSTATEs): RaiseException alone cannot say WHICH guard fired, and
        the guard's identity is the assertion."""
        with pytest.raises(psycopg2.errors.RaiseException, match="not finalizable"):
            _exec(
                target["worker"],
                "SELECT fn_offboard_finalize(%s, interval '0 days')",
                params=(str(target["a"]["ws"]),),
                fetch=True,
            )

    def test_fn_invitation_accept_admits_a_member_as_ingress(self, target):
        new_user = _scalar(
            target["owner_stream"], "INSERT INTO users DEFAULT VALUES RETURNING id"
        )
        row = _exec(
            target["ingress"],
            "SELECT * FROM fn_invitation_accept(%s, %s, 'telegram', %s, %s, 'web')",
            params=(
                target["b"]["invite_hash"],
                str(new_user),
                f"proof:{new_user}",
                4242421,
            ),
            fetch=True,
        )
        assert len(row) == 1 and str(row[0][0]) == str(target["b"]["ws"])
        member = _scalar(
            target["owner_stream"],
            "SELECT count(*) FROM workspace_members WHERE workspace_id = %s"
            " AND user_id = %s",
            params=(str(target["b"]["ws"]), str(new_user)),
        )
        assert member == 1, "the accepted invitation must have admitted the member"

    def test_fn_memberships_for_caller_answers_for_the_claimed_caller_only(
        self, target
    ):
        """The tenth door, driven as ingress: tenant A's seeded owner claims
        itself and reads exactly A — B's membership is not in the answer —
        and a session that claimed nothing reads nothing, the fail-closed
        half the body's NULLIF on the unset GUC exists for."""
        conn = psycopg2.connect(target["ingress"])
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute("SET app.actor_user_id = %s", (str(target["a"]["user"]),))
                cur.execute(DOORS["fn_memberships_for_caller"][1])
                listed = [str(r[0]) for r in cur.fetchall()]
        finally:
            conn.close()
        assert listed == [str(target["a"]["ws"])], listed
        unclaimed = _exec(
            target["ingress"], DOORS["fn_memberships_for_caller"][1], fetch=True
        )
        assert unclaimed == [], "an unclaimed session must read nothing"

    def test_the_membership_doors_name_pg_temp_last_on_their_path(self, target):
        """Both membership doors run under `search_path = pg_catalog,
        public, pg_temp` — the join door by workspace_membership removal checks' ALTER, the remove door by the
        SET clause its CREATE OR REPLACE restates (a replace without one would
        clear it). Read off `proconfig`, the setting each door runs under."""
        rows = _exec(
            target["owner_stream"],
            "SELECT p.proname, p.proconfig FROM pg_proc p"
            " JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'public'"
            " AND p.proname IN ('fn_group_member_seen', 'fn_member_remove')",
            fetch=True,
        )
        pinned = ["search_path=pg_catalog, public, pg_temp"]
        assert dict(rows) == {
            "fn_group_member_seen": pinned,
            "fn_member_remove": pinned,
        }

    @pytest.mark.parametrize("door", sorted(DOORS))
    def test_each_door_is_denied_to_the_other_login(self, target, door):
        """EXECUTE is per-signature, so the denial calls the real signature —
        a bare door() would 42883 and prove nothing (and does, if mistyped:
        UndefinedFunction is not InsufficientPrivilege)."""
        permitted, call = DOORS[door]
        allowed = {permitted} if isinstance(permitted, str) else set(permitted)
        others = {"svc_ingress", "svc_worker"} - allowed
        # fleet health functions' three backpressure doors are granted to BOTH logins — the one
        # shape with no other login to deny; their denial to PUBLIC is the
        # catalog test's (grantees == exactly the permitted set).
        assert others or door.startswith("fn_health_"), door
        for login in others:
            other = target["ingress" if login == "svc_ingress" else "worker"]
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                _exec(other, call)

    def test_each_enrollment_signature_has_its_own_execute_grant(self, target):
        """The name census alone can miss the loss of one overload's grant."""
        rows = _exec(
            target["owner_stream"],
            "SELECT p.oid::regprocedure::text, r.rolname, "
            "       ARRAY(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE g.rolname END"
            "               FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a"
            "               LEFT JOIN pg_roles g ON g.oid = a.grantee"
            "              WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> p.proowner"
            "              ORDER BY 1)"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " JOIN pg_roles r ON r.oid = p.proowner"
            " WHERE n.nspname = 'public' AND p.prosecdef"
            "   AND p.proname IN ('fn_signup_admit', 'fn_enrollment_view', 'fn_enrollment_change')",
            fetch=True,
        )
        assert {signature: (owner, grants) for signature, owner, grants in rows} == {
            "fn_signup_admit(text)": ("svc_membership", ["svc_ingress"]),
            "fn_signup_admit(text,boolean,integer)": (
                "svc_membership",
                ["svc_ingress"],
            ),
            "fn_enrollment_view()": ("svc_membership", ["svc_ingress"]),
            "fn_enrollment_change(uuid,text,uuid,integer,text,text,text,integer,timestamp with time zone)": (
                "svc_membership",
                ["svc_ingress"],
            ),
        }
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            _scalar(
                target["worker"],
                "SELECT fn_signup_admit('managed-check@example.test'::text, true, 1::integer)",
            )

    def test_enrollment_can_read_and_record_a_pause_as_ingress(self, target):
        conn = psycopg2.connect(target["ingress"])
        try:
            with conn.cursor() as cur:
                cur.execute(DOORS["fn_enrollment_view"][1])
                before = cur.fetchone()[0]
                assert (before["mode"], before["revision"]) == ("compatibility", 1)
                cur.execute(DOORS["fn_enrollment_change"][1])
                paused = cur.fetchone()[0]
                assert (paused["mode"], paused["revision"]) == ("paused", 2)
                cur.execute(DOORS["fn_enrollment_change"][1])
                assert cur.fetchone()[0] == paused
                cur.execute(
                    "SELECT fn_signup_admit('managed-check@example.test'::text, true, 2::integer)"
                )
                assert cur.fetchone()[0] == "enrollment_paused"
        finally:
            conn.rollback()
            conn.close()

    def test_the_catalog_agrees_on_every_door_and_its_grants(self, target):
        rows = _exec(
            target["owner_stream"],
            "SELECT p.proname, r.rolname FROM pg_proc p"
            " JOIN pg_namespace n ON n.oid = p.pronamespace"
            " JOIN pg_roles r ON r.oid = p.proowner"
            " WHERE n.nspname = 'public' AND p.prosecdef",
            fetch=True,
        )
        catalog = {r[0] for r in rows}
        owner_of = {r[0]: r[1] for r in rows}
        # Every definer is a door or a trigger's, never both: the two censuses
        # together are the catalog, exactly.
        assert not set(DOORS) & set(TRIGGER_DEFINERS)
        census = set(DOORS) | set(TRIGGER_DEFINERS)
        assert catalog == census, (
            f"SECURITY DEFINER census drift: only-in-catalog="
            f"{sorted(catalog - census)},"
            f" only-in-module={sorted(census - catalog)}"
        )
        for door, (permitted, _call) in DOORS.items():
            grants = _exec(
                target["owner_stream"],
                "SELECT grantee FROM information_schema.routine_privileges"
                " WHERE routine_schema = 'public' AND routine_name = %s"
                " AND privilege_type = 'EXECUTE'",
                params=(door,),
                fetch=True,
            )
            # subtract only THIS door's owner (its implicit EXECUTE row) —
            # a blanket four-role subtraction would hide a stray grant to a
            # different door-owner role.
            grantees = {g[0] for g in grants} - {owner_of[door]}
            allowed = {permitted} if isinstance(permitted, str) else set(permitted)
            assert grantees == allowed, (
                f"{door}: EXECUTE grantees {sorted(grantees)},"
                f" expected exactly {sorted(allowed)}"
            )

    @pytest.mark.parametrize("function", sorted(TRIGGER_DEFINERS))
    def test_each_trigger_definer_is_bound_and_no_login_may_call_it(
        self, target, function
    ):
        """A trigger's definer, held to its own terms rather than a door's: its
        owner, `trigger` returned and no argument taken, VOLATILE (it writes),
        the pinned path, an enabled trigger on its table that runs it, and
        EXECUTE held by the owner alone. A NULL ACL would be PostgreSQL's
        default, which lets PUBLIC execute; a grant to a login would make it a
        door."""
        owner, tables = TRIGGER_DEFINERS[function]
        rows = _exec(
            target["owner_stream"],
            "SELECT r.rolname, format_type(p.prorettype, NULL), p.pronargs,"
            "       p.provolatile, p.proconfig, p.proacl IS NULL,"
            "       ARRAY(SELECT COALESCE(g.rolname, 'PUBLIC')"
            "               FROM aclexplode(p.proacl) a"
            "               LEFT JOIN pg_roles g ON g.oid = a.grantee"
            "              WHERE a.privilege_type = 'EXECUTE' ORDER BY 1),"
            "       ARRAY(SELECT c.relname::text FROM pg_trigger t"
            "               JOIN pg_class c ON c.oid = t.tgrelid"
            "              WHERE t.tgfoid = p.oid AND NOT t.tgisinternal"
            "                AND t.tgenabled = 'O' ORDER BY 1)"
            "  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            "  JOIN pg_roles r ON r.oid = p.proowner"
            " WHERE n.nspname = 'public' AND p.proname = %s AND p.prosecdef",
            params=(function,),
            fetch=True,
        )
        assert rows == [
            (
                owner,
                "trigger",
                0,
                "v",
                ["search_path=pg_catalog, public, pg_temp"],
                False,
                [owner],
                sorted(tables),
            )
        ], rows
        for login in LOGINS:
            assert (
                _scalar(
                    target["owner_stream"],
                    "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                    params=(login, f"{function}()"),
                )
                is False
            ), login

    def test_every_definer_function_pins_its_search_path_with_pg_temp_last(
        self, target
    ):
        """The census of `public`'s SECURITY DEFINER functions (SECURITY DEFINER search_path): each one
        pins `search_path = pg_catalog, public, pg_temp`, with pg_temp named
        and last, as PostgreSQL's guidance for definer functions asks. A door
        added later carries the path in its own CREATE, or this names it."""
        rows = _exec(
            target["owner_stream"],
            "SELECT p.oid::regprocedure::text, p.proconfig"
            "  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'public' AND p.prosecdef"
            "   AND NOT EXISTS (SELECT 1 FROM pg_depend d"
            "                    WHERE d.classid = 'pg_proc'::regclass"
            "                      AND d.objid = p.oid AND d.deptype = 'e')",
            fetch=True,
        )
        assert len(rows) >= len(DOORS), "the census must reach every registered door"
        pinned = "search_path=pg_catalog, public, pg_temp"
        stray = sorted(fn for fn, config in rows if pinned not in (config or []))
        assert stray == [], f"definer functions without {pinned!r}: {stray}"


class TestDirectPathsAreShut:
    """Only tenant-owned past-posts observations and assets may be deleted directly.
    Census every runtime grant; the live past-posts gate proves its RLS boundary.
    All other deletions require their narrow doors.
    """

    def test_only_past_posts_catalog_rows_have_runtime_delete(self, target):
        rows = _exec(
            target["owner_stream"],
            "SELECT grantee, table_name FROM information_schema.role_table_grants"
            " WHERE grantee IN %s AND privilege_type = 'DELETE'"
            " AND table_schema = 'public'",
            params=(tuple(LOGINS),),
            fetch=True,
        )
        assert set(rows) == {
            (role, table)
            for role in ("svc_ingress", "svc_worker")
            for table in ("instagram_media_index", "instagram_media_assets")
        }

    @pytest.mark.parametrize("table", ["audit_events", "jobs", "media_items"])
    def test_direct_delete_is_denied_live(self, target, table):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            _exec(
                target["worker"],
                f"DELETE FROM {table} WHERE workspace_id = %s",
                params=(str(target["a"]["ws"]),),
                tenant=target["a"]["ws"],
            )

    def test_the_removal_record_is_the_membership_doors_alone(self, target):
        """No login holds a grant on `workspace_member_removals`, so
        only the svc_membership doors read or write it. Each login's denial is
        live and paired with its own read of `workspace_members` under the same
        claim, beside the records it is denied (one per tenant, seeded by the
        owner); the grant catalog names svc_membership alone."""
        assert (
            _scalar(
                target["owner_stream"], "SELECT count(*) FROM workspace_member_removals"
            )
            >= 2
        )
        for login in LOGINS:
            dsn = _login_dsn(target, login)
            assert (
                _scalar(
                    dsn,
                    "SELECT count(*) FROM workspace_members",
                    tenant=target["a"]["ws"],
                )
                >= 1
            ), f"{login}: the positive control read no membership"
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                _exec(
                    dsn,
                    "SELECT count(*) FROM workspace_member_removals",
                    tenant=target["a"]["ws"],
                )
        grants = _exec(
            target["owner_stream"],
            "SELECT r.rolname, a.privilege_type"
            "  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,"
            "       aclexplode(c.relacl) a JOIN pg_roles r ON r.oid = a.grantee"
            " WHERE n.nspname = 'public' AND c.relname = 'workspace_member_removals'"
            "   AND a.grantee <> c.relowner",
            fetch=True,
        )
        assert sorted(grants) == [
            ("svc_membership", "INSERT"),
            ("svc_membership", "SELECT"),
            ("svc_membership", "UPDATE"),
        ]

    def test_set_role_fails_for_every_service_role(self, target, owner_actor):
        for role in sorted(set(SERVICE_ROLES) - {"svc_worker"}):
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                _exec(target["worker"], f'SET ROLE "{role}"')
        version = int(_scalar(target["owner_stream"], "SHOW server_version_num"))
        options = ", m.inherit_option, m.set_option" if version >= 160000 else ""
        rows = _exec(
            target["owner_stream"],
            "SELECT r.rolname, g.rolname, m.admin_option"
            + options
            + " FROM pg_auth_members m"
            " JOIN pg_roles r ON r.oid = m.roleid"
            " JOIN pg_roles g ON g.oid = m.member"
            " WHERE r.rolname LIKE 'svc_%' OR g.rolname LIKE 'svc_%'",
            fetch=True,
        )
        creator_grants = {
            row
            for row in rows
            if version >= 160000
            and row[1] == owner_actor
            and row[2:] == (True, False, False)
        }
        if version >= 160000:
            assert {row[0] for row in creator_grants} == set(SERVICE_ROLES)
        # PostgreSQL's creator grants carry administration without inheritance
        # or SET ROLE. The schema's memberships provide the operational access.
        memberships = {(row[0], row[1]) for row in rows if row not in creator_grants}
        assert memberships == {(r, "svc_migration") for r in NOLOGIN_ROLES} | {
            ("svc_migration", owner_actor)
        }, f"unexpected service-role memberships: {sorted(memberships)}"


class TestAuthPlaneMaintenanceOnlyThroughTheSweep:
    """Auth-plane maintenance succeeds only through fn_auth_plane_sweep —
    direct DELETE fails as every login, and the sweep's bounds are proven on
    BOTH sides: the expired row goes, the live row on the SAME table stays."""

    def test_direct_delete_denied_to_both_logins(self, target):
        for table in ("session_tokens", "oauth_states", "service_tokens"):
            for login in LOGINS:
                with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                    _exec(_login_dsn(target, login), f"DELETE FROM {table}")

    def test_the_sweep_reaps_expired_only_and_never_service_tokens(self, target):
        user = target["a"]["user"]
        _exec(
            target["ingress"],
            "INSERT INTO session_tokens (token_hash, user_id, expires_at)"
            " VALUES ('f4-expired', %s, now() - interval '2 days'),"
            "        ('f4-live', %s, now() + interval '2 days')",
            params=(str(user), str(user)),
        )
        # `ck_service_token_subject`: a token has exactly one subject — this one is the user's.
        _exec(
            target["ingress"],
            "INSERT INTO service_tokens (name, token_hash, role, user_id)"
            " VALUES ('f4-survivor', 'f4-service-survivor', 'readonly', %s)",
            params=(str(user),),
        )
        _exec(target["worker"], DOORS["fn_auth_plane_sweep"][1], fetch=True)
        remaining = _exec(
            target["owner_stream"],
            "SELECT token_hash FROM session_tokens"
            " WHERE token_hash IN ('f4-expired', 'f4-live')",
            fetch=True,
        )
        assert remaining == [("f4-live",)], (
            f"the sweep must reap exactly the expired session, got {remaining}"
            " — the same-table survivor is the overreach control"
        )
        assert (
            _scalar(
                target["owner_stream"],
                "SELECT count(*) FROM service_tokens"
                " WHERE token_hash = 'f4-service-survivor'",
            )
            == 1
        ), "service_tokens sits outside the sweep by design (060's asymmetry)"


_READ_TABLES = (
    "owner_read_people",
    "owner_read_connections",
    "owner_read_calls",
    "owner_read_issued",
    "owner_read_exchanges",
    "owner_read_refreshes",
    "owner_read_retirements",
    "owner_changes",
)
_ADD_PERSON = "INSERT INTO owner_read_people(user_id) VALUES (%s)"
_ADD_CONNECTION = (
    "INSERT INTO owner_read_connections"
    " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes)"
    " VALUES (%s,%s,%s,0,'fixture','mcp','https://fixture.invalid/mcp',"
    " ARRAY['workspace:status']) RETURNING id"
)
_ADD_CALL = (
    "INSERT INTO owner_read_calls"
    " (connection_id,user_id,workspace_id,generation,operation,version,outcome)"
    " VALUES (%s,%s,%s,1,'workspace_status',1,'ok')"
)
_ADD_CHANGE = (
    "INSERT INTO owner_changes"
    " (connection_id,user_id,workspace_id,generation,operation,params,proposal,confirmation,expires_at)"
    " VALUES (%s,%s,%s,1,'preview_settings','{}','{}','browser',now()+interval '5 minutes')"
)
_RESERVE = "INSERT INTO owner_read_issued(digest) VALUES (%s)"
_ROUTE = "SELECT * FROM fn_owner_read_route(%s,%s,%s)"
_ADD_EXCHANGE = (
    "INSERT INTO owner_read_exchanges"
    " (connection_id,user_id,workspace_id,issuer,redirect_uri,state_hash,code_challenge)"
    " VALUES (%s,%s,%s,'https://fixture.invalid','https://client.invalid/callback',"
    " %s,repeat('A',43))"
)
_DECIDE = (
    "UPDATE owner_read_exchanges SET decided_at=now(), code_hash=%s,"
    " code_until=now()+interval '5 minutes' WHERE connection_id=%s"
)
_ADD_REFRESH = (
    "INSERT INTO owner_read_refreshes"
    " (connection_id,user_id,workspace_id,digest,generation,expires_at)"
    " VALUES (%s,%s,%s,%s,%s,now()+interval '1 day')"
)
_EXCHANGE_ROUTE = "SELECT * FROM fn_owner_read_exchange_route(%s,%s,%s,%s)"
_ADVANCE = "UPDATE owner_read_people SET epoch=epoch+1 WHERE user_id=%s"


def _random_digest():
    return sessions.token_hash(uuid.uuid4().hex)


@dataclass
class _ReadSession:
    user: str
    id: str
    token_hash: str
    pending: dict[str, str] = field(default_factory=dict)
    approved: dict[str, str] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    refreshes: dict[str, str] = field(default_factory=dict)


def _read_context(cur, actor=None, tenant=None):
    # None deliberately leaves the setting absent on a fresh connection.
    if actor is not None:
        cur.execute("SET LOCAL app.actor_user_id = %s", (actor,))
    if tenant is not None:
        cur.execute("SET LOCAL app.tenant_id = %s", (tenant,))


def _refused(
    cur,
    statement,
    params=(),
    *,
    error=psycopg2.errors.InsufficientPrivilege,
    match=None,
):
    cur.execute("SAVEPOINT refusal")
    with pytest.raises(error, match=match):
        cur.execute(statement, params)
    cur.execute("ROLLBACK TO SAVEPOINT refusal")
    cur.execute("RELEASE SAVEPOINT refusal")


def _seed_read_pair(cur, member, ws):
    _read_context(cur, member.user, ws)
    params = (member.user, ws, member.id)
    cur.execute(_ADD_CONNECTION, params)
    pending = member.pending[ws] = cur.fetchone()[0]
    cur.execute(_ADD_CONNECTION, params)
    ref = member.approved[ws] = cur.fetchone()[0]
    for connection in (pending, ref):
        cur.execute(
            _ADD_EXCHANGE,
            (connection, member.user, ws, _random_digest()),
        )
    cur.execute(_DECIDE, (_random_digest(), ref))
    cur.execute(
        "UPDATE owner_read_exchanges SET consumed_at=now() WHERE connection_id=%s",
        (ref,),
    )
    assert cur.rowcount == 1
    digest = member.digests[ws] = _random_digest()
    cur.execute(_RESERVE, (digest,))
    cur.execute(
        "UPDATE owner_read_connections SET generation=1, approved_at=now(),"
        " expires_at=now()+interval '1 day', access_until=now()+interval '5 minutes',"
        " access_hash=%s WHERE id=%s",
        (digest, ref),
    )
    assert cur.rowcount == 1
    refresh = member.refreshes[ws] = _random_digest()
    cur.execute(_ADD_REFRESH, (ref, member.user, ws, refresh, 1))
    cur.execute(_ADD_CALL, (ref, member.user, ws))
    cur.execute("SET LOCAL app.owner_connection_id = %s", (ref,))
    cur.execute(_ADD_CHANGE, (ref, member.user, ws))
    cur.execute("SET LOCAL app.owner_connection_id = ''")


def _prune(cur):
    cur.execute("SET LOCAL ROLE svc_maintenance")
    cur.execute("SET LOCAL statement_timeout='10s'")
    cur.execute(DOORS["fn_owner_read_prune"][1])
    count = cur.fetchone()[0]
    cur.execute("RESET ROLE")
    return count


class TestOwnerReadPolicies:
    """Two ordinary members of both workspaces, one with a second session.

    Every session has a pending and an approved connection in each workspace.
    Only the members, memberships and sessions need owner seeding. The real
    ingress login creates selections, exchanges, refreshes and receipts.
    """

    @pytest.fixture
    def populated(self):
        return True

    @pytest.fixture
    def members(self, target, populated):
        workspaces = (target["a"]["ws"], target["b"]["ws"])
        with txn(target["owner_stream"]) as owner, owner.cursor() as cur:
            cur.execute("SET LOCAL app.actor_kind = 'migration'")
            cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id")
            user = cur.fetchone()[0]
            cur.execute("INSERT INTO users DEFAULT VALUES RETURNING id")
            other = cur.fetchone()[0]
            for ws in workspaces:
                cur.execute(
                    "INSERT INTO workspace_members(workspace_id,user_id,role)"
                    " VALUES (%s,%s,'member'),(%s,%s,'member')",
                    (ws, user, ws, other),
                )
            members = []
            for uid in (user, user, other):
                digest = sessions.session_hash(uuid.uuid4().hex)
                cur.execute(
                    "INSERT INTO session_tokens(user_id,token_hash,expires_at)"
                    " VALUES (%s,%s,now()+interval '1 day') RETURNING id",
                    (uid, digest),
                )
                members.append(_ReadSession(uid, cur.fetchone()[0], digest))
            owner.commit()
            try:
                if populated:
                    self._connect(target, members, workspaces)
                yield members
            finally:
                # Leave the module's other tests and empty-storage cases independent.
                cur.execute("SET LOCAL app.actor_kind = 'migration'")
                cur.execute("DELETE FROM users WHERE id IN (%s,%s)", (user, other))
                cur.execute(
                    "DELETE FROM owner_read_issued WHERE digest = ANY(%s)",
                    ([d for member in members for d in member.digests.values()],),
                )
                owner.commit()

    def _connect(self, target, members, workspaces):
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
            )
            assert cur.fetchone() == (False, False)
            for table in _READ_TABLES:
                cur.execute("SELECT row_security_active(%s)", (table,))
                assert cur.fetchone() == (True,)
            for user in {m.user for m in members}:
                _read_context(cur, user)
                cur.execute(_ADD_PERSON, (user,))
            for member in members:
                for ws in workspaces:
                    _seed_read_pair(cur, member, ws)
            conn.commit()

    def test_actor_and_tenant_visibility_and_writes(self, target, members):
        actor, sibling, peer = members
        ws, other = target["a"]["ws"], target["b"]["ws"]
        # Each negative changes just one axis. A different member or workspace
        # has valid rows of its own, so count only the intended subject's rows.
        for user, tenant in (
            (actor.user, ws),
            (None, ws),
            ("", ws),
            (peer.user, ws),
            (actor.user, None),
            (actor.user, ""),
            (actor.user, other),
        ):
            with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
                _read_context(cur, user, tenant)
                own = user == actor.user
                bound = own and tenant == ws
                cur.execute("SELECT user_id FROM owner_read_people")
                assert cur.fetchall() == ([(user,)] if user else [])
                cur.execute(_ADVANCE, (actor.user,))
                assert cur.rowcount == int(own)
                cur.execute(
                    "SELECT user_id,epoch,operation_id FROM owner_read_retirements"
                )
                assert cur.fetchall() == ([(actor.user, 0, None)] if own else [])
                if not own:
                    _refused(
                        cur, _ADD_PERSON, (actor.user,), match="row-level security"
                    )
                for table, key, expected in (
                    ("owner_read_connections", "id", 4),
                    ("owner_read_calls", "connection_id", 2),
                    ("owner_read_exchanges", "connection_id", 4),
                    ("owner_read_refreshes", "connection_id", 2),
                ):
                    cur.execute(
                        f"SELECT {key} FROM {table} WHERE user_id=%s AND workspace_id=%s",
                        (actor.user, ws),
                    )
                    visible = cur.fetchall()
                    assert len(visible) == (expected if bound else 0)
                    if bound:
                        for member in (actor, sibling):
                            assert (member.approved[ws],) in visible
                cur.execute(
                    "UPDATE owner_read_connections SET last_read_at=now()"
                    " WHERE user_id=%s AND workspace_id=%s",
                    (actor.user, ws),
                )
                assert cur.rowcount == (4 if bound else 0)
                cur.execute(_DECIDE, (_random_digest(), actor.pending[ws]))
                assert cur.rowcount == int(bound)
                cur.execute(
                    "UPDATE owner_read_refreshes SET used_at=now() WHERE digest=%s",
                    (actor.refreshes[ws],),
                )
                assert cur.rowcount == int(bound)
                if not bound:
                    subject = (actor.pending[ws], actor.user, ws)
                    _refused(
                        cur,
                        _ADD_EXCHANGE,
                        (*subject, _random_digest()),
                        match="row-level security",
                    )
                    _refused(
                        cur,
                        _ADD_REFRESH,
                        (*subject, _random_digest(), 1),
                        match="row-level security",
                    )
                    _refused(
                        cur,
                        _ADD_CONNECTION,
                        (actor.user, ws, actor.id),
                        match="row-level security",
                    )
                    _refused(
                        cur,
                        _ADD_CALL,
                        (actor.approved[ws], actor.user, ws),
                        match="row-level security",
                    )

    def test_only_one_decision_on_the_exact_subject(self, target, members):
        actor, sibling, peer = members
        ws = target["a"]["ws"]
        ref = actor.approved[ws]
        for user, tenant, connection in (
            (actor.user, ws, ""),
            (actor.user, ws, sibling.approved[ws]),
            (actor.user, target["b"]["ws"], ref),
            (peer.user, ws, ref),
            (actor.user, ws, ref),
        ):
            with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
                _read_context(cur, user, tenant)
                cur.execute("SET LOCAL app.owner_connection_id = %s", (connection,))
                bound = user == actor.user and tenant == ws and connection == ref
                cur.execute(
                    "SELECT state FROM owner_changes WHERE connection_id=%s", (ref,)
                )
                assert cur.fetchall() == ([("pending",)] if bound else [])
                if not bound:
                    _refused(
                        cur,
                        _ADD_CHANGE,
                        (ref, actor.user, ws),
                        match="row-level security",
                    )
                else:
                    _refused(cur, "UPDATE owner_changes SET proposal='{}'")
                    _refused(cur, "UPDATE owner_changes SET generation=2")
                    _refused(cur, "DELETE FROM owner_changes")
                    _refused(
                        cur,
                        "UPDATE owner_changes SET state='verified',decided_at=now(),decided_via='chat'",
                        error=psycopg2.errors.CheckViolation,
                    )
                cur.execute(
                    "UPDATE owner_changes SET state='declined',decided_at=now(),decided_via='browser'"
                    " WHERE connection_id=%s",
                    (ref,),
                )
                assert cur.rowcount == int(bound)
                cur.execute(
                    "UPDATE owner_changes SET state='verified' WHERE connection_id=%s",
                    (ref,),
                )
                assert cur.rowcount == 0

    def test_column_grants_and_receipt_subject(self, target, members):
        actor, _, peer = members
        ws, other = target["a"]["ws"], target["b"]["ws"]
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            _read_context(cur, actor.user, ws)
            for column in (
                "user_id",
                "workspace_id",
                "session_id",
                "epoch",
                "client_id",
                "audience",
                "resource",
                "workspace_ref",
                "pending_until",
            ):
                _refused(cur, f"UPDATE owner_read_connections SET {column}={column}")
            _refused(cur, "UPDATE owner_read_people SET user_id=user_id")
            _refused(cur, "UPDATE owner_read_calls SET outcome='changed'")
            for statement in (
                "SELECT digest FROM owner_read_issued",
                "UPDATE owner_read_issued SET digest=repeat('0',64)",
                "DELETE FROM owner_read_issued",
                "UPDATE owner_read_exchanges SET state_hash=state_hash",
                "UPDATE owner_read_exchanges SET redirect_uri=redirect_uri",
                "UPDATE owner_read_exchanges SET code_challenge=code_challenge",
                "UPDATE owner_read_refreshes SET digest=digest",
                "UPDATE owner_read_refreshes SET generation=generation+1",
                "UPDATE owner_read_refreshes SET expires_at=now()",
                "INSERT INTO owner_read_retirements DEFAULT VALUES",
                "UPDATE owner_read_retirements SET retired_at=now()",
                "DELETE FROM owner_read_retirements",
                "DELETE FROM owner_read_exchanges",
                "DELETE FROM owner_read_refreshes",
            ):
                _refused(cur, statement)
            # The receipt satisfies RLS. The composite FK must independently
            # reject a connection from the wrong actor or the wrong workspace.
            for ref in (peer.approved[ws], actor.approved[other]):
                _refused(
                    cur,
                    _ADD_CALL,
                    (ref, actor.user, ws),
                    error=psycopg2.errors.ForeignKeyViolation,
                )
            cur.execute(_ADD_CALL, (actor.approved[ws], actor.user, ws))
            assert cur.rowcount == 1
            # Fresh parent keys isolate the composite FK from duplicate-key errors.
            for member, tenant in ((peer, ws), (actor, other)):
                _read_context(cur, member.user, tenant)
                cur.execute(_ADD_CONNECTION, (member.user, tenant, member.id))
                subject = (cur.fetchone()[0], actor.user, ws, _random_digest())
                _read_context(cur, actor.user, ws)
                _refused(
                    cur,
                    _ADD_EXCHANGE,
                    subject,
                    error=psycopg2.errors.ForeignKeyViolation,
                )
                _refused(
                    cur,
                    _ADD_REFRESH,
                    (*subject, 1),
                    error=psycopg2.errors.ForeignKeyViolation,
                )
        with txn(target["worker"], "svc_worker") as conn, conn.cursor() as cur:
            _read_context(cur, actor.user, ws)
            for table in _READ_TABLES:
                _refused(cur, f"SELECT * FROM {table}")
                cur.execute(
                    "SELECT has_any_column_privilege(current_user, %s, 'SELECT,INSERT,UPDATE,REFERENCES')",
                    (table,),
                )
                assert cur.fetchone() == (False,)
            _refused(cur, _RESERVE, (sessions.token_hash(uuid.uuid4().hex),))

    def test_credential_lookup_only_routes_the_right_subject(self, target, members):
        actor, sibling, _ = members
        ws = target["a"]["ws"]
        ref, refresh = actor.approved[ws], actor.refreshes[ws]
        code, replacement = _random_digest(), _random_digest()
        resource = "https://fixture.invalid/mcp"
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            _read_context(cur, actor.user, ws)
            cur.execute(_DECIDE, (code, actor.pending[ws]))
            _refused(
                cur,
                _DECIDE,
                (code, sibling.pending[ws]),
                error=psycopg2.errors.UniqueViolation,
            )
            # An unused digest prevents a second live generation. Once used, it
            # must still route to this connection so reuse can revoke the family.
            next_generation = (ref, actor.user, ws, replacement, 2)
            _refused(
                cur,
                _ADD_REFRESH,
                next_generation,
                error=psycopg2.errors.UniqueViolation,
            )
            cur.execute(
                "UPDATE owner_read_refreshes SET used_at=now() WHERE digest=%s",
                (refresh,),
            )
            assert cur.rowcount == 1
            cur.execute(_ADD_REFRESH, next_generation)
            conn.commit()

        # Pre-tenant lookup has neither actor nor tenant context.
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            for kind, digest, connection in (
                ("code", code, actor.pending[ws]),
                ("refresh", refresh, ref),
                ("refresh", replacement, ref),
            ):
                cur.execute(_EXCHANGE_ROUTE, (kind, digest, "fixture", resource))
                assert [c.name for c in cur.description] == [
                    "id",
                    "user_id",
                    "workspace_id",
                    "session_id",
                ]
                assert cur.fetchall() == [(connection, actor.user, ws, actor.id)]
                for args in (
                    (
                        "refresh" if kind == "code" else "code",
                        digest,
                        "fixture",
                        resource,
                    ),
                    ("unknown", digest, "fixture", resource),
                    (kind, _random_digest(), "fixture", resource),
                    (kind, digest, "other", resource),
                    (kind, digest, "fixture", resource + "/other"),
                ):
                    cur.execute(_EXCHANGE_ROUTE, args)
                    assert cur.fetchall() == []
            _read_context(cur, actor.user, ws)
            cur.execute(
                "UPDATE owner_read_connections SET revoked_at=now() WHERE session_id=%s",
                (actor.id,),
            )
            assert cur.rowcount == 2
            for kind, digest in (
                ("code", code),
                ("refresh", refresh),
                ("refresh", replacement),
            ):
                cur.execute(_EXCHANGE_ROUTE, (kind, digest, "fixture", resource))
                assert cur.fetchall() == []

    def test_retirement_is_atomic_and_personal_across_workspaces(self, target, members):
        actor, _, peer = members
        stop_id = str(uuid.uuid4())
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            _read_context(cur, actor.user)
            cur.execute("SET LOCAL app.owner_stop_id=%s", (stop_id,))
            cur.execute(_ADVANCE, (actor.user,))
            assert cur.rowcount == 1
            conn.rollback()
            _read_context(cur, actor.user)
            cur.execute("SELECT epoch FROM owner_read_people")
            assert cur.fetchall() == [(0,)]
            cur.execute("SELECT * FROM owner_read_retirements")
            assert cur.fetchall() == []
            cur.execute("SET LOCAL app.owner_stop_id=%s", (stop_id,))
            for member in (actor, peer):
                _read_context(cur, member.user)
                cur.execute(_ADVANCE, (member.user,))
                assert cur.rowcount == 1
                _refused(
                    cur, _ADVANCE, (member.user,), error=psycopg2.errors.UniqueViolation
                )
                _refused(
                    cur,
                    "UPDATE owner_read_people SET epoch=epoch+2",
                    error=psycopg2.errors.CheckViolation,
                )
                cur.execute("SELECT epoch FROM owner_read_people")
                assert cur.fetchall() == [(1,)]
            conn.commit()
            cur.execute("SELECT * FROM owner_read_retirements")
            assert cur.fetchall() == []
            for tenant in (target["a"]["ws"], target["b"]["ws"]):
                _read_context(cur, actor.user, tenant)
                cur.execute(
                    "SELECT user_id,epoch,operation_id,retired_at <= clock_timestamp()"
                    " FROM owner_read_retirements"
                )
                assert cur.fetchall() == [(actor.user, 0, stop_id, True)]
            cur.execute("SET LOCAL app.owner_stop_id=''")
            cur.execute(_ADVANCE, (actor.user,))
            cur.execute(
                "SELECT epoch,operation_id FROM owner_read_retirements ORDER BY epoch"
            )
            assert cur.fetchall() == [(0, stop_id), (1, None)]

    def test_prune_uses_the_earliest_termination_and_preserves_refresh(
        self, target, members
    ):
        actor, sibling, peer = members
        ws, other = target["a"]["ws"], target["b"]["ws"]
        retained = peer.approved[other]
        with txn(target["owner_stream"]) as conn, conn.cursor() as cur:
            # Only the first session's sliding clock has elapsed. The sibling's
            # old revocation predates the eligibility trigger's recent update.
            cur.execute(
                "UPDATE session_tokens SET expires_at=now()-interval '720 hours' WHERE id=%s",
                (actor.id,),
            )
            cur.execute(
                "UPDATE session_tokens SET revoked_at=now()-interval '721 hours' WHERE id=%s",
                (sibling.id,),
            )
            # The other member has a pending deadline, an earlier unconsumed
            # code deadline and a family expiry. Binding replaces both pending
            # clocks, and an expired access handle alone permits refresh.
            cur.execute(
                "UPDATE owner_read_connections SET pending_until=now()-interval '721 hours'"
                " WHERE id IN (%s,%s)",
                (peer.pending[ws], retained),
            )
            cur.execute(_DECIDE, (_random_digest(), peer.pending[other]))
            cur.execute(
                "UPDATE owner_read_exchanges SET code_until=now()-interval '721 hours'"
                " WHERE connection_id IN (%s,%s)",
                (peer.pending[other], retained),
            )
            cur.execute(
                "UPDATE owner_read_connections SET access_until=now()-interval '722 hours',"
                " expires_at=CASE WHEN id=%s THEN now()-interval '721 hours' ELSE expires_at END"
                " WHERE id IN (%s,%s)",
                (peer.approved[ws], peer.approved[ws], retained),
            )
            # Isolate the connection's own revocation around the 30-day boundary.
            cur.execute(
                "INSERT INTO owner_read_connections"
                " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes,revoked_at)"
                " SELECT %s,%s,%s,0,'fixture','mcp','https://fixture.invalid/mcp',"
                " ARRAY['workspace:status'],now()-n*interval '1 hour'"
                " FROM generate_series(719,720) n RETURNING id,revoked_at > now()-interval '720 hours'",
                (peer.user, ws, peer.id),
            )
            recent = next(ref for ref, keep in cur if keep)
            assert _prune(cur) == 12
            cur.execute("SELECT id FROM owner_read_connections")
            assert {row[0] for row in cur} == {retained, recent}
            for table in (
                "owner_read_calls",
                "owner_changes",
                "owner_read_exchanges",
                "owner_read_refreshes",
            ):
                cur.execute(f"SELECT connection_id FROM {table}")
                assert cur.fetchall() == [(retained,)]
            assert _prune(cur) == 0

    def test_prune_counts_parents_and_events_once_per_transaction(
        self, target, members
    ):
        actor, _, peer = members
        ws = target["a"]["ws"]
        last = actor.pending[ws]
        with txn(target["owner_stream"]) as conn, conn.cursor() as cur:
            # Eight existing parents and 93 extras. Only the youngest parent
            # lacks a prior revocation and relies on the exact epoch's clock.
            cur.execute(
                "INSERT INTO owner_read_connections"
                " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes)"
                " SELECT %s,%s,%s,0,'fixture','mcp','https://fixture.invalid/mcp',"
                " ARRAY['workspace:status'] FROM generate_series(1,93)",
                (actor.user, ws, actor.id),
            )
            cur.execute(
                "UPDATE owner_read_connections SET revoked_at=now()-interval '744 hours'"
                " WHERE user_id=%s AND id<>%s",
                (actor.user, last),
            )
            assert cur.rowcount == 100
            cur.execute(_ADVANCE, (actor.user,))
            cur.execute(_ADVANCE, (actor.user,))  # an unreferenced old event
            cur.execute(
                "UPDATE owner_read_retirements SET retired_at=now()-interval '720 hours'"
                " WHERE user_id=%s",
                (actor.user,),
            )
            # A new selection and a later stop must not restart either clock.
            cur.execute(
                "INSERT INTO owner_read_connections"
                " (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes)"
                " VALUES (%s,%s,%s,2,'fixture','mcp','https://fixture.invalid/mcp',"
                " ARRAY['workspace:status']) RETURNING id",
                (actor.user, ws, actor.id),
            )
            later = cur.fetchone()[0]
            cur.execute(_ADVANCE, (actor.user,))
            conn.commit()
            assert _prune(cur) == 100
            assert _prune(cur) == 0
            cur.execute(
                "SELECT id FROM owner_read_connections WHERE user_id=%s", (actor.user,)
            )
            assert {row[0] for row in cur} == {last, later}
            cur.execute("SELECT epoch FROM owner_read_retirements ORDER BY epoch")
            assert cur.fetchall() == [(0,), (1,), (2,)]
            conn.commit()
            assert _prune(cur) == 3  # final parent and both old events
            conn.rollback()
            assert _prune(cur) == 3
            conn.commit()
            assert _prune(cur) == 0
            cur.execute("SELECT epoch FROM owner_read_retirements")
            assert cur.fetchall() == [(2,)]
            cur.execute("SELECT user_id,epoch FROM owner_read_people")
            assert dict(cur.fetchall()) == {actor.user: 3, peer.user: 0}
            cur.execute("SELECT id FROM owner_read_connections")
            assert {row[0] for row in cur} == {
                later,
                *peer.approved.values(),
                *peer.pending.values(),
            }
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            resource = "https://fixture.invalid/mcp"
            cur.execute(_ROUTE, (actor.digests[ws], "mcp", resource))
            assert cur.fetchall() == []
            cur.execute(
                _EXCHANGE_ROUTE, ("refresh", actor.refreshes[ws], "fixture", resource)
            )
            assert cur.fetchall() == []
            _refused(
                cur,
                _RESERVE,
                (actor.digests[ws],),
                error=psycopg2.errors.UniqueViolation,
            )
            cur.execute(_ROUTE, (peer.digests[ws], "mcp", resource))
            assert cur.fetchall() == [(peer.approved[ws], peer.user, ws, peer.id)]

    def test_maintenance_sees_only_pruning_columns(self, target, members):
        actor, _, _ = members
        with txn(target["owner_stream"]) as conn, conn.cursor() as cur:
            cur.execute(_ADVANCE, (actor.user,))
            cur.execute("SET LOCAL ROLE svc_maintenance")
            cur.execute(
                "SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"
            )
            assert cur.fetchone() == ("svc_maintenance", False, False)
            for table, allowed, private in (
                (
                    "owner_read_connections",
                    "id,pending_until,expires_at",
                    "access_hash",
                ),
                ("owner_read_exchanges", "connection_id,code_until", "code_hash"),
                ("owner_read_retirements", "user_id,epoch,retired_at", "operation_id"),
            ):
                cur.execute("SELECT row_security_active(%s)", (table,))
                assert cur.fetchone() == (True,)
                cur.execute(f"SELECT {allowed} FROM {table}")
                assert cur.fetchall()
                _refused(cur, f"SELECT {private} FROM {table}")
            _refused(cur, "DELETE FROM owner_read_exchanges")
            _refused(cur, "SELECT digest FROM owner_read_refreshes")

    @pytest.mark.parametrize("subject", ["session", "membership", "workspace", "user"])
    def test_erasure_cascades_before_the_retention_window(
        self, target, members, subject
    ):
        actor, _, peer = members
        ws, other = target["a"]["ws"], target["b"]["ws"]
        with txn(target["owner_stream"]) as conn, conn.cursor() as cur:
            cur.execute("SET LOCAL app.actor_kind='migration'")
            if subject == "workspace":
                # Keep unrelated catalog deletion rules out of this cascade.
                cur.execute(
                    "INSERT INTO workspaces(name) VALUES ('erase-reads') RETURNING id"
                )
                ws = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO workspace_members(workspace_id,user_id,role)"
                    " VALUES (%s,%s,'owner')",
                    (ws, actor.user),
                )
                _seed_read_pair(cur, actor, ws)
            cur.execute(_ADVANCE, (actor.user,))
            delete, args = {
                "session": ("DELETE FROM session_tokens WHERE id=%s", (actor.id,)),
                "membership": (
                    "DELETE FROM workspace_members WHERE workspace_id=%s AND user_id=%s",
                    (ws, actor.user),
                ),
                "workspace": ("DELETE FROM workspaces WHERE id=%s", (ws,)),
                "user": ("DELETE FROM users WHERE id=%s", (actor.user,)),
            }[subject]
            cur.execute(delete, args)
            assert cur.rowcount == 1
            for table, key in (
                ("owner_read_connections", "id"),
                ("owner_read_exchanges", "connection_id"),
                ("owner_read_refreshes", "connection_id"),
                ("owner_read_calls", "connection_id"),
                ("owner_changes", "connection_id"),
            ):
                cur.execute(
                    f"SELECT {key} FROM {table} WHERE {key} IN (%s,%s,%s)",
                    (actor.approved[ws], actor.pending[ws], peer.approved[other]),
                )
                assert cur.fetchall() == [(peer.approved[other],)]
            cur.execute("SELECT user_id FROM owner_read_retirements")
            assert cur.fetchall() == ([] if subject == "user" else [(actor.user,)])
            cur.execute(
                "SELECT count(*) FROM owner_read_issued WHERE digest=%s",
                (actor.digests[ws],),
            )
            assert cur.fetchone() == (1,)

    def test_route_and_permanent_reservation(self, target, members):
        actor, _, _ = members
        ws = target["a"]["ws"]
        ref, digest = actor.approved[ws], actor.digests[ws]
        resource = "https://fixture.invalid/mcp"
        rotated = actor.digests["rotation"] = sessions.token_hash(uuid.uuid4().hex)
        with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
            cur.execute(_ROUTE, (digest, "mcp", resource))
            assert [c.name for c in cur.description] == [
                "id",
                "user_id",
                "workspace_id",
                "session_id",
            ]
            keys = [(ref, actor.user, ws, actor.id)]
            assert cur.fetchall() == keys
            for args in (
                (digest, "cli", resource),
                (digest, "mcp", resource + "/other"),
                (rotated, "mcp", resource),
            ):
                cur.execute(_ROUTE, args)
                assert cur.fetchall() == []
            _read_context(cur, actor.user, ws)
            cur.execute(_RESERVE, (rotated,))
            cur.execute(
                "UPDATE owner_read_connections SET generation=generation+1, access_hash=%s WHERE id=%s",
                (rotated, ref),
            )
            assert cur.rowcount == 1
            conn.commit()
            _refused(cur, _RESERVE, (digest,), error=psycopg2.errors.UniqueViolation)
            cur.execute(_ROUTE, (digest, "mcp", resource))
            assert cur.fetchall() == []
            cur.execute(_ROUTE, (rotated, "mcp", resource))
            assert cur.fetchall() == keys
            _read_context(cur, actor.user, ws)
            cur.execute(
                "UPDATE owner_read_connections SET revoked_at=now() WHERE id=%s", (ref,)
            )
            assert cur.rowcount == 1
            conn.commit()
            cur.execute(_ROUTE, (rotated, "mcp", resource))
            assert cur.fetchall() == []
        assert (
            _exec(
                target["owner_stream"],
                "DELETE FROM owner_read_connections WHERE id=%s",
                (ref,),
            )
            == 1
        )
        for old in (digest, rotated):
            with pytest.raises(psycopg2.errors.UniqueViolation):
                _exec(target["ingress"], _RESERVE, (old,))

    def _assert_retired(self, target, members, retired):
        """Observe committed state outside the caller's actor/tenant filter.

        Check the full set, including every still-live peer and pending row.
        """
        rows = _exec(
            target["owner_stream"],
            "SELECT session_id, workspace_id, approved_at IS NOT NULL, revoked_at IS NOT NULL"
            " FROM owner_read_connections",
            fetch=True,
        )
        expected = {
            (m.id, ws, approved, (m.id, ws) in retired)
            for m in members
            for ws in m.approved
            for approved in (False, True)
        }
        assert len(rows) == len(expected)
        assert set(rows) == expected

    @pytest.mark.parametrize("subject", ["user", "workspace", "session"])
    def test_restoration_does_not_revive_read_access(self, target, members, subject):
        actor, sibling, _ = members
        ws = target["a"]["ws"]
        if subject == "user":
            sql = "UPDATE users SET state=%s WHERE id=%s"
            key, inactive, active = actor.user, "disabled", "active"
            retired = {(m.id, w) for m in (actor, sibling) for w in m.approved}
        elif subject == "workspace":
            sql = "UPDATE workspaces SET state=%s WHERE id=%s"
            key, inactive, active = ws, "suspended", "active"
            retired = {(m.id, ws) for m in members}
        else:
            sql = "UPDATE session_tokens SET revoked_at=%s WHERE id=%s"
            key, inactive, active = actor.id, "now", None
            retired = {(actor.id, w) for w in actor.approved}
        self._assert_retired(target, members, set())
        for state in (inactive, active):
            with txn(target["ingress"], "svc_ingress") as conn, conn.cursor() as cur:
                _read_context(cur, actor.user, ws)
                cur.execute("SET LOCAL app.actor_kind = 'user'")
                cur.execute(sql, (state, key))
                assert cur.rowcount == 1
                conn.commit()
            self._assert_retired(target, members, retired)

    @pytest.mark.parametrize("populated", [False, True], ids=["empty", "connected"])
    @pytest.mark.parametrize("everywhere", [False, True], ids=["single", "all"])
    async def test_ordinary_sign_out(self, target, members, populated, everywhere):
        """The existing session functions run without either GUC. Trigger
        retirement must commit or roll back with the session UPDATE.
        """
        actor, sibling, peer = members
        if not populated:
            for table in _READ_TABLES:
                assert (
                    _scalar(target["owner_stream"], f"SELECT count(*) FROM {table}")
                    == 0
                )
        affected = {actor.id, sibling.id} if everywhere else {actor.id}
        self._assert_retired(target, members, set())
        async with (
            ingress_engine(target["ingress"]) as engine,
            engine.connect() as conn,
        ):
            assert await conn.scalar(text("SELECT current_user")) == "svc_ingress"
            await conn.execute(
                text(
                    "UPDATE session_tokens SET expires_at=now()-interval '1 day' WHERE id=:id"
                ),
                {"id": actor.id},
            )
            nobody = (0, None)
            assert (
                await sessions.retire_sessions(conn, token_hash=actor.token_hash)
                == nobody
            )
            await conn.rollback()
            for rollback in (True, False):
                if everywhere:
                    assert await sessions.retire_sessions(
                        conn, token_hash=actor.token_hash
                    ) == (2, str(actor.user))
                else:
                    assert (
                        await sessions.revoke(conn, token_hash=actor.token_hash) is True
                    )
                # A dead session cannot revoke again or reach its live sibling.
                assert await sessions.revoke(conn, token_hash=actor.token_hash) is False
                assert (
                    await sessions.retire_sessions(conn, token_hash=actor.token_hash)
                    == nobody
                )
                if rollback:
                    await conn.rollback()
                else:
                    await conn.commit()
                revoked = set() if rollback else affected
                rows = _exec(
                    target["owner_stream"],
                    "SELECT id, revoked_at IS NOT NULL FROM session_tokens WHERE user_id IN (%s,%s)",
                    (actor.user, peer.user),
                    fetch=True,
                )
                assert dict(rows) == {m.id: m.id in revoked for m in members}
                self._assert_retired(
                    target,
                    members,
                    {
                        (m.id, ws)
                        for m in members
                        if m.id in revoked
                        for ws in m.approved
                    },
                )


class TestZeroNullGates:
    """Tenant keys are NOT NULL everywhere but the three sanctioned columns,
    the presence half is asserted (a dropped column would otherwise vanish
    from the census), and jobs' pairing CHECK is driven in both directions
    with its positive."""

    def test_workspace_id_presence_and_nullability(self, target):
        rows = _exec(
            target["owner_stream"],
            "SELECT c.relname, a.attnotnull FROM pg_attribute a"
            " JOIN pg_class c ON c.oid = a.attrelid"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND a.attname = 'workspace_id'"
            " AND c.relkind = 'r'",
            fetch=True,
        )
        present = {r[0] for r in rows}
        assert present >= set(GUC_TABLES) - {"workspaces"}, (
            f"tables missing a workspace_id column entirely:"
            f" {sorted(set(GUC_TABLES) - {'workspaces'} - present)}"
        )
        nullable = {r[0] for r in rows if not r[1]}
        assert nullable == {"jobs", "oauth_states", "service_tokens"}, (
            f"nullable workspace_id: {sorted(nullable)} — sanctioned NULLs are"
            f" jobs' system-kind pairing and the two auth-plane pre-tenant"
            f" columns (060)"
        )

    def test_jobs_pairing_check_refuses_both_mismatches(self, target):
        """The armed world's system job (NULL + reap_expired) is the standing
        positive for the second direction; both refusals name the pairing
        constraint so an unrelated CHECK cannot satisfy them."""
        assert (
            _scalar(
                target["owner_stream"],
                "SELECT count(*) FROM jobs WHERE workspace_id IS NULL"
                " AND kind = 'reap_expired'",
            )
            >= 1
        )
        with pytest.raises(
            psycopg2.errors.CheckViolation, match="ck_jobs_system_kinds"
        ):
            _exec(
                target["owner_stream"],
                "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
                " payload, max_attempts) VALUES (NULL, 'publish_pipeline',"
                " 'interactive', 'k', '{\"v\":1}', 3)",
            )
        with pytest.raises(
            psycopg2.errors.CheckViolation, match="ck_jobs_system_kinds"
        ):
            _exec(
                target["owner_stream"],
                "INSERT INTO jobs (workspace_id, kind, lane, serialization_key,"
                " payload, max_attempts) VALUES (%s, 'reap_expired',"
                " 'bulk', 'k2', '{\"v\":1}', 3)",
                params=(str(target["a"]["ws"]),),
            )

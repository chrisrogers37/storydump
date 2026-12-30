# Retention policy

The hourly `scheduler.execute_retention_sweep` job gives
`fn_retention_batch` (rate counters only) up to the first half of its
five-second budget. `fn_auth_plane_sweep` gets the remaining time, including
any time saved by the counter sweep. Each call commits separately and
limits deletions to 5,000 parent rows per table by default. The worker stops
calling each function at its deadline or when it reports fewer deletions
than the batch size. For authentication, that count is the sum across
tables. After a timeout, the next hourly run rechecks eligibility.

| Data class | Periodic retention | Operator guidance |
| --- | --- | --- |
| `rate_counters` | periodic retention on | The retention sweep deletes rows older than its configured keep period in bounded batches. The default is seven days. |
| `oauth_states` | periodic retention on | Keep for 30 minutes after consumption or expiry, whichever comes first. Google sign-in and pinned callbacks also survive until expiry. |
| `session_tokens` | periodic retention on | Keep for 720 hours after revocation or expiry, whichever comes first. Session deletion cascades to connection results and dependent workspace reads. |
| `command_dedup` | periodic retention off | No common replay deadline exists for web, CLI and Telegram. A NULL keep interval excludes all keys from the worker sweep. |
| `service_tokens` | periodic retention off | Token revocation and expiry are independent of session cleanup. |
| `audit_events` | periodic retention off | Audit history accumulates; include it in storage and backup capacity planning. |
| `jobs` | periodic retention off | Job history accumulates; include it in storage and backup capacity planning. |
| `provider_operations` | periodic retention off | Provider-operation history accumulates; include it in storage and backup capacity planning. |
| `channel_outbox` | periodic retention off | Outbox rows accumulate; include them in storage and backup capacity planning. |
| `daily_post_counts` | periodic retention off | The daily cap ledger accumulates; include it in storage and backup capacity planning. |

“Periodic retention off” means the scheduled retention sweep does not apply a
TTL or delete these rows based on age. It does not describe workspace or user
deletion workflows, which are separate targeted operations. This document
does not establish an additional deletion schedule or make legal-retention
promises.

The worker has no permission to run dedicated [workspace read
maintenance](owner-read-issuer.md#retention-and-rollout-gates). A session
cascade may remove its connections, calls, exchanges and refresh history
together. It leaves epochs, withdrawal receipts and permanent digest
reservations intact. The batch limit counts sessions, excluding child rows.

When storage needs change, operators should use the established deployment and
database procedures and account for the retention state above when planning
capacity and backups. Do not add a class to the periodic sweep without checking
the database permissions, retention requirements and this policy together.

## Instagram deletion requests

[Owner review](meta-deletion-review.md) and the deletion job perform
targeted removal. The [residual inventory](meta-callback-endpoints.md#what-a-completed-deletion-leaves)
includes coded decisions and replay evidence, tombstones, operational
records, legacy notices and external copies. None acquires an automatic
expiry from this process. The privacy owner must verify and approve
retention and handling of exceptions before making a representation to Meta.

# Read a Story plan from the CLI or Codex

Start in **Settings → Connections** for the workspace you want. The member
connects the [CLI and Codex separately](../operations/owner-read-canary.md#client-setup).
Check the client, workspace, callback and permissions before approving.
Use an alias in the CLI and the workspace reference from that client's own
tool schema in MCP. Keep each credential in its own client. An API token,
browser session or operator login cannot substitute for a connection.

## What can I ask?

Run `storydump owner list --workspace studio --json` with your alias, or ask
Codex to list Storydump tools. Offline help describes the installed CLI.
Discovery shows what this connection can actually use. Run one listed read,
then refresh Settings to check **Last verified read**. Discovery alone leaves
it unchanged. Expand **What can I read?** on an active connection for details.

| Question | CLI verb and MCP tool | Permission | Availability |
| --- | --- | --- | --- |
| Is the workspace paused or in dry run? | `workspace_status` | `workspace:status` | Hosted and local |
| When are the next planned Stories and which await approval? | `planned_stories` | `stories:planned` | Hosted and local |
| How many are scheduled or waiting on each UTC day? | `planning_calendar` | `stories:planned` | Fresh sd3 approval or local demo |
| Which planned slots need a decision? | `planned_reviews` | `stories:planned` | Fresh sd3 approval or local demo |

**Existing sd2 connections keep their two reads.** Installing the client,
refreshing credentials or editing a tool allowlist cannot upgrade consent.
An eligible member can approve the four-read catalog once Settings offers it,
separately for each client. Check the tool names before approving.

With the original catalog, ask Codex “From planned_stories, which UTC times are awaiting
approval? Tell me if this is a partial list.” In the CLI, start here.

```sh
storydump owner planned_stories --workspace studio --limit 5 --offset 0 --json
```

When discovery includes the planning reads, try these commands or ask
Codex how many planned Stories need review on each UTC day.

```sh
storydump owner planning_calendar --workspace studio --limit 5 --offset 0 --json
storydump owner planned_reviews --workspace studio --limit 5 --offset 0 --json
```

The calendar and review list cover only planned Stories still scheduled or
awaiting approval. Automatic cadence, history and publishing outcomes are
outside this view. The dashboard calendar uses workspace days. These tools
use UTC, so a late evening slot can fall on the following day.

## Try the planning catalog locally

From the checkout with test dependencies, use the existing in-process demo.
It uses fictional workspaces, needs no login and opens no network listener.

```sh
python -m tests.owner_reads.demo owner planning_calendar --workspace studio --limit 1 --json
python -m tests.owner_reads.demo owner planned_reviews --workspace studio --json
python -m tests.owner_reads.demo owner planned_reviews --workspace gallery --json
python -m tests.owner_reads.demo proof
```

Studio has one scheduled Story and one waiting on December 27, 2026 UTC.
The review list contains only 13:00 UTC. Gallery has no plans and a known
review total of zero. The proof runs the same requests through both clients.

For MCP, call the listed tool with `workspace`, optional `limit` and `offset`.
The CLI's JSON and MCP's structured result and decoded text share the same
`v`, `kind`, `data` and `error`. A request for an unknown tool or invalid
arguments carries the refusal in JSON-RPC error data. Never infer an empty
workspace from a refusal, an unavailable reader or an interrupted response.

- Start at zero. Pages default to five entries and allow one through ten.
  Follow the same tool's `next_offset` until null. It counts Stories, occupied
  UTC days or reviews respectively. Tied slots count separately. A new read
  reflects the current plan, so restart if the schedule changes while paging.
- Each view covers at most the first 199 planned Stories in time order.
  A non-null offset means another page is available. `truncated` means more
  Stories exist beyond the limit, even if no more pages are available.
  Calendar and review pages report this for the whole selection.
  `planned_stories` reports it on reaching the boundary.
- Calendar counts on a day with `complete: false` are lower bounds. In a
  truncated review list, `total: null` means unknown, even with no visible
  matches. An empty page alone says nothing about earlier pages.
- For `not_found`, check the selected alias or reference. For
  `not_authorized`, check the client and its permissions in Settings.
  For `unknown_command` or `invalid_args`, list reads and check the schema.
  For `api_unreachable`, the result is unknown. Check Settings before
  reconnecting after a lost exchange. Never replay a lost rotation.

## Operation inventory and decisions

These dispositions apply to delegated clients. The general CLI, web dashboard
and API retain their existing permissions. The owner catalog in
`src/services/target/owner_reads.py` defines both clients' operations.
`python -m scripts.owner_catalog` regenerates CLI inputs and Settings help.

| Web, general CLI and API candidates | Disposition | Boundary |
| --- | --- | --- |
| Connections, `owner connect`, `owner list`, MCP discovery, consent and withdrawal | Supported | Each member manages their own clients. Approval and withdrawal stay with the member. |
| General settings and workspace detail | Supported | Only pause and dry-run flags via `workspace_status`. |
| Calendar, Queue, `planned`, intent list | Supported | Only the four reads and availability above, including page limits and explanations. The shared intent reader projects state and slot only. |
| Destinations, `account`, accounts resource | Needs a separate decision | Choose minimum connection and readiness counts, role and consent. Even counts reveal account setup. Omit handles and identifiers. |
| Sources, Drive status, posting mix and past-post coverage | Needs a separate decision | Define source visibility, freshness and authorization generation. Preserve unobserved counts as unknown. Omit folder and provider references. |
| Workspace-local calendar, account filters, cadence queue, upcoming estimates, stats and runway | Needs a separate decision | These need extra fields, a different population or a wider time range. Predicted slots need an explicit uncertainty model. |
| Story detail, history, missed or failed Stories, recovery and `floating` | Needs a separate decision | Decide which outcomes and explanations can be shown without exposing a timeline, raw errors or private item details. |
| Other settings, source policy, library eligibility and selection explanations | Needs a separate decision | Agree on a minimal projection and who may see it. |
| Media, captions, links, library search, thumbnails, Drive browsing and provider calls | Excluded | Keep content and provider access outside these reads. |
| Workspace enumeration, identity, member and invitation records, bindings, Telegram cards, tokens and credentials | Excluded | No broad identity lookup, messaging or delegated credential management. |
| Jobs, outbox, burst, posture, health, deployments, doctor, webhook, waitlist, admission and enrollment | Excluded | Operational and administrative surfaces stay separate. |
| All command-port writes and resource mutations | Excluded | No scheduling, approval, publishing, synchronization, settings changes, membership or account management through this catalog. |

## Release and future changes

The API recognizes two independently pinned contracts. The sd2 selection
keeps the original catalog. The sd3 selection adds the same two planning
reads as the local demo. Both use the same scopes. An operator must arrange
a supervised replacement before the member approves the new catalog.
Keep the two-tool allowlist until then. Follow the
[withdrawal and replacement procedure](../operations/owner-read-canary.md#disable-or-replace).
Never replace the current fingerprint in place or restore a retired selection.

Any future write needs a separate product and permission decision.

1. Start with a narrowly chosen action such as moving a planned slot. Show
   the exact workspace, target, current and proposed time, zone, repeat
   consequences, conflicts and effects on review or publishing. A preview
   grants no authority to execute.
2. Require a separate write grant and deliberate confirmation bound to the
   member, client, workspace, target revision, exact change and expiry.
   Recheck the role, current grant, scope and target before invoking the
   existing command port. Refuse stale or withdrawn decisions.
3. Use the command's idempotency and audit guarantees. Return the same
   receipt on replay. Distinguish acceptance from completion. Reconcile a
   lost answer through a status read before considering another attempt.
4. Prove replay, revocation, conflicting edits, uncertain outcomes and
   recovery in fictional workspaces across web, CLI and MCP. Leave publishing,
   destructive actions and retry decisions with the person unless separately
   authorized. Removing a capability must preserve recovery for accepted work.

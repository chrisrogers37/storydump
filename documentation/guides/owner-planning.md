# Check Story plans, outcomes and workspace settings from the CLI or Codex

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
| How many are scheduled or waiting on each UTC day? | `planning_calendar` | `stories:planned` | sd3, sd4, sd5 or local demo |
| Which planned slots need a decision? | `planned_reviews` | `stories:planned` | sd3, sd4, sd5 or local demo |
| How many accounts need attention? | `account_summary` | `workspace:readiness` | Owner with sd4 or sd5 approval |
| How many sources are enabled, stale or missing observations? | `source_summary` | `workspace:readiness` | Owner with sd4 or sd5 approval |
| Is setup complete and what can I do next? | `workspace_readiness` | `workspace:readiness` | Owner with sd4 or sd5 approval |
| What posting and approval defaults does the workspace use? | `workspace_settings` | `workspace:settings` | Owner with sd5 approval |
| What happened to recent Stories? | `story_history` | `stories:history` | Owner with sd5 approval |

**Existing sd2, sd3 and sd4 connections keep their two, four and seven reads respectively.** Installing the client,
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

## Check settings and recent outcomes

Owners can choose **Workspace settings only**, **Story history only** or
**All reads** in **Settings → Connections → How to connect**. All reads includes
the seven planning and setup tools plus these two. For the CLI, choose one
new alias, start the matching request yourself and review the tool names.

```sh
storydump owner connect --alias studio-all --access all-reads
storydump owner list --workspace studio-all
storydump owner workspace_settings --workspace studio-all
storydump owner story_history --workspace studio-all --limit 5 --json
```

For just one read use `--access settings` or `--access history`. For Codex,
copy the corresponding entry from Settings under a new name. Start the
login shown there, review the workspace and tools, then open a new session.
Ask “Which Storydump posts were confirmed by Instagram? Separate reports
from dry runs and tell me if more results exist.” Keep old connections
until you decide to revoke them.

`workspace_settings` reports the workspace time zone, local posting window,
daily frequency, approval policy, pause, dry run and API publishing.
Accounts may override the defaults. The timeout is in minutes and reuse
and skip periods are in days. An inherited value comes from the service
default. The publishing setting alone cannot establish that an account can post.

`story_history` covers planned and automatic Stories. Each row gives its UTC
slot, current state and when it entered that state. Neither time tells you
exactly when a Story became visible. A change to a Story can move it between
pages. Equal times can refer to different Stories. Follow `next_offset` on
the same connection, with up to 10 per page. At 199 Stories, `truncated`
indicates more entries beyond the window. An empty page differs from a
failed read or an entry whose outcome is uncertain.

Check the evidence alongside the state. A recorded Instagram confirmation
can come from publishing or later reconciliation. A member may instead have
reported a manual post or settled an uncertain API attempt. A dry run posts
nothing. Missing proof, a failure or giving up on an attempt does not rule
out a post. This view includes no media, captions, identifiers or live check
of Instagram visibility. It cannot identify a unique target for a change.

## Add readiness to one client

If you own the selected workspace and Settings offers readiness, choose **one**
client to upgrade. Keep your current entry while verifying the new one.
For the CLI, use a fresh alias and check the workspace and all seven tools
on the consent screen before allowing read access.

```sh
storydump owner connect --alias studio-ready --access planning-and-readiness
storydump owner list --workspace studio-ready --json
storydump owner account_summary --workspace studio-ready --json
storydump owner source_summary --workspace studio-ready --json
storydump owner workspace_readiness --workspace studio-ready --json
```

For Codex, copy the separate `storydump_ready` entry from Settings and follow
[client setup](../operations/owner-read-canary.md#client-setup). Approve it
separately. In a new session ask “Use storydump_ready to check account and
source setup. Which steps are incomplete and what remains unknown?”

A new approval gives that client its own reference and expiry. Declining or
abandoning the request leaves earlier approvals intact. Compare discovery and
a verified read before deciding whether to revoke an older connection. You
can keep either client on planning only. Omitting `--access` requests planning.

The three setup reads take just the workspace. Counts cover listed destinations and
connected sources in a snapshot. A connected account can lack eligible items.
Enabled means included in the posting mix. A cached item from an expired
Drive grant cannot establish readiness. Source pauses and errors can
overlap with enabled counts. A null `observed_posts` means there is no reliable
total for current Instagram observations, including when there are no past-post
sources. A source total of zero means there are no connected sources.

An empty setup has no listed accounts. Inactive accounts and an intentionally
disabled mix can produce `inactive` and `off`. A blocked setup has a known gap.
With incomplete observations and no evidence of supply, readiness can be
`unknown`. A `partial` result means some destinations are ready and others
are missing setup, or coverage is incomplete. Check the returned next steps.
Even `ready` describes setup only. Read `workspace_status` separately for pause
and dry-run flags. No result guarantees a Story will publish.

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

For paginated MCP reads, call the listed tool with `workspace`, optional `limit` and `offset`.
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
| General settings and workspace detail | Supported | Pause and dry-run flags via `workspace_status`, plus the owner defaults in `workspace_settings`. |
| Calendar, Queue, `planned`, intent list | Supported | Only the bounded Story views above, including page limits and explanations. The shared intent reader projects state and slot only. |
| Destinations, `account`, accounts resource | Supported | Owner-only aggregate connection and setup counts with next steps. No handles or identifiers. |
| Sources, Drive status, posting mix and past-post coverage | Supported | Owner-only aggregate health and coverage. No folder or provider references. Current generation observations only. |
| Workspace-local calendar, account filters, cadence queue, upcoming estimates, stats and runway | Needs a separate decision | These need extra fields, a different population or a wider time range. Predicted slots need an explicit uncertainty model. |
| Recent Story states and recorded outcomes | Supported | Bounded owner history without content or identifiers. |
| Full timeline, missed-slot explanations, recovery and `floating` | Needs a separate decision | Limit raw errors and private item details. |
| Other settings, source policy, library eligibility and selection explanations | Needs a separate decision | Agree on a minimal projection and who may see it. |
| Media, captions, links, library search, thumbnails, Drive browsing and provider calls | Excluded | Keep content and provider access outside these reads. |
| Workspace enumeration, identity, member and invitation records, bindings, Telegram cards, tokens and credentials | Excluded | No broad identity lookup, messaging or delegated credential management. |
| Jobs, outbox, burst, posture, health, deployments, doctor, webhook, waitlist, admission and enrollment | Excluded | Operational and administrative surfaces stay separate. |
| All command-port writes and resource mutations | Excluded | No scheduling, approval, publishing, synchronization, settings changes, membership or account management through this catalog. |

## Release and future changes

The API pins four contracts independently. A new sd4 or sd5 approval uses the
existing sd3 eligibility record and a separate registration. Only a change
of eligibility generation needs the
[withdrawal and replacement procedure](../operations/owner-read-canary.md#disable-or-replace).

### Next increment for both clients

The first planned write is rescheduling one planned Story. It is outside
all four read contracts. An assistant must never treat a chat reply, a
read grant or a tool argument such as `confirm=true` as execution authority.

1. Start with a preview of one scheduled, non-repeating Story. Provide a
   scoped opaque selector for the exact Story since UTC slots may tie.
   Leave ambiguous choices, series and overrides with the dashboard. Show
   the exact workspace, target, current and proposed time, zone, repeat
   consequences, conflicts and effects on review or publishing. A preview
   grants no authority to execute.
2. Require a separate per-client write grant and one explicit confirmation
   for each move. The signed-in owner sets permissions separately for each
   client. The owner may allow an explicit decision in the conversation or
   require confirmation in the signed-in browser. Bind the decision to the
   member, client, workspace, target revision, exact change and expiry.
   Recheck the role, current grant, scope and target before invoking the
   existing reschedule command. Consume the confirmation once and refuse
   stale, changed or withdrawn decisions. Neither CLI nor MCP can approve
   its own preview.
3. Use the command's idempotency and audit guarantees. Return the same
   receipt on replay. Distinguish acceptance from completion. Reconcile a
   lost answer through a status read before considering another attempt.
4. Prove replay, revocation, conflicting edits, uncertain outcomes and
   recovery in fictional workspaces across web, CLI and MCP. Leave publishing,
   destructive actions and retry decisions with the person unless separately
   authorized. Removing a capability must preserve recovery for accepted work.

Future publishing and review will need separate permissions. Return timing,
outcomes and a link to the signed-in browser by default. Only attempt to
deliver posted media or captions in chat when the owner enables that access
for this client. Keep the link available if the client cannot display the
content. Report unavailable or deleted content honestly. These read grants
do not authorize either action.

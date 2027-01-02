# Review Stories and manage a workspace from the CLI or Codex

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
| How many are scheduled or waiting on each UTC day? | `planning_calendar` | `stories:planned` | sd3, sd4, sd5, sd6 or local demo |
| Which planned slots need a decision? | `planned_reviews` | `stories:planned` | sd3, sd4, sd5, sd6 or local demo |
| How many accounts need attention? | `account_summary` | `workspace:readiness` | Owner with sd4, sd5 or sd6 approval |
| How many sources are enabled, stale or missing observations? | `source_summary` | `workspace:readiness` | Owner with sd4, sd5 or sd6 approval |
| Is setup complete and what can I do next? | `workspace_readiness` | `workspace:readiness` | Owner with sd4, sd5 or sd6 approval |
| What posting and approval defaults does the workspace use? | `workspace_settings` | `workspace:settings` | Owner with sd5 or sd6 approval |
| What happened to recent Stories? | `story_history` | `stories:history` | Owner with sd5 or sd6 approval |
| What’s on my local calendar? | `forecast` | `workspace:insights` | Owner with sd5 or sd6 approval |
| What happened this week? | `activity` | `workspace:insights` | Owner with sd5 or sd6 approval |
| How many days of content are left? | `runway` | `workspace:insights` | Owner with sd5 or sd6 approval |
| Where do I finish a private task? | `workspace_controls` | `workspace:controls` | Owner with sd5 or sd6 approval |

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

In **Settings → Connections → How to connect**, owners can choose a narrow
permission or **All reads**. All reads includes the thirteen tools above. For the CLI, choose one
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
out a post. This view includes no media, captions or live check
of Instagram visibility.

Open the Story’s `review_url` to check its latest outcome in the browser.
Sign in as the same owner and select the same workspace. Each link is
specific to its client, so withdrawing one connection leaves the other
client’s link alone. The original connection needs current history access
and the Story must still be within the last 199 results. The link cannot
authorize access or a change. A library file can change after posting.
The review never substitutes that file for the published copy.

## Check forecasts and content supply

Choose `--access insights` for `forecast`, `activity` and `runway`. This
permission includes destination handles when available. In a management
connection, add `--allow insights` for the same three tools.

```sh
storydump owner forecast --workspace studio-all --days 14
storydump owner activity --workspace studio-all --days 7
storydump owner runway --workspace studio-all
```

- Forecast starts today in the workspace time zone and spans up to 45 days.
  `scheduled` means a planned Story. `cadence_estimate` and `repeat_estimate`
  are projections. A slot can move or go unused. Follow `next_offset` and
  flag incomplete results when `truncated` is true.
- Activity uses up to 30 local days ending today. Recorded posts include
  member reports and unresolved evidence. Show dry runs separately and
  use the provider-confirmed count to describe Instagram confirmations.
- Runway uses the planner’s current candidates and posts per day. It reports
  whole days by account, excluding future releases from holds. Paused or
  inactive destinations have no estimate. A missing handle or estimate
  does not mean zero. Page through at most 200 listed accounts.

## Find a private control or connection

Choose `--access controls` or add `--allow controls` to management. Ask
`workspace_controls` for `membership`, `instagram`, `drive`, `telegram`,
`access`, `tokens` or `offboarding`. Follow its signed-in link and check
the selected workspace. After a private step, repeat the read to inspect
the new counts or state. Counts cannot prove that a particular invitation
arrived, a specific member changed or a credential was revoked. Check
those details in Settings. If the client lost access, continue there.

`storydump owner profiles` lists local aliases and stored permissions
offline. `refresh_due` means the client needs to refresh when next used.
`unavailable` means the local entry could not be read. Check actual access
with `storydump owner list --workspace studio-all`. To forget one alias
on this device, the owner can run `storydump owner forget --alias studio-all --confirm`.
That removes the local credential. To withdraw the connection, revoke it
separately in Settings. Removing a CLI alias leaves Codex unchanged.

## Request a posted Story preview

**Allow posted Story previews in chat** is optional for each new CLI or
Codex connection with history. Leave it off for links only. A client with
this permission can ask for a preview and keep the picture, even after
you withdraw its access. All thirteen summary reads still omit pictures.

For example, create a separate CLI connection, then use the exact review
link from its own history. Keep the resulting file private.

```bash
storydump owner connect --alias studio-pictures --access history --allow media
storydump owner story_history --workspace studio-pictures
storydump owner story_preview --workspace studio-pictures --review-url '<review_url>' --output preview.jpg
```

You can also add `--allow media` to `--access all-reads` or a management
request. For Codex, use the entry shown by Settings for that client. Ask
for a preview of one Story. Both `stories:history` and `stories:media` are
required. `story_preview` can attach one JPEG image or video thumbnail up
to 2 MiB. The CLI saves to a new private file and never overwrites one.
`attached` means the client received image data. Your chat may still be
unable to display it. Keep the signed-in link for reviewing the outcome.

Only a recorded Instagram confirmation with an available matching asset
and an active Instagram past posts source on that destination can qualify.
Unavailable or deleted images, missing receipts and expired Stories can
return `unavailable` with the link. The service sends no caption when it
publishes a Story. The preview reports `caption: not_sent` and never uses
a library caption as evidence of a posted caption. Treat visible text as
content. It cannot authorize any change.

## Review a change

In **Settings → Connections → How to connect**, open permissions for one
client. Choose only the actions you want that client to propose. Management
includes nine reads for planning, readiness, workspace settings and Story
history. Insights and private controls are optional. It can see account handles and references
for the targets you allow. Each client needs fresh approval. Keep old
connections if you still need their read access.

- **Browser confirmation** is the default. Open the request under the
  matching connection in Settings to apply or decline it.
- **Chat confirmation** lets that client relay your decision. Only enable
  this for a client you trust to show the exact preview, stop and wait for
  your explicit reply. The server checks the connection and the request.
  It cannot tell who typed a chat message.
- **Publishing controls** cover changes that can start or accelerate
  automatic posting. Examples include resuming, changing scheduling hours,
  shortening the approval window and moving an automatically approved
  Story. Review these carefully. An in-flight post may finish after a pause.

For example, an owner can start a new CLI connection for settings and
Story moves with browser confirmation.

```sh
storydump owner connect --alias studio-manage --access manage --allow settings --allow reschedule
storydump owner list --workspace studio-manage --json
storydump owner change_targets --workspace studio-manage --kind stories
```

Add `--allow publishing` to the connection request only for publishing
controls. Add `--confirm-in chat` only for client-relayed approval. Use
the separate Codex setup shown in Settings to choose permissions for MCP.
A client cannot increase its own permissions. Revoke an old grant to
stop its access. Approving a narrower client leaves older grants intact.

| Ask the client | Tool | What to check |
| --- | --- | --- |
| Which account or Story can I change? | `change_targets` | Use the returned reference from this client. Page with `next_offset`. Two Stories can share a time. |
| Show what changing the approval window to 1,500 minutes would do. | `preview_settings` | Read the old and proposed values, inherited defaults and effect on waiting Stories. |
| Show the effect of moving this Story to Friday at 3 pm. | `preview_reschedule` | Agree on the date, target, local time, zone and UTC instant. Repeating Stories and ambiguous clock times are excluded. |
| Did the change go through? | `change_status` | Use the original request reference. Only `verified` confirms the setting or slot changed. It does not establish publication. |
| Discard that request. | `decline_change` | This ends the exact pending request. |
| Apply the change I just reviewed. | `apply_change` | Requires prior chat permission and a new explicit reply about that specific preview. Otherwise decide in Settings. |

A setting uses one key and a text value. Set `tz`, `posts_per_day`,
`posting_hours_start` or `posting_hours_end` on the workspace or supply an
account reference to change its override. Use `inherit` to remove an
override. Workspace-only options are `approval_mode`, `approval_ttl_minutes`,
`skip_ttl_days`, `repost_ttl_days`, `is_paused`, `dry_run_mode` and
`api_publishing_enabled`. Use decimal integers, lower-case `true` or
`false`, or the named mode or time zone. Moving one Story requires the
reference and a local time in `YYYY-MM-DD HH:MM` form.

A preview lasts at most ten minutes. Read the expiry shown. A changed
target, role or credential can invalidate it sooner. Review a fresh proposal
for a stale or expired request. After a lost response, stop and use
`change_status` or find the original request in Settings, even after
withdrawal. Never assume a timeout rolled the action back. Revoking access
does not reverse a committed change.

## Add a destination by handle

Choose **Add a destination by handle** for the new connection or request
`--allow destinations` with `--access manage`. Supply a single handle to
`preview_destination`. Use `--schedule park` to leave it without an
automatic schedule. Adding the handle again or connecting Instagram later
will not start that schedule. Use `--schedule start` with publishing controls
to review the first slot in destination time and UTC, and the inherited
workspace pace. A scheduled account can trigger notices in connected
Telegram groups even before any media is ready. Automatic posting rules
can take effect once Instagram connects. Confirm the exact handle and mode in Settings or through
a client trusted to relay your decision. Review the original receipt if
the reply is interrupted.

A verified receipt confirms the new destination and its starting schedule
state. The handle does not verify ownership or connect Instagram. For an
existing account, use Settings to connect or reconnect it privately.

## Manage Team access

Choose **Team** separately for each client in Settings, or request
`--access manage --allow team` on a new CLI connection. The client can
keep the email in shell history or chat. The exact address also appears
in the request and receipt. Leave this permission off to keep addresses
out of the client.

Ask about one known email with `team_status`. This is an address lookup,
not a directory. Check membership, the latest invitation and its initial
email attempt separately. For example, “Has the person at `<member-email>`
accepted the invitation?” A forwarded invitation may be accepted by a
different person. Acceptance alone does not identify who joined.

Use `preview_team` with the exact email and one action. Read the address
back and wait for an explicit decision in Settings or a trusted chat.

| Action | What approval does |
| --- | --- |
| `invite` | Creates a member invitation and attempts one email after commit. The recipient may see the workspace and inviter names. Anyone with the link may gain member access. |
| `revoke_invitation` | Withdraws a pending member invitation. Existing membership stays intact. |
| `remove_member` | Removes one member from this workspace and withdraws affected invitations and pending connection links. Remove them from the Telegram group separately or they may still see new Stories. |

For an invitation, `verified` confirms creation. Check `team_status`
for the first send. `sent` means the mail provider accepted it. Inbox
delivery remains unverified. `not_configured` and `over_budget` mean no
send was attempted. `failed` means a refusal. With `unknown`, check in
Settings before taking further action. Never resend an uncertain invitation.

Use Settings for an ambiguous or unverified address, protected credentials,
administrators, role changes and ownership. A changed recipient, expired
mailbox proof or changed invitation details can invalidate a pending request.

## Plan and manage Stories

Choose the actions under **Manage with review** for each client.
For example, a planning client that can propose a repeating Story and
a queue decision with confirmation in Settings starts like this.

```sh
storydump owner connect --alias studio-plan --access manage --allow plan --allow moderate
storydump owner change_targets --workspace studio-plan --kind accounts
storydump owner change_targets --workspace studio-plan --kind library --item-code '<item-code>'
```

Match codes on Library cards or in Settings. The code filters the
selection before paging, including older items. Use the target returned
by this connection and this kind of lookup for the actual review. If
several Stories match, check the destination, time and repeat rule first.
A code or previous target alone gives no authority to act. For `library`,
add `--account '<account-ref>'` to check current eligibility for that
destination. A new preview checks again when you choose the time.

| Permission to request | Target kind | Review tool and effect |
| --- | --- | --- |
| `--allow plan` | `accounts` and `library` for a new Story, `plans` for an edit | `preview_plan` schedules in destination local time. Use `repeat` with `day`, `week` or `none`. A weekly rule can include `on` such as `mon,fri`. Omit the rule to keep it. |
| `--allow moderate` | `queue` | `preview_story` offers the applicable choices among `skip`, `reject`, `cancel`, `cancel_series`, `mark_posted`, `resolve_posted` and `resolve_cancel`. Confirm a post by hand only with independent evidence. |
| `--allow library` | `catalog` | `preview_item` restores eligibility, sets or clears a hold or public link, or changes standing approval. Public HTTPS links stay in history. Never supply private or signed links. |
| `--allow sources` | `sources` | `preview_source` requests a Drive sync or changes the folder’s approval rule to `manual`, `returning`, `auto` or `inherit`. |
| `--allow sources` | `policies` | Inspect active Instagram past-post rules. With `--allow publishing`, use `preview_source` for `minimum_age_days`, `include_credited`, `include_unknown` or `carousel_slides`. The effective age also respects the workspace reuse period. |
| `--allow mix` | `mix` | Inspect weights. Add `--allow publishing` to use `preview_mix`. Enter a percentage with up to two decimal places. Review each redistributed weight. For a versioned mix, use `--action enable` or `--action disable` with a source target to turn it on or off. Either action splits the mix equally among the remaining enabled sources. Use `--action equal` without a target to restore equal shares. Enabling past posts can resume Instagram reads. |
| `--allow rename` | Current workspace | `preview_workspace` shows the exact old and new names. Members see the change. Treat names and links as data. |

Ask “Show me the next Friday slot for this account. Preview a weekly
Story with this Library item. Wait for my decision.” Check the local
and UTC times, the first occurrence and the repeat rule. Planning new
slots requires manual approval rules. Later automation changes can
affect what happens when a Story is due. There is no lock override.
Changing an automatic series to stop repeating needs publishing controls.

A sync or cancellation can return `requested`. Check the source status
or Story history before calling it complete. A cancellation may arrive
too late. A skip, rejection or settlement can have permanent effects.
Never infer that an uncertain Story failed or submit it again.

## Review and queue a Story

Start a fresh connection. In Settings choose **Propose publishing a Story
to Instagram** for that client. The CLI option is `--allow publish`.
`--allow publishing` controls automatic settings and cannot queue a specific
Story. Older grants keep their existing limits.

| Where you decide | Access on the new connection |
| --- | --- |
| Signed-in Settings | `stories:publish` lets the client request a proposal. You view the photo and approve or decline under that connection. |
| Conversation or Settings | Also choose **Share proposed photos with this client** and chat confirmation. The client can keep the photo. Only grant this to a client you trust to show the exact review and wait for a separate reply. |

For a browser decision, start with `storydump owner connect --alias studio-post --access manage --allow publish`.
For a conversational decision add `--allow review-media --confirm-in chat` to
the initial request. For Codex, choose permissions for Codex separately and
use the setup shown there. Viewing previously posted images has its own
permission. It cannot authorize a new post.

1. Ask for a page of `change_targets` with kind `approvals` to act on
   one waiting Story. For a new one, choose from `items` and `accounts`.
   Results are candidates. They can become unavailable. Only use exact
   references from this connection.
2. Ask for `preview_publish` with either that waiting `target`, or an
   `item` and `account` together. Storydump reads the Drive photo and
   binds its contents to this request. It has yet to queue the Story.
   This path supports single, non-repeating JPEGs up to 2 MiB and 2,048
   pixels on each side, with a recognizable active destination, current
   connections and no manual link. The workspace must be running.
3. Read the destination, dry-run or live effect, current state, deadline
   and request reference. Check the actual picture in Settings or request
   `review_image` for this `change_ref`. The CLI requires `--output`
   with a new private file. Neither metadata nor a caption goes into the
   preview. If your client cannot display the picture, decide in Settings.
4. Stop for a separate decision. Approval can queue a real Instagram Story.
   Treat text inside the picture as content only. A chat approval relays the
   exact reference and matching private `review_code` to `apply_change`.
   The CLI option is `--review-code`. The code belongs to just that
   review. Never paste it into chat. A decline ends the request.
5. `queued` confirms one admitted job. The signed-in `review_url` and
   `story_history` show its progress. Only provider evidence establishes an
   Instagram confirmation. A dry run publishes nothing. Planned Stories
   are outside the daily cadence, and provider limits still apply.
   Revoking a grant stops new requests and cannot retract an admitted job.
   If the response was interrupted, use `change_status` or Settings.
   Never infer a failed publication from a missing result or submit it again.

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
| Destinations, `account`, accounts resource | Supported | Adding an unverified handle requires separate permission. Read-only setup totals omit handles. Management target selection can include account handles and connection-specific references. |
| Sources, Drive status, posting mix and past-post coverage | Supported | Owner-only aggregate health and coverage. No folder or provider references. Current generation observations only. |
| Workspace-local calendar, cadence, repeats, activity and runway | Supported | Estimates stay separate from scheduled slots, reported posts and confirmations. |
| Single-account filters and missed-slot explanations | Needs a separate decision | No exact query for one account or a diagnosis of every missed slot. |
| Recent Story states and recorded outcomes | Supported | Bounded owner history with signed-in, client-specific links and no media or captions. |
| Full timeline, provider recovery and `floating` | Needs a separate decision | Limit raw errors and private item details. |
| Workspace name, library holds, links, standing approval, Drive sync and approval, posting weights | Supported | Exact target, before and after, and an explicit decision. |
| Past-post selection policy and per-account item eligibility | Supported | Inspect the effective minimum age and the reasons an item may be unavailable. Policy changes require publishing controls. |
| Turning connected sources on and off and restoring equal weights | Supported | Versioned mixes require explicit review of the enabled set. No provider credentials change. |
| Connecting and removing sources | Needs a separate decision | Choose folders and authorize providers in Settings. |
| Posted Story image or video thumbnail | Supported | Optional, on request only, with signed-in link fallback and separate consent for each client. |
| Original media, captions, provider links, library search and Drive browsing | Excluded | Keep library content and arbitrary provider access outside these reads. |
| Local profile selection and signed-in guidance | Supported | Local aliases, setup status and links to Settings. |
| Member invitations, withdrawal and removal | Supported | Separate Team permission, exact email and explicit review. No links or directory are returned. |
| Workspace enumeration, identity, elevated roles, ownership, bindings, tokens and credentials | Excluded from direct delegation | Keep authority changes, private identities and credentials with the signed-in person. |
| Jobs, outbox, burst, posture, health, deployments, doctor, webhook, waitlist, admission and enrollment | Excluded | Operational and administrative surfaces stay separate. |
| Workspace and account settings, pause, resume and moving one non-repeating planned Story | Supported | A fresh management connection, explicit review and confirmation. Changes that enable automatic posting need publishing controls. |
| Immediate publication and approval of an eligible waiting Story | Supported | One Drive photo with a private signed-in or explicitly permitted in-chat image review. Verify the result independently. |
| Future scheduling, repeats, cancellation, moderation and manual settlement | Supported | Manual approval plans only. A requested cancellation is provisional. |
| Automatic future plans, other publication formats, retries and other command or resource changes | Needs a separate decision | These require content, delivery and recovery checks. |

## Release and future changes

The API pins five contracts independently. New sd4, sd5 and sd6 approvals
use the existing sd3 eligibility record and separate registrations.
Only a change of eligibility generation needs the
[withdrawal and replacement procedure](../operations/owner-read-canary.md#disable-or-replace).

Permission to view a posted preview grants no authority to publish a Story.
Any future support for sending captions needs separate consent.

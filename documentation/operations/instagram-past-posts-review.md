# Instagram past posts: testing and operations guide

Instagram past posts lets a workspace reuse a connected professional account's own
past feed posts as a posting source, through the normal approval and publishing
workflow. It is **on in every process that holds its key ring**, with no record file
and no switch. Use the [capability checklist](#capability-checklist) before
offering connection, reuse, web review or publishing.

## How it switches on

The past-posts source runs in every process where `past_posts_activation.resolve` loads a whole
`PAST_POSTS_HMAC_KEYS` ring. The ring is required, not optional: it keys the tombstones
and deletion receipts the past-posts source cannot run without.

Without the ring, each composition root wires nothing; with it, each arms the
source. The worker's log says which: `instagram past posts: off (keys_missing)`
or `off (keys_invalid)`, or `instagram past posts: on (run=release-<first 12
hex of the commit>)`. The API writes that line to a module logger its process
does not emit, so the API's own log shows `telegram ingress: instagram past
posts on` or `off` instead.

The run is the release's own (`mix_conversion.release_run`). Each deploy's
source-mix conversion jobs and existing-account reconciliation jobs carry it, so a
deploy retries whatever an earlier one could not finish.

## 1. Test locally with fakes

**Run the full-composition gate.** It runs the real services over fake providers and a
throwaway PostgreSQL, from connecting an account to a posted story and on to the
deletion of what the past-posts source imported. The recipe is in
[`instagram-source-isolated-gate.md`](instagram-source-isolated-gate.md):
- a Linux machine;
- Python 3.12;
- PostgreSQL 15 in UTC on loopback port 65433;
- a test-only `ENCRYPTION_KEY`;
- a checkout with no `.env`.

The gate itself is `tests/scripts/test_instagram_source_gate.py`, run as
`python -m pytest -p tests.isolation_guard --isolated-provider-gate …`, with the
environment the recipe sets.

**The past-posts source's other gates** run on a throwaway database under the runtime roles, also
over fake providers. They are in `tests/scripts/`:
- `test_past_posts_lifecycle_gate.py`
- `test_past_posts_deletion_cleanup_gate.py`
- `test_meta_deletion_receipts_gate.py`
- `test_meta_identity_mapping_gate.py`
- `test_past_posts_reconciliation_gate.py`

Between them, they cover these properties:
- A source resolves only its own workspace and account grant.
- Off fences every producer, queued job, in-flight page commit and continuation.
- Disconnect, credential death, source removal, reconnect and workspace offboarding
  stop past-posts selection and fetching.
- Meta's data-deletion subject maps, through verified identity mappings, to a
  persisted receipt and status.

**The onboarding budgets** are checked against the committed manifests in
`tests/fixtures/instagram_onboarding/`. These are independent arithmetic expectations.
- **The fixtures:**
  - The ordinary fixture has three slides per carousel.
  - The carousel-heavy fixture cycles through 2, 3, 5, 10 and 20 slides, with mixed
    video, one empty carousel and one truncated page.
- **The sizes:** the defaults are 100, 500 and 2,000 posts. The 10,000-post case needs
  `RUN_ONBOARDING_10K=1`.
- **The ceilings** are counted in posts: `3N+64` Graph requests and `N+128` turns.
  Indexing makes zero CDN requests, downloads or decodes. Candidates, item exclusions
  and runway count files.
- **A disagreement** needs a review of the code and the arithmetic. A measured result
  never replaces a predetermined ceiling.

**What a green run does not show.** Every provider in these gates is a fake, so a pass
says nothing about Meta, Instagram's CDN, Cloudinary or Telegram; section 2 lists
what is still unproven against the real ones.

**`scripts/instagram_past_posts_probe.py` is not a test or a readiness check.**
- Every invocation without `--help` or `-h` returns a deterministic version-1 JSON
  refusal with `refusal_code: feasibility_probe_retired` and exit code 2; `--help` or
  `-h` prints its notice and exits 0. It accepts its options without using them.
- It reads no environment or credentials, opens no database connection, issues no
  provider requests and fetches no bytes.
- Past-posts reads need the current source, On state, grant and generation, with
  authoritative admission and return fences, all taken under database row locks. A
  read-only probe cannot take those locks.

## 2. What is still unproven

The key ring enables the code. Keep each offer closed until the
[capability checklist](#capability-checklist) has the evidence for it.
Any real check requires separate explicit owner approval.

1. **Meta access.** Verify the audience, permissions and approved use for
   each account class.
2. **Callback identity and cleanup.** Follow the
   [callback checklist](meta-callback-endpoints.md#callback-checklist).
3. **The Graph version.** Past posts and publishing share
   `META_GRAPH_VERSION`, which defaults to `v21.0`. Meta's
   [version table](https://developers.facebook.com/docs/graph-api/changelog/versions)
   lists January 21, 2027 as its expiry. Check the effective version and
   support through follow-up before each round. Stop at an unverified change.
   An upgrade needs separate publishing evidence on an owned account first.
4. **Fields and pagination on a real account:**
   - **Fields:** which are available (`media_url`, `like_count`, `comments_count`,
     `permalink`, `owner`, and `caption` under Instagram Login).
   - **Pagination:** complete time-bound and same-second pagination. Where only an
     ambiguous time-based next link is returned for a repeated timestamp, the adapter
     refuses instead of skipping unseen posts.
   - **`until` without `since`:** whether the edge accepts it, which the walk's
     empty-window probe depends on. The launch-date floor holds either way.
5. **The carousel edge.** Whether `children` returns all slides in one page at
   `limit=20`.
6. **The video derivation Meta receives.** Meta never fetches a video's source file: it
   fetches the transit store's story derivation, delivered as MP4 in the story frame.
   So the validator judges a past-posts video only on what the derivation keeps from it
   (its size against what the transit store takes, a well-formed self-contained
   container, its video stream, its duration, which is the container's or
   its longest stream's, and its frame rate). A container the walker cannot read
   whole, a stream `ffprobe` does not decode (`closed_decoders` names the decoders it
   declined, as it names them), a file with more streams than the probe opens (16, by
   the walker's count of tracks or at the probe's own stream bound, where an attached
   picture is one more), a probe fault whose words establish nothing about the bytes
   (`fault_exit_status`) and a duration nothing states are left to the derivation and
   recorded, never left pending. The
   transformation sets the video trim cutoff to 59.95 seconds
   and pins its codec (H.264 high profile, level 4.2), its audio (AAC at 48 kHz), its
   frame-rate range (23 to 60 fps) and its bit rates (12 Mbit/s for the video, 128 kbit/s for the audio), from the
   validation matrix (`media_validation.story_video_encoding`); its container layout is
   Cloudinary's. Confirm on an owned account what a derived video carries (an edit
   list, where `moov` sits, its audio channels) and that Meta accepts it.
7. **The transit store's real answers**, which the transit drain relies on:
   Cloudinary's Admin API fields, 404 as the only absence signal, destroy's
   `not found`, and the removal of the derived frame.
8. **Privacy review of what a deletion keeps.** The retention allowlist is in
   [`meta-callback-endpoints.md`](meta-callback-endpoints.md#what-a-completed-deletion-leaves).
   The [owner procedure](meta-deletion-review.md) covers held grants,
   verified no-match decisions and retained data. An unresolved upload still
   requires cleanup. Verify the evidence and the operator process before external reuse.

Keep observations private and free of account and post identifiers.

## 3. Turning it on

Set `PAST_POSTS_HMAC_KEYS` on both the API and the worker (step 5). There is nothing
else to set.

**Check each service.** Read each service's own line in its log:
- the worker: `instagram past posts: on (run=<run id>)` means it is on, and
  `instagram past posts: off (<reason>)` means it is not, the reason being
  `keys_missing` or `keys_invalid`;
- the API: `telegram ingress: instagram past posts on` means it is on, and
  `… off` means it is not. The API's line gives no reason, so when it reads
  `off`, check the ring set on the API service.

**What happens next, on its own:**
- **Conversion.** A workspace still on the folder-keyed posting mix is converted to
  the source-keyed one by a `convert_source_mix` job. A new workspace starts
  converted. Every release since the cutover speaks both mix protocols, so no older
  process is ever handed a mix it cannot read.
- **Existing accounts.** An account connected before the past-posts source was armed has no
  past-posts source. A `reconcile_past_posts_accounts` job verifies its identity with one
  `/me` read and adds its past-posts source **Off**. The owner switches it On on the
  posting-mix card in Settings.
- **New connections.** History is the History choice of the OAuth connect, and it
  defaults On.

**Once armed:**
- An Off past-posts source makes no history reads.
- The source-mediated status and the explicit preview reach a provider only in an
  armed process. Elsewhere, every past-posts thumbnail answers the placeholder's 404.

**Never remove the ring to pause reuse.** The API needs it for durable
deletion receipts and the worker needs it for cleanup. An owner can switch
an account's past-posts source Off on the posting-mix card.

## 4. Meta permissions and review

### Capability checklist

Copy this table **privately**. Make separate rows for Business and Creator,
app roles and independent customers, and each advertised media format. Cite
each source and label its evidence as code, guidance, simulation, owner
confirmation or an authorized observation.
Keep completed rows, decisions and recordings out of the repository. Never
collect tokens, payloads, identifiers or permission telemetry for this check.

| Capability | Login, class, audience, effective version | Requested scopes | Approved scopes and reviewed use | Confirmed grant | Evidence type and source | Date, responsible role, next recheck | Verdict and allowed wording |
|---|---|---|---|---|---|---|---|
| [Connection](../../src/services/target/ig_login_oauth.py) | | | | | | | |
| [Own-feed reuse](../../src/services/target/instagram_sync.py) | | | | | | | |
| [Web review](../../landing/src/components/dashboard/queue/queue-view.tsx) | | | | | | | |
| [Manual handoff](../../src/services/target/publish_cap.py) | | | | | | | |
| [Story publishing](../../src/services/target/instagram_graph.py) | | | | | | | |
| [Withdrawal and deletion](meta-callback-endpoints.md#callback-checklist) | | | | | | | |

Start at **unknown**. Mark a failed or disputed check **withheld**. Only
**proved** permits the corresponding wording. Require app clearance, a
confirmed grant and observed behavior for that use. Simulations alone never
qualify. If evidence lapses, withdraw the claim, keep cleanup running and
preserve each saved History choice.

### First rehearse with fakes

Label simulations throughout. Prepare a description, reviewer path and
captioned walkthrough for each permission, following [App Review](https://developers.facebook.com/documentation/instagram-platform/app-review).
These checks authorize no live action. Each real step, provider setting
change and submission needs separate explicit owner approval.

- [ ] Show Google sign-in, the intended workspace and Instagram consent.
  Explain each scope and the History choice **before** connecting. Verify the
  saved result on return, On and Off, a stale mix falling back to Off and
  [reconnect preserving the choice](../../src/services/target/connect_choice.py).
  Include cancellation, refusal and a different or superseded authorization.
- [ ] Walk a small feed, an empty feed and one with only recent posts. Check
  pagination ties, carousel children, attribution exclusions, images, mixed
  video, missing media URLs, preview fallback and no eligible results. Show
  the first regular review in the web Queue, including Skip and Reject.
  Distinguish manual posting, dry runs and optional API publishing.
- [ ] Rehearse wrong identity, partial, declined or unavailable permissions,
  a version change mid-trial and held deletion. Each must stop the affected
  offer and explain recovery. Use the [callback checklist](meta-callback-endpoints.md#callback-checklist)
  for disconnect, replay, cleanup and reconnect.

### Before any independent trial exchange

1. **Requested.** Check the actual app, mode, redirect, audience and login
   flow. [Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/)
   serves professional accounts without a linked Facebook Page. Storydump
   requests both `instagram_business_basic` for profile and media reads and
   `instagram_business_content_publish` for optional publishing, even with API
   publishing off. Its profile lookup omits account type. For a personal or
   unknown account, offer a sample and eligibility guidance only.
2. **Approved.** Hold the two-scope flow, even for manual use, until the
   owner verifies both permissions for the exact audience, class and use.
   [Standard Access](https://developers.facebook.com/documentation/instagram-platform/overview#access-levels)
   covers owned or managed accounts added to the app. Independent customers
   need Advanced Access. Check Business Verification, App Review or documented
   migrated access, and applicable [Tech Provider access verification](https://developers.facebook.com/docs/development/release/tech-providers/).
   Pilot size and an invitation change none of these requirements.
3. **Resolve discrepancies.** App Review lists `instagram_business_content_publishing`.
   [Business Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login)
   and the [permission reference](https://developers.facebook.com/documentation/development/permissions#i)
   use the name in the code. Verify the actual permission. The reference
   describes Business metadata and feed posting. Seek explicit confirmation
   for Creator use, selection from the connected account's own feed and
   Story-only publishing. Check current policy, reuse rights, indexing,
   review, temporary media, retention and deletion.
   Never stage invented feed posts or captions. A basic-only flow would need
   separate approval and fresh consent, refusal, reconnect and deletion tests.
4. **Bound the exercise.** Confirm authority to check the returned identity
   and a safe plan for an issued grant that cannot be saved. Stop if identity
   must be known before exchange and the flow cannot enforce it. Check the
   [effective Graph version](#2-what-is-still-unproven) through follow-up.

### Before recruiting anyone

Keep recruitment closed until each check passes. Fix any gaps and retest.

- [ ] On a phone and desktop, walk the rendered flow with fakes. Before Google,
  explain that one spot goes to the chosen sign-in and forwarding transfers
  the opportunity. Show eligibility and who posts before anyone joins.
  Test recovery from cancellation, a failed connection, a wrong-account
  invite or an admission email accepted without its link being saved.
  Record pass or fail privately.
- [ ] Reconcile setup, privacy, invitations, reminders and the README. Have
  the owner review disclosures about indexed metadata, temporary files,
  retained ledger records and already-delivered copies. Once proved, use
  “Connect a supported professional account. Choose whether to reuse eligible
  feed posts. Drive and Telegram are optional.”
- [ ] With a fake sender, exercise [reminder selection](../../src/services/target/activation_nudge.py)
  and [dispatch of already queued reminders](../../src/services/target/email_sender.py).
  Prove exclusion at both stages or render accurate worker emails for every
  reachable step. Check for misleading Drive requirements or automatic posting
  claims. Keep admission, invitation and verification mail independent.
  Disclose planned reminders. Record exposure so a prompted return cannot
  count as unassisted.

### One controlled check before wider access

Require separate owner approval for one screened, consenting independent
account, one recipient, workspace and destination. Specify permitted actions,
observations and stop conditions. Recheck eligibility at start, exchange
and commit. An app role proves only its path. Each grant proves only its case.
Keep wider access closed if any required check is missing or deletion is held.

- [ ] **Granted.** Verify both requested scopes on a fresh grant with the
  deployed client. The exchange checks the comma-separated `permissions`
  field on the same row as the short-lived credential and discards the list.
  Missing, partial or malformed evidence stops the connection before the
  long-lived exchange. Check the saved account separately. An earlier
  connection cannot prove a new grant or current provider access. Follow
  the [unsaved grant procedure](instagram-app-review.md#establish-the-scope)
  before deciding how to recover.
- [ ] **Operational.** Verify the use with that grant, including controls and
  deletion. A readable record can lack usable media. For discovery alone,
  limit wording to “Find eligible older posts and review on the web.”
- [ ] **Manual handoff.** The owner independently identifies the first offered
  asset, explains where and when to return and who posts, and reaches its
  usable original or an already-held usable copy on the intended device
  through a supported path. Record only path category and outcome, including
  missing, unusable or unknown. A preview or a member's Posted acknowledgment
  proves no handoff. Count a later choice separately as recovery. If the first
  fails, keep discovery wording and explain how to choose later. After proof
  use “Review on the web. You post in Instagram and mark it posted.” Posting
  and recording a real acknowledgment each require separate approval.
- [ ] **API publishing.** Require explicit opt-in, both permissions and a
  separately approved, owner-controlled check per class, version and format.
  Match the [publish receipt](https://developers.facebook.com/documentation/instagram-platform/content-publishing/)
  to the observed Story. Verify monitoring, cleanup and failure handling.
  Never retry an unknown publication automatically. Keep Creator Stories
  unavailable until eligibility is confirmed for this login and version,
  enforced per destination and independently demonstrated.
  [Facebook Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/)
  has its own Business-only Story rule.

## 5. The key ring

`PAST_POSTS_HMAC_KEYS` is one variable, read by `past_posts_activation.load_keys` in both the
API and the worker. Set it on both services: it is what arms the past-posts source.

**Shape.** `<version>:<base64url key>`, comma-separated, for example
`1:<key>,2:<key>`.

- A version is a positive integer of at most nine digits, and each appears once.
- A key is URL-safe base64 of **at least 32 bytes**: the `-` and `_` alphabet, with
  `=` padding optional but exactly right if present. Generate a fresh one with:
  `python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`.
- **The highest version is current.** It keys new tombstones and the fingerprint a new
  receipt stores. Every other version is kept to recognize what was made under it.
- One malformed entry refuses the whole ring (`keys_invalid`). An unset or empty value
  is `keys_missing`. There is never a partial ring.

**What the ring keys.**

- *Deletion receipts, in the API.*
  - A request's fingerprint is an HMAC-SHA256 under the key, over a domain prefix, the
    app identity and the signed payload segment. It is computed once per ring version,
    current first.
  - The receipt door stores the current one, and matches a replay against any version
    the instance presents. At most 16 versions count; a longer ring is cut to the
    current version and the newest others.
  - No payload, subject or secret is stored.
- *Tombstones, in the worker.*
  - A deleted post's item identity is kept as an HMAC of its parent media id under the
    current version.
  - Landing an observation computes the digest under every version a tombstone of that
    workspace uses.
  - A version missing from the ring refuses the landing
    (`past_posts_tombstone_key_unavailable`) rather than quietly minting a new item.

**Rotating.**

1. Generate a new key and give it the next version number. Add it to the ring and
   **keep every older version**. Never remove, renumber or roll back a version while
   rows hashed with it live: a tombstone row naming it, or a receipt still inside its
   replay window. There is no re-key job, so a retired tombstone version stays.
2. Put the same ring on the API and the worker in one release.
3. Mind the split. The current version is simply the highest, so an instance holds the
   new key as current the moment it loads the ring; there is no separate promote step.
   - The risk: a retry can reach an instance still on the older ring. That instance
     cannot match a receipt another instance first stored under the new version, so it
     records a second receipt for the same request. That breaks the rule that an exact
     retry replays one receipt.
   - The reverse order is safe, because the newer ring still holds the older version.
   - Keep the window in which both rings answer as short as the deployment allows, and
     do not start it while a Meta deletion request is in flight.

**With no keys.**

- The API's data-deletion route answers with the plain receipt: no error and no 503.
  The API returns a 16-hex code without logging or storing it,
  and its status page says only that the request was received.
- The worker parks `meta_deletion_cleanup`, which needs the ring.
- The past-posts source does not arm.
- A ring that does not parse is not an error at boot. It loads as none, and the
  compose line names `keys_invalid`.

With the ring, the past-posts source is armed, the data-deletion receipts are durable, and the
worker runs their cleanup. Without a transit
store (`CLOUDINARY_*`), the cleanup asks the provider nothing and completes only scopes
that hold no unresolved upload.

## 6. Limits

**What to tell an owner.**
- **The connection.** The workflow uses the account's existing Instagram Login
  connection. It needs no Facebook Page and no Facebook Login grant. Only the connected
  professional account's own feed media is in scope.
- **The mix.** An owner chooses how much of the posting mix comes from eligible past
  posts. The existing approval, manual-publishing and API-publishing workflow applies.
- **The default rules:**
  - Default shares are equal across enabled sources: 100% / source count.
  - Every supported post that passes the configured age, attribution and repost rules
    is eligible; engagement does not rank posts.
  - The initial minimum age is max(90 days, repost TTL + 1 day).
  - Credited and unknown attribution are separate opt-ins, and the default excludes
    both.
  - A change in source membership resets the mix to equal.
  - All sources may be Off.
- **Destinations.** Origin-only destination use is a v1 policy on a separate assignment
  relation. Saved policy and media identity survive later settings or cardinality
  expansion.

**Set accurate expectations.**
- **Coverage.** Meta exposes at most the newest 10,000 feed posts. Stories are not part
  of the past-posts source, and a scan is not a full historical backup.
- **Carousels.** Each carousel slide is its own item, identified by that slide, with its
  own repost lock. The source policy defaults to all slides, and can select only the
  first slide. Slides are ordinary items in the rotation.
- **Restricted media.** Copyright or licensed-audio restrictions can omit a media URL,
  even on the account's own post. Such an item is unavailable for reuse.
- **Likes and comments** can be unavailable. Missing values do not mean zero.
- **Videos.** A candidate video is checked when its story is prepared: a video at least
  3 seconds long, at 23 to 60 frames a second where its file states a rate, in a
  well-formed MP4 or MOV that `ffprobe` can read, is `supported`. A clip
  longer than the encoder's cutoff is trimmed at that cutoff, currently
  59.95 seconds. The card reads the cutoff from the selected slide's validation
  capture, which a staged video keeps across encoding changes. A delivery URL
  minted later requests the encoder's settings at that time. Meta receives the
  transit store's derivation. The source file's edit lists, `moov` position,
  codec settings and audio settings are left to the derivation.
- **Captions and attribution.** Instagram Login can return a caption, but not for every
  post or grant. Credit detection cannot be promised, and attribution can be unknown.
  Excluding unknown attribution can leave a past-posts source with no eligible items.
- **Duplicates.** Stable post IDs deduplicate retries and rescans. They do not match
  image bytes across Drive and Instagram, or separately uploaded copies of the same
  photo.

**What the past-posts source reads.** Every read is a
`GET https://graph.instagram.com/<version>/...`, with the following properties:
- it carries the connected account's own Instagram Login token in an `Authorization`
  header;
- it goes through the egress floor, without redirects;
- it uses the application's shared Graph version. The adapter is
  `src/services/target/instagram_past_posts_adapter.py`.

| Request | Fields | When |
|---|---|---|
| `<account id>/media` | `id,media_type,media_url,timestamp,permalink,like_count,comments_count`, with `since`/`until` (Unix seconds, 90-day windows), `limit` (25 as composed) and an `after` cursor held in memory only | the metadata-only walk |
| `<media id>` | the listing fields plus `owner`; `caption` too when enriching a parent (a refusal of the field is retried without it and the post is `unknown`) | re-reading an interrupted parent; enrichment |
| `me` | `id,user_id` | only when a post's `owner.id` is not the stored account id, to prove the mapping with the same token |
| `<media id>/children` | `id,media_type,media_url`, `limit=20` | enriching or selecting a carousel; the walk itself defers it |
| `<media id>` | `id,owner,media_type,media_url` | a selected post, when its bytes are needed for a card or for publishing transit |
| `<media id>` | `id,owner,media_type,media_url,thumbnail_url` (a child: `id,media_type,media_url,thumbnail_url`) | an explicit preview: at most two lookups |

Nothing else is read: no stories, comments, insights, follower data or messaging, and
no Facebook Login permission. A turn makes at most 20 Graph requests and observes at
most 100 parents.

**Indexing is metadata-only.** The sync uses the adapter in its `metadata_only` mode,
and makes **zero CDN requests, downloads or decodes**.
- The walk does not read carousel children. It records the post as available with
  `incomplete_observation`, until a helper turn enriches that parent by id, which is
  still Graph-only.
- A listing's `media_url` is read only to learn that a media file exists. It is never
  retained: an observation carries no URL, caption, handle or cursor.

**What the index keeps per post:**
- the parent media id;
- the returned slide count, and whether it is complete;
- an internal grouping UUID;
- the original UTC time;
- the permalink, only when it is an `instagram.com` post URL;
- the like and comment counts (nullable);
- the attribution state (`credited`, `not_detected` or `unknown`) with the detector's
  version; the caption itself is never stored;
- the post's availability and its reason.

A separate asset row per file keeps the slide id, position, kind, availability, item
link, generation and revision, and its validation evidence.

**Coverage rules for a walk:**
- A children response with more pages keeps its returned slides, records incomplete
  coverage, and makes no second request.
- At sync, only a complete response that lists slides can retire a missing slide,
  and only on the second such response that lacks it. The first one keeps the slide
  out of the draw (its item `missing`, its asset `unlisted`), and a later response
  that lists it brings it back. A response that lists no slides proves nothing. A
  slide excluded as unsupported, never drawn, retires on the first.
- No response retires a slide a live story holds: the story's own fetch judges it,
  by its own rule (below). The exception is a source that takes only each post's
  first slide. A kept slide would no longer be first, so its story could never
  fetch it, and the response holds it out like any other.
- A listing capped or windowed this way never proves a post was deleted
  (`checkpoint_whole` is false).

**Bytes are fetched only for a selected item or an explicit preview.**

- **A selected item.** Its bytes are read twice: to prepare its approval card, and
  again for publishing transit. Each read first makes a fresh Graph lookup, and retries
  once if the CDN link proves expired.
  - The card's read runs in the story's own `prepare_past_post` job, on the worker's
    `media` lane, never in the prompt sweep. A refusal that proves nothing, or a
    check of the file that could not finish, is tried again after a wait that
    doubles from 30 s to 15 min. The story parks for review
    with its evidence on a proven refusal, on its eighth try, or when a download could
    no longer finish within an hour of its slot.
  - The CDN request never carries the Instagram token. It goes only to
    `*.cdninstagram.com` or `*.fbcdn.net`, over HTTPS.
  - The real validator judges the bytes before a card or any publishing effect.
  - A carousel selection follows the children's pages, with the same fields and
    limit, until the captured slide is listed or the list ends, up to 20 slides, and
    finds the slide by id. A slide missing from a complete read is read again: the
    parent and its children, a second time. It is retired only when both reads are
    complete, list the same slides, hold at least one slide and fewer than the
    indexed count, and the parent still answers. Anything else, a truncated response
    included, is a change, tried again on the job's waits, and it never substitutes
    another slide.
- **A preview** is its own bound: at most two Graph lookups and one CDN download of at
  most 2 MiB, none of them retried. A video's preview is its Graph `thumbnail_url`
  image, never the video file.
- **Nothing is mirrored.** Bytes live in memory and, for publishing, as a staged transit
  copy destroyed after the post. There is no past-posts-wide validation queue.

**After a Meta deletion request,** what remains is the retention allowlist in
[`meta-callback-endpoints.md`](meta-callback-endpoints.md#what-a-completed-deletion-leaves).

## Official references

- [Instagram Login setup](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started)
- [Media fields and Login permissions](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media)
- [User media limits and time pagination](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media)
- [Graph pagination](https://developers.facebook.com/docs/graph-api/results/)
- [Instagram changelog, including its media URL changes](https://developers.facebook.com/documentation/instagram-platform/changelog)
- [Developer policy](https://developers.facebook.com/devpolicy/)
- [Graph versions and availability](https://developers.facebook.com/docs/graph-api/changelog)

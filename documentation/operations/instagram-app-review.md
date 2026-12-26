# Instagram App Review for Storydump

Use this checklist to assemble a private review packet for the web app. It
does not authorize a live trial, an account change, a recording, a declaration
or a submission. Keep the release on hold wherever evidence is missing.

## Establish the scope

1. Match the Instagram Login client used by the release to the product in the
   [setup guide](../guides/instagram-login-setup.md). Check the exact web
   redirect, both [Meta callbacks](meta-callback-endpoints.md), the privacy
   and data deletion instructions, terms, app icon and support contact.
   Open [Privacy](https://storydump.app/privacy),
   [Terms](https://storydump.app/terms) and
   [Sign in](https://storydump.app/login) signed out. Compare the published
   privacy text and the connection dialog with the build being recorded.
2. Choose the access level for the actual audience. Meta distinguishes
   testing with owned or managed accounts from serving other businesses.
   For the latter, the business owner must confirm the
   [Tech Provider classification](https://developers.facebook.com/docs/development/release/tech-providers/)
   before any irreversible declaration. Track business verification,
   access verification if required, and approval of each permission
   separately. A published app or an accepted tester role proves none of these.
3. List the two scope strings from `REQUIRED_SCOPES` in
   `src/services/target/ig_login_oauth.py`. Cross-check the dashboard and
   [Instagram Login reference](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login/).
   For each scope record the requested use, actual grant, observed API
   result, test counter and Advanced Access decision separately. A redirect
   back to Settings alone cannot establish what was granted. Check the
   deployed build, login type and effective Graph version for each use.
   Recheck with fresh evidence if any of them changes.
4. Confirm the evidence path before arranging a recording. Meta's
   [permission reference](https://developers.facebook.com/docs/permissions/)
   asks for a captioned feed photo with hashtags. Its
   [publishing guide](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing/)
   describes Stories. Storydump publishes Stories only. Verify that Meta
   accepts the Story walkthrough and the optional use of existing feed media.
   If a feed demonstration is mandatory, hold submission. Never stage a feed
   post or present a Story as one.
5. Verify a fresh connection and reconnect on the intended client. The
   exchange checks the `permissions` on the issued grant, text with commas
   or a list, before requesting a long-lived credential. If either
   permission cannot be confirmed, the attempt stops. The list is never
   stored. Agree on a recovery plan for an issued but unsaved grant before
   any live consent.
   Check the affected account and shared access independently. A local
   refusal leaves provider access uncertain. Do not revoke automatically.

## Rehearse reviewer access

Check whether the Website platform is configured and the private reviewer
instructions are visible. Treat any missing setup as a separate owner action.
Never supply Instagram login credentials to reviewers.

The owner needs an isolated workspace, dedicated reviewer sign-in, and
an eligible Instagram Business test account with one rights-cleared feed
item. Exclude real customers, shared destinations, linked team chats and
automatic approvals. Confirm that a connection cannot trigger unplanned
delivery. If isolation is uncertain, stop before connecting anything.

Check [source eligibility](instagram-past-posts-review.md#6-limits) against
**Settings › Publishing › Posting mix › Past posts settings**. The default
minimum age is the greater of 90 days and the repost lock plus one day.
Credited and unknown attribution are excluded by default. Choose a supported
item without a manually added link that can go back to its original account.
A newly created post or an item visible in the library can still be ineligible.

1. Arrange an isolated reviewer identity with admin access to the test
   workspace. Rehearse in a clean browser. An existing member can open
   [Sign in](https://storydump.app/login) and choose **Continue with Google**.
   For a pending admin invitation, open the private invitation link first,
   choose **Sign in to continue**, sign in and choose **Accept invitation**.
   Complete any mailbox check in the same browser. A waitlist entry or
   admission alone does not grant access to that workspace.
2. Select the test workspace if asked. Verify that only the intended data
   is visible and the reviewer is an admin or owner. A member cannot connect
   Instagram. Keep normal admission and sign-in controls in place. An expired
   link or any dependence on the owner's inbox blocks review.
3. Document the path for the exact build and the reviewer arrangements in
   Meta's designated private fields only. Keep all credentials and one-time
   links out of recordings, guides and evidence notes. Stop if Google, the
   workspace or Instagram consent needs the owner's intervention. Reserve
   a separate first-connect fixture so a reviewer can repeat the walkthrough
   after recording without inheriting a previous grant.

## Record one walkthrough per permission

Follow [Meta's Instagram review guide](https://developers.facebook.com/docs/instagram-platform/app-review/)
and [submission guide](https://developers.facebook.com/docs/app-review/submission-guide/).
Use legible English UI, captions for non-obvious transitions and silent
1080p or higher video. Show the login entry, consent and the outcome for
each requested use. Exclude browser query strings, personal information and
customer media. A locally simulated walkthrough is only a rehearsal.

### `instagram_business_basic` — account identity and optional history

- From **Settings › Connections › Instagram accounts › Connect Instagram**, show **Use my past posts
  as a content source** and the privacy link when offered. For a new account,
  the switch defaults on when shown. Show **Continue to Instagram**, choose
  the intended professional account and demonstrate consent. Verify its
  identity in **Connections** and check **Settings › Publishing › Posting mix**.
- In **Library**, set **Provider** to **Instagram past posts**, choose **Apply filters**,
  then **Show preview** on an eligible item from the connected account. Explain
  the source settings. Describe the profile
  read and optional imports, including engagement counts and credit checks.
  The purpose is selecting content to reuse as Stories. Include that use in
  the review even when automatic publishing is off.
- On a separate new account, explicitly switch past posts off before
  continuing. Verify Off in **Posting mix** and no imports. If history
  is unavailable, a new account gets no history source or saved choice.
  Record that separately and, when the switch is available, repeat the Off
  check with another never-connected account. Reconnecting preserves a saved
  choice and does not offer a new one.
  If consent is refused, the account differs or the source stays off due to
  a concurrent edit, resolve that outcome before claiming a successful import.

### `instagram_business_content_publish` — publishing a Story

A live demonstration publishes real content. It requires separate approval
for the exact account, media and timing. Without it, **stop here**.

The evidence should show consent, the same rights-cleared item, its intended
destination, **Approve** in **Queue** for an item awaiting approval,
and the completed Story on that account. For an authorized live exercise,
verify **Post to Instagram for me** is on, **Dry Run Mode** is off, and
**Approvals** is set to **Ask every time**. Rule out source or item overrides,
other pending work and unintended activity from the schedule.

An imported post only appears in **Queue** when selected for a Story. In the
isolated workspace, wait for a scheduled check to select the intended item.
Alternatively, with separate scheduling approval, the owner can choose
**Schedule…** in **Library**. Verify the destination, **When** and time zone.
Leave repeat off. Scheduling can notify connected groups and applies approval
rules at the due time. Refresh **Queue** when due, match the exact item and
verify it is awaiting approval. Recheck pause and the effect shown in Queue
just before the approved decision. Stop if any detail differs.

Record
the result of container creation, readiness and `media_publish` without
identifiers. A queued item, container alone, dry run or manual mark as posted
cannot establish API delivery. An uncertain provider result requires
reconciliation before any retry.

## Demonstrate data handling

- Check [legacy account mappings](meta-deletion-review.md#before-rollout)
  before treating a receipt as evidence of deletion. Resolve historical gaps
  independently. Replaying a request only looks up the original scope.
- Reconcile the [past-posts inventory](instagram-past-posts-review.md) and
  [retained records](meta-callback-endpoints.md#what-a-completed-deletion-leaves)
  with the actual deployment. The privacy owner should confirm purposes,
  service providers, access, retention periods, exceptions, request handling
  and any government-request answers before making attestations.
- Use a separately approved disposable fixture for each provider check.
  Confirm that Meta's signed subject matches the identity obtained at login.
  Record only whether it matched. Demonstrate deauthorization, reconnect
  and deletion independently. Require evidence that
  [deauthorization](meta-callback-endpoints.md#deauthorize-in-detail)
  revoked the intended local grant. An unmatched or ambiguous request can
  return HTTP 200 with the grant still active.
- For [deletion](https://developers.facebook.com/docs/development/create-an-app/app-dashboard/data-deletion-callback),
  follow the [owner review procedure](meta-deletion-review.md). Start with a
  known import and an unrelated control. Follow the returned link privately.
  Require evidence that the request matched, the import and any staged copy
  were removed, retained records were reviewed, and the control survived.
  Verify removal of the matching current local grant separately from provider
  withdrawal. Confirm the same link stays open until the last scope is
  resolved. A receipt alone cannot establish a match. A held request,
  unresolved storage removal, or lack of a reviewed process for exceptions
  blocks sign-off. Keep links, callback data and confirmation codes out of
  the evidence.
- Compare the full data associated with the subject against Meta's deletion
  expectations. For every retained category, document its basis and deletion
  path or require remediation before review. Scope-limited import cleanup
  alone cannot substantiate a claim that every associated record is erased.

## Before submission

The owner checks for a successful call per permission within the preceding
30 days and waits for the dashboard to reflect the tests. Record the date,
build and redacted result. Refresh stale evidence after changes. Confirm that
all requested declarations have support and both recordings match the
reviewer instructions. Keep the dedicated test setup available for the review
period. Plan a separate owner-authorized cleanup of access, media, grants and
remaining copies after review. Submission and publication each require their
own decision.

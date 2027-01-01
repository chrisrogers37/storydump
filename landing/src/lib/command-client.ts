import type { ApprovalPosition } from "./approvals";
import { callBff, postJson } from "./bff";
import { INVITING_CLOSED_COPY } from "./invitations";
import { dayLabel } from "./not-before";
import { refusalFacts, type RefusalFacts } from "./refusal-facts";
import { notAuthenticatedCopy, replayedCopy, unreachableCopy } from "./refusal-copy";
import type { RepeatRequest } from "./repeat";
import { dateInZone } from "./zoned-dates";
/**
 * The browser's one door to the command route (#1057/#1063).
 *
 * The route takes an entity-less command; this is what a control calls. It
 * exists so the identity rule below is held in ONE place rather than
 * re-derived at each call site: four Settings controls each minting their own
 * key would be a surface with two dialects.
 *
 * ## The identity rule, and why it is structural rather than careful
 *
 * `submission_id` is minted HERE, per call, and cannot be supplied by the
 * caller. That is deliberate: the key is a client-generated UUID per submit,
 * and a caller-supplied id is one a component can hold in `useState` and reuse
 * across every save for the life of a mount. The failure that would cause is
 * the one a content-hash key causes too, and it is invisible:
 *
 *   enhanced -> simple   key K, content simple   → applied
 *   simple   -> enhanced key K, content enhanced → 409, the port refuses it
 *   enhanced -> simple   key K, content simple   → 200 `replayed`, NOT executed
 *
 * The third call reports success and writes nothing. Minting inside the
 * function makes that sequence unrepresentable rather than merely discouraged.
 *
 * A retry of the SAME attempt keeps the id. Planning a Story is the one command
 * that has a retry (`submitScheduleItem`), and it arrives as a function that
 * closes over the body already sent, so the id cannot meet other content.
 *
 * ## `replayed` is a failure here, not a success
 *
 * The port answers a same-key/same-body call with HTTP 200 and
 * `{"outcome":"replayed"}` — acknowledged, deliberately NOT executed
 * (`app.py:247-250`). For an intent command that is the correct, harmless
 * answer: the row already moved. For a settings write it is the harm above
 * exactly — "the user sees a success and the setting does not move, and the UI
 * takes the blame."
 *
 * With a fresh id per call it is unreachable. So it is reported as a failure
 * rather than smoothed over: if it ever arrives, the identity rule above has
 * broken, and the one thing the user must not be told is that their change
 * was saved. To a retry it says something else: the first try ran.
 */

export type SubmitResult =
  | { ok: true; data: Record<string, unknown> }
  | { ok: false; error: string; status: number; facts?: RefusalFacts };

/**
 * The reason string for a `replayed` answer. Its own code, not folded into a
 * generic failure: on a first try it means the write did not happen AND the key
 * mechanism is wrong, which is a different remedy from a refusal by the port.
 */
export const REPLAYED_ERROR = "unexpected_replay";

/** The one path spelling for a command. The queue imports this rather than re-typing it. */
export function commandPath(workspaceId: string, command: string): string {
  return `/api/workspaces/${workspaceId}/commands/${command}`;
}

/**
 * POST one command for a workspace, with a fresh submission identity.
 *
 * Returns a typed result rather than throwing. A thrown error would arrive at
 * a component's `catch` beside genuine network failures, and "the port refused
 * this value" and "the browser could not reach the app" want different
 * sentences.
 */
export function submitCommand(
  workspaceId: string,
  command: string,
  body: Record<string, unknown> = {},
): Promise<SubmitResult> {
  return send(commandPath(workspaceId, command), withSubmissionId(body));
}

/**
 * The id rides in the body because that is where the route's
 * `submissionCommand` spec reads it; the route derives the header from it
 * and the browser never sets `Idempotency-Key` itself.
 */
function withSubmissionId(body: Record<string, unknown>) {
  return { ...body, submission_id: crypto.randomUUID() };
}

async function send(path: string, submission: Record<string, unknown>): Promise<SubmitResult> {
  const result = await callBff(path, postJson(submission));

  if (!result.ok) {
    // THE ONE CALLER THAT READS TWO KEYS, spelled out rather than pushed
    // into `callBff`. The port's 4xx carry `{"error": …}` and its 409s carry
    // `{"reason": …}`; `callBff` reads the first and falls back to
    // `http_<status>`. Re-deriving here keeps the precedence explicit
    // (`error`, then `reason`, then whatever `callBff` already decided)
    // instead of inferring it from the fallback string, which would
    // misread a route that legitimately answered `{"error": "http_409"}`.
    //
    // The last arm is `result.error`, NOT a re-synthesised `http_${status}`:
    // a thrown `fetch` has no body at all and `callBff` answers it
    // `unreachable` at status 0, which `settingsRefusalCopy` has a sentence
    // for. Rebuilding the string here would spell that case `http_0` and
    // drop it through to the generic refusal.
    const error =
      typeof result.body.error === "string"
        ? result.body.error
        : typeof result.body.reason === "string"
          ? result.body.reason
          : result.error;
    // Re-checked with the route's own allow-list, so the browser holds nothing
    // the list would not pass, whatever arrived.
    const facts = refusalFacts(result.body.facts);
    return facts
      ? { ok: false, error, status: result.status, facts }
      : { ok: false, error, status: result.status };
  }

  if (result.data.outcome === "replayed") {
    return { ok: false, error: REPLAYED_ERROR, status: result.status };
  }

  return { ok: true, data: result.data };
}

/**
 * Submit a `settings_change`. The port owns which keys are legal and refuses
 * an unknown one BY NAME (`workspaces.py:466`), so nothing here re-states the
 * allowlist — a second copy is one that can disagree, and this is the copy
 * that would go stale.
 */
export function submitSettingsChange(
  workspaceId: string,
  settings: Record<string, unknown>,
): Promise<SubmitResult> {
  return submitCommand(workspaceId, "settings_change", { settings });
}

/** Rename the workspace. `submitCommand` mints the submission id. */
export function submitRenameWorkspace(workspaceId: string, name: string) {
  return submitCommand(workspaceId, "rename_workspace", { name });
}

/**
 * Start offboarding (#1127). The intent rides in the body because the port
 * requires it stated; the dialog that gathered it is the caller's.
 */
export function submitOffboardWorkspace(workspaceId: string) {
  return submitCommand(workspaceId, "offboard_workspace", { confirm: true });
}

/** Restore a workspace inside its grace window (#1185). */
export function submitRestoreWorkspace(workspaceId: string) {
  return submitCommand(workspaceId, "restore_workspace");
}

/**
 * Remove a destination: `disable_account`. The
 * schedule stops, the Instagram credential is revoked, posts waiting for
 * approval are cancelled; connecting the same account again brings it back.
 */
export function submitDisableAccount(workspaceId: string, accountId: string) {
  return submitCommand(workspaceId, "disable_account", { ig_account_id: accountId });
}

export function disableAccountRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be an admin of this workspace to remove a destination.";
  }
  switch (reason) {
    case "not_found":
      return "That destination is no longer here. Reload the page.";
    case "illegal_transition":
      return "That destination was already removed. Reload the page.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
  }
  return "Could not remove that destination. Nothing changed — try again shortly.";
}

/** The warning a planned story's answer carries when no chat can receive notifications (the vocabulary's `NO_PUSH_BINDING`). */
export const NO_PUSH_BINDING = "no_push_binding";

/** How far ahead a story may be planned, in days (the vocabulary's `PLAN_HORIZON_DAYS`). */
export const PLAN_HORIZON_DAYS = 365;

export type SchedulePlan = {
  accountId: string;
  itemId: string;
  /** The date and time a person picked, as typed: no offset; the port reads it in the account's zone. */
  localAt: string;
  /** Only when the person chose to override a lock the port said can be overridden. */
  overrideLocks?: boolean;
  /** How it repeats (#485); absent or null for a one-off. The chosen time is the first occurrence. */
  repeat?: RepeatRequest | null;
};

/** A plan's answer and, once a try got none, `retry`: the same submission again, which the port runs once. */
export type ScheduleResult = SubmitResult & { retry?: () => Promise<ScheduleResult> };

/** A status that is no answer from the port, so the command may have run: the network or a server failed. */
export function unanswered(status: number | undefined): boolean {
  return status === 0 || status === 408 || (status !== undefined && status >= 500);
}

/**
 * Plan one item onto one account at a wall time (#1413). The time
 * rides as typed, because the port reads it in the account's zone, never the
 * browser's.
 */
export function submitScheduleItem(workspaceId: string, plan: SchedulePlan): Promise<ScheduleResult> {
  const submission = withSubmissionId({
    ig_account_id: plan.accountId,
    media_item_id: plan.itemId,
    local_at: plan.localAt,
    ...(plan.overrideLocks ? { override_locks: true } : {}),
    ...(plan.repeat ? { repeat: plan.repeat } : {}),
  });
  async function attempt(again: boolean): Promise<ScheduleResult> {
    const result = await send(commandPath(workspaceId, "schedule_item"), submission);
    if (result.ok) return result;
    if (again && result.error === REPLAYED_ERROR) return { ok: true, data: { outcome: "replayed" } };
    // A try that got no answer may have planned the Story, whatever a later one is told.
    return again || unanswered(result.status) ? { ...result, retry: () => attempt(true) } : result;
  }
  return attempt(false);
}

/**
 * Each lock kind as the clause that finishes a refusal, keyed by the
 * vocabulary's `BLOCKING_LOCKS` and `WARNING_LOCKS` (`wire-contract.test.ts`
 * holds the keys equal). `skip` and `reject` are a person's answers to an
 * approval card and `recent` is the repost lock an account gets when the item
 * posts there. `seasonal` is the day a person set in the Library. Nothing
 * writes the other two, so they say only what the item is marked.
 */
export const LOCK_CLAUSES: Record<string, string> = {
  skip: "it was skipped recently",
  recent: "it was posted on this account recently",
  reject: "it was rejected",
  unsupported: "it is marked unsupported",
  hold: "it is on hold",
  seasonal: "it has a Not before date",
};

/** The kinds Schedule asks about and can go past. Every other one stops it. */
export const WARNING_LOCKS = ["skip", "recent"];

/** `item_<state>`: the item itself is what is in the way. */
const ITEM_GONE_CLAUSE = "it is no longer available";

/** Except an item Instagram cannot post, which is still in the library: the remedy is another item. */
const ITEM_UNSUPPORTED_CLAUSE = "Instagram can't post it";

const RECONNECT = "its source's Instagram access needs reconnecting";
const REINDEX = "it is waiting to be indexed again";
const NO_SOURCE = "its source is not available";
const UNCHECKED = "its media could not be checked";

/**
 * Each reason an item can't be chosen (`fn_source_asset_suitability`) as the
 * clause that finishes a refusal, here and on the Library's cards.
 */
export const REASON_CLAUSES: Record<string, string> = {
  live_intent: "it is already waiting to post on this account",
  too_recent: "it is newer than its source's minimum age",
  slide_not_first: "its source uses only the first slide of each carousel",
  credited_excluded: "it credits another account, and its source leaves credited posts out",
  attribution_unknown: "who made it is unknown, and its source leaves such posts out",
  unsupported: "its format can't be posted as a Story",
  unavailable: ITEM_GONE_CLAUSE,
  identity_conflict_or_deleted: ITEM_GONE_CLAUSE,
  not_found: "it is no longer in the library",
  source_off: "its source is Off",
  source_unavailable: NO_SOURCE,
  past_posts_not_activated: NO_SOURCE,
  unsupported_source_policy: NO_SOURCE,
  destination_not_allowed: "its source isn't used for this account",
  origin_unavailable: RECONNECT,
  generation_unavailable: RECONNECT,
  credential_unavailable: RECONNECT,
  awaiting_reobservation: REINDEX,
  validation_pending: REINDEX,
  helper_unavailable: UNCHECKED,
  asset_unavailable: UNCHECKED,
};

type NextSteps = [step: string, reasons: string[]][];

/** What Settings can change about a reason, for an item and for a Story that already waits. */
const SETTINGS_STEPS: NextSteps = [
  ["An owner or admin can change that in Settings, under Posting mix.",
    ["source_off", "slide_not_first", "credited_excluded", "attribution_unknown"]],
  ["An owner or admin can reconnect it in Settings, under Connections.",
    ["origin_unavailable", "generation_unavailable", "credential_unavailable"]],
  ["An owner or admin can check it in Settings.", ["source_unavailable"]],
];

const CHECKED_LATER = ["awaiting_reobservation", "validation_pending", "helper_unavailable", "asset_unavailable"];

/** What to do about a reason, where another item is not the only way on. */
const NEXT_STEPS: NextSteps = [
  ...SETTINGS_STEPS,
  ["Try again later.", CHECKED_LATER],
  ["Choose an older one.", ["too_recent"]],
  ["Choose another account, or another item.", ["destination_not_allowed"]],
];

function nextStep(steps: NextSteps, why: string): string | undefined {
  return steps.find(([, reasons]) => reasons.includes(why))?.[0];
}

/**
 * The clauses for a Story that already waits. Only such a one has a post that can
 * have changed since it was made. The account it is for was chosen with it, so a
 * refused account is one that can't be used now.
 */
const STORY_REASON_CLAUSES: Record<string, string> = {
  ...REASON_CLAUSES,
  selected_asset_changed: "the post it comes from has changed on Instagram since this Story was made",
  past_posts_revalidation_required: "the post it comes from needs another check",
  destination_not_allowed: "it can't be used for this account right now",
};

const STORY_SETTINGS_STEPS: NextSteps = [
  ...SETTINGS_STEPS,
  ["An owner or admin can check the account and the source in Settings.", ["destination_not_allowed"]],
];

const OLD_ENOUGH: NextSteps[number] = ["Wait until it is old enough", ["too_recent"]];

/**
 * Each Queue button that needs the item: what the item can't be, the other way on,
 * and what can pass by itself. Another try never helps Approve: once a Story's card
 * is out, its file isn't checked again until the Story is approved.
 */
const STORY_BUTTONS: Record<"approve" | "reschedule", { cannot: string; instead: string; waits: NextSteps }> = {
  approve: { cannot: "posted", instead: "skip this Story", waits: [OLD_ENOUGH] },
  reschedule: {
    cannot: "scheduled",
    instead: "cancel this Story and schedule another item",
    waits: [["Try again later", CHECKED_LATER], OLD_ENOUGH],
  },
};

/**
 * Why a Story that waits can't be approved or moved (`media_unsuitable`): its item
 * can't be used any more. The reason is the Library's, and the next step is one the
 * row offers. A reason with no words here asks for no other try.
 */
export function storyItemRefusalCopy(
  button: keyof typeof STORY_BUTTONS,
  facts: RefusalFacts | undefined,
): string {
  const { cannot, instead, waits } = STORY_BUTTONS[button];
  const why = facts?.source_reason ?? "";
  const locks = why === "locked" ? facts?.in_the_way : undefined;
  const clauses = Object.hasOwn(STORY_REASON_CLAUSES, why) ? [STORY_REASON_CLAUSES[why]] : lockClauses(locks);
  const wait = locks?.join() === "reject" ? "Allow it again in the Library" : nextStep(waits, why);
  const step = nextStep(STORY_SETTINGS_STEPS, why) ?? (wait ? `${wait}, or ${instead}.` : `${capitalized(instead)}.`);
  return `This item can't be ${cannot}${clauses.length > 0 ? `: ${clauses.join(" and ")}` : ""}. ${step}`;
}

/**
 * A refused planned time, by the rule it broke (`facts.at_rule`), keyed by the
 * vocabulary's `AT_RULE_SENTENCES` (`wire-contract.test.ts` holds the keys
 * equal, so a rule the port adds cannot fall through to the sentence with none).
 */
export const AT_RULE_COPY: Record<string, string> = {
  past: "That time has already passed on the account's clock. Pick a later one.",
  skipped:
    "That time does not happen on the account's clock: a daylight-saving change skips it. Pick another.",
  horizon: `That is more than ${PLAN_HORIZON_DAYS} days ahead. Pick a sooner time.`,
  shape: "Enter a date and a time.",
  not_a_date: "Enter a date and a time.",
};

/**
 * A refused repeat rule (#485), by its `repeat` fact, keyed by the vocabulary's
 * `REPEAT_SENTENCES` (`wire-contract.test.ts` holds the keys equal): its
 * CHECKs refused it, or a weekly series' days leave out its story's day.
 */
export const REPEAT_COPY: Record<string, string> = {
  invalid: "That repeat can't be kept. Check how often it repeats, and on which days.",
  off_day:
    "That day is not one of the days it repeats on. Add it to them, or pick a date on one of them.",
};

/**
 * A refused time or rule, scheduling or rescheduling: a rule the port refused
 * says so, a time the rule it broke, else what a usable time is.
 */
function invalidArgsCopy(facts: RefusalFacts | undefined): string {
  const repeat = facts?.repeat;
  if (repeat && Object.hasOwn(REPEAT_COPY, repeat)) return REPEAT_COPY[repeat];
  const rule = facts?.at_rule;
  return rule && Object.hasOwn(AT_RULE_COPY, rule)
    ? AT_RULE_COPY[rule]
    : `That time can't be used. Pick one later than now and within ${PLAN_HORIZON_DAYS} days.`;
}

function lockClauses(inTheWay: readonly string[] | undefined): string[] {
  const clauses: string[] = [];
  for (const kind of inTheWay ?? []) {
    if (kind === "item_unsupported") clauses.push(ITEM_UNSUPPORTED_CLAUSE);
    else if (kind.startsWith("item_")) clauses.push(ITEM_GONE_CLAUSE);
    else if (Object.hasOwn(LOCK_CLAUSES, kind)) clauses.push(LOCK_CLAUSES[kind]);
  }
  return clauses;
}

function capitalized(sentence: string): string {
  return sentence.charAt(0).toUpperCase() + sentence.slice(1);
}

/** The question before an override: what it gets past, then whether to go ahead. */
export function scheduleOverrideCopy(facts: RefusalFacts | undefined): string {
  const clauses = lockClauses(facts?.in_the_way);
  return clauses.length > 0
    ? `${capitalized(clauses.join(" and "))}. Schedule it anyway?`
    : "This item has a lock on it. Schedule it anyway?";
}

/** A Story planned for a day before the item's own: the day, and both ways on. */
function tooEarlyCopy(day: string, remove: string): string {
  return `Not before ${dayLabel(day)}. Choose a day from then on, or ${remove} first.`;
}

const UNCONFIRMED = "We couldn't confirm whether this Story was planned. Try again: it won't be planned twice.";

/**
 * A sentence for a `schedule_item` refusal. With the refusal's facts each one
 * names its remedy; without them each still says what kind of refusal it was.
 * Once an earlier try got no answer (`maybePlanned`), none says that nothing
 * happened.
 */
export function scheduleRefusalCopy(
  reason: unknown,
  status?: number,
  facts?: RefusalFacts,
  maybePlanned = false,
): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be a member of this workspace to schedule a story.";
  }
  if (unanswered(status)) return UNCONFIRMED;
  switch (reason) {
    case "locked": {
      if (facts?.not_before) return tooEarlyCopy(facts.not_before, "remove the date");
      const clauses = lockClauses(facts?.in_the_way);
      return clauses.length > 0
        ? `This item can't be scheduled: ${clauses.join(" and ")}. Choose another item.`
        : "A lock, or the item itself, keeps it from being scheduled.";
    }
    case "media_unsuitable": {
      const why = facts?.source_reason ?? "";
      const clause = Object.hasOwn(REASON_CLAUSES, why) ? `: ${REASON_CLAUSES[why]}` : "";
      return `This item can't be scheduled${clause}. ${nextStep(NEXT_STEPS, why) ?? "Choose another item."}`;
    }
    case "illegal_transition": {
      // A duplicate. Its `existing` may be absent when that story ended before
      // it could be read, and absent never means there was no conflict.
      const existing = facts?.existing;
      if (existing?.cancel_requested) {
        return "This item's Story on that account is just being cancelled, so try again in a moment.";
      }
      if (existing?.origin === "planned") return "This item is already scheduled on that account.";
      if (existing?.origin === "cadence") {
        return "This item is already waiting in that account's regular slots.";
      }
      return "This item already had a Story on that account, and it has just ended, so try again.";
    }
    case "invalid_args":
      return invalidArgsCopy(facts);
    case "not_found":
      if (facts?.missing === "account") return "That account is no longer here. Reload the page.";
      if (facts?.missing === "item") return "That item is no longer in the library. Reload the page.";
      return "That account or item is no longer here. Reload the page.";
    case "http_404":
      // The API gives someone who is no longer a member no reason, on purpose.
      return "Storydump can't open this workspace for you right now. Reload the page.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy(maybePlanned ? "This Story may already be planned." : "Nothing changed.");
  }
  if (maybePlanned) return UNCONFIRMED;
  return "Could not schedule that. Nothing was scheduled — try again shortly.";
}

/** What a reschedule changes: the time, the repeat rule (null clears it), or both. */
export type RescheduleChange = { localAt?: string; repeat?: RepeatRequest | null };

/**
 * Move a planned story to another wall time (#1413), set its repeat
 * rule, or clear it (#485). As when scheduling, the time rides as typed: the
 * port reads it in the story's own zone, never the browser's. A cleared rule
 * is sent as `null`, which the port reads as the clear.
 */
export function submitRescheduleItem(
  workspaceId: string,
  intentId: string,
  change: RescheduleChange,
) {
  return submitCommand(workspaceId, "reschedule_item", {
    intent_id: intentId,
    ...(change.localAt !== undefined ? { local_at: change.localAt } : {}),
    ...(change.repeat !== undefined ? { repeat: change.repeat } : {}),
  });
}

/**
 * A sentence for a `reschedule_item` refusal. A refused time names the rule it
 * broke, as scheduling does; the rest say why this story cannot move now.
 */
export function rescheduleRefusalCopy(
  reason: unknown,
  status?: number,
  facts?: RefusalFacts,
): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be a member of this workspace to reschedule a story.";
  }
  switch (reason) {
    case "invalid_args":
      return invalidArgsCopy(facts);
    case "illegal_transition":
      // The port moves only a planned story still in `scheduled`.
      return "This story has moved on and can't be rescheduled now. Reload the page to see where it is.";
    case "cancelling":
      return "This story is being cancelled, so it can't be moved.";
    case "locked":
      if (facts?.not_before) return tooEarlyCopy(facts.not_before, "remove the date in the Library");
      break;
    case "media_unsuitable":
      return storyItemRefusalCopy("reschedule", facts);
    case "not_found":
      return "This story is no longer in the queue. Reload the page.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing was moved");
  }
  return "Could not move that story. Nothing changed — try again shortly.";
}

/** The longest link the port accepts, in characters (the vocabulary's `LINK_URL_MAX`). */
export const LINK_URL_MAX = 2048;

/**
 * Give an item the link its stories ask a person to add by hand, or clear it
 * with `null` (#1413). The link rides as typed; the port trims it and
 * owns the rule.
 */
export function submitSetItemLink(
  workspaceId: string,
  mediaItemId: string,
  linkUrl: string | null,
) {
  return submitCommand(workspaceId, "set_item_link", {
    media_item_id: mediaItemId,
    link_url: linkUrl,
  });
}

/**
 * A sentence for a `set_item_link` refusal. The port refuses a link that
 * breaks its rule as `invalid_args` with no facts, so nothing says which part
 * broke: the sentence states the whole rule, in the CLI's words.
 */
export function linkRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be a member of this workspace to change an item's link.";
  }
  switch (reason) {
    case "invalid_args":
      return `That link can't be used. A link is an https:// address of at most ${LINK_URL_MAX.toLocaleString("en-US")} characters, with no spaces and no user name or password in it.`;
    case "not_found":
      return "That item is no longer in the library. Reload the page.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("The link was not saved");
  }
  return "Could not save that link. Nothing changed — try again shortly.";
}

/**
 * Turn an item's Auto-approve on or off (#1477): its stories are approved
 * automatically from the next one served. Keyed per submission, so on, off and
 * on again are three acts.
 */
export function submitSetItemAutoApprove(
  workspaceId: string,
  mediaItemId: string,
  autoApprove: boolean,
) {
  return submitCommand(workspaceId, "set_item_auto_approve", {
    media_item_id: mediaItemId,
    auto_approve: autoApprove,
  });
}

/** Take a Reject back: the item is in rotation again, in the place it had. */
export function submitAllowItem(workspaceId: string, mediaItemId: string) {
  return submitCommand(workspaceId, "allow_item", { media_item_id: mediaItemId });
}

/**
 * A sentence for the refusal of a command about one item: what it was *to* do,
 * and what is *still* so. The port refuses a removed item as `locked`, with
 * `item_removed` in the way, as `schedule_item` refuses the same item: gone
 * from the library either way.
 */
function itemRefusalCopy(to: string, still: string, reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return `You need to be a member of this workspace to ${to}.`;
  }
  switch (reason) {
    case "not_found":
    case "locked":
      return "That item is no longer in the library. Reload the page.";
    case REPLAYED_ERROR:
      return replayedCopy();
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy(still);
  }
  return `Could not ${to}. Nothing changed. Try again shortly.`;
}

export const autoApproveRefusalCopy = (reason: unknown, status?: number) =>
  itemRefusalCopy("change Auto-approve", "Auto-approve did not change", reason, status);

export const allowItemRefusalCopy = (reason: unknown, status?: number) =>
  itemRefusalCopy("allow this item again", "The item is still rejected", reason, status);

/** Set the day an item may run again, `YYYY-MM-DD`, or remove it with `null`, which rides explicitly. */
export function submitSetItemNotBefore(workspaceId: string, mediaItemId: string, day: string | null) {
  return submitCommand(workspaceId, "set_item_not_before", { media_item_id: mediaItemId, not_before: day });
}

/**
 * A sentence for a `set_item_not_before` refusal: which days there are, or the
 * Story that waits for an earlier one, with what the Queue can do about it
 * (`actionsFor`). *tz* is the workspace's, in which the Story's day is named.
 */
export function notBeforeRefusalCopy(
  reason: unknown,
  status: number | undefined,
  facts: RefusalFacts | undefined,
  tz: string,
): string {
  if (reason === "invalid_args") {
    if (facts?.at_rule === "past") return "Pick a day from tomorrow on.";
    if (facts?.at_rule === "horizon") {
      return `That is more than ${PLAN_HORIZON_DAYS} days ahead. Pick a sooner day.`;
    }
    return "Enter a day.";
  }
  if (reason === "illegal_transition") {
    const { state, origin, cancel_requested, schedule_slot_at } = facts?.existing ?? {};
    if (!cancel_requested && state === "awaiting_approval") return "It's in the Queue now. Skip it there first.";
    if (!cancel_requested && state === "scheduled" && origin === "planned" && schedule_slot_at) {
      return `A Story with it is planned for ${dayLabel(dateInZone(schedule_slot_at, tz))}. Move or cancel it first.`;
    }
    return "A Story with it is still open in the Queue. Try again once it is done.";
  }
  return itemRefusalCopy("change the date", "The date did not change", reason, status);
}

/**
 * Give one folder its own approval position, or `null` to follow the
 * workspace's (#1477). `null` rides explicitly: the port reads a
 * missing key as a mistake.
 */
export function submitSetSourceApproval(
  workspaceId: string,
  sourceId: string,
  position: ApprovalPosition | null,
) {
  return submitCommand(workspaceId, "set_source_approval", {
    source_id: sourceId,
    approval_mode: position,
  });
}

/**
 * A sentence for a `set_source_approval` refusal. The floor is admin, like
 * every position; a folder that is not this workspace's answers not found, and
 * a value outside the three positions `invalid_args`, which the executor
 * refuses by name before any write.
 */
export function sourceApprovalRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be an admin of this workspace to change a folder's approvals.";
  }
  switch (reason) {
    case "not_found":
      return "That folder is no longer here. Reload the page.";
    case "invalid_args":
      return "That position can't be used. Reload the page and choose again.";
    case REPLAYED_ERROR:
      return replayedCopy();
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not change that folder. Nothing changed — try again shortly.";
}

/**
 * A sentence for an offboarding or restore refusal. Its own vocabulary, like
 * `settingsRefusalCopy`: these reasons cannot arise from a settings write, and
 * the 403 here means something narrower — only the OWNER may do this, so the
 * settings sentence ("an admin or the owner can") would be wrong.
 */
export function offboardingRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403) {
    return "Only the workspace owner can delete or restore it.";
  }
  switch (reason) {
    case "confirm_required":
      return "Type the workspace name exactly to confirm.";
    case "illegal_transition":
      // Three port refusals share this reason: already deleting, not deleting,
      // and the restore window having closed. All three mean the screen is
      // behind the workspace, and the remedy is the same.
      return "This workspace is not in a state that allows that — it may already be deleting, or the restore window may have closed. Reload to see its current state.";
    case "not_found":
      return "This workspace no longer exists.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report it if it repeats.";
    case "unauthenticated":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "That did not go through. Nothing changed — try again shortly.";
}

/**
 * A sentence for a settings refusal.
 *
 * Deliberately NOT `intents.ts`'s `refusalCopy`, which is not a shared table
 * that happens to be elsewhere — it is the QUEUE's vocabulary. Its reasons
 * (`illegal_transition`, `manual_mode`) cannot arise from a settings write and
 * these cannot arise from a queue action, so folding them together would put
 * "This post is no longer in the queue" on a form about posting hours. Two
 * disjoint vocabularies, not two copies of one decision.
 */
export function settingsRefusalCopy(reason: unknown, status?: number): string {
  // A permission refusal carries NO reason to switch on. `insufficient_role`
  // is mapped to 403 and answered `{detail: "forbidden"}` — no `error`, no
  // `reason` — so `submitCommand` synthesises `http_403` and every branch below
  // misses. Without this, a member refused for their ROLE and a browser that
  // could not reach the app would get the same sentence, and the remedy for
  // one is "ask an admin" while the remedy for the other is "try again".
  //
  // Keyed on the STATUS rather than the synthesised string, because the status
  // is the real signal and `http_403` is only a stand-in for it. On this path
  // 403 has exactly one cause: a non-member is answered 404, never 403
  // (`v1.py:9`, deliberate non-disclosure), so a 403 means the caller IS a
  // member and their role is too low.
  if (status === 403) {
    return "You do not have permission to change this. An admin or the workspace owner can.";
  }

  switch (reason) {
    case REPLAYED_ERROR:
      // Not smoothed into the generic line: this one means the change did NOT
      // land, which the generic line also says, AND that the key mechanism is
      // broken, which someone needs to see.
      return "That change was not saved — the app sent it under a key the server had already seen. Reload and try again; report it if it repeats.";
    case "invalid_settings":
      return "Nothing to save — no setting changed.";
    case "invalid_name":
      return "Give the workspace a name.";
    case "unauthenticated":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "That did not save. Nothing changed — try again shortly.";
}

/**
 * Remove a person from the workspace: an admin removes membership
 * explicitly. The owner cannot be removed here and nobody removes
 * themselves; the API says which.
 */
export function submitRemoveMember(workspaceId: string, userId: string) {
  return submitCommand(workspaceId, "remove_member", { user_id: userId });
}

export function removeMemberRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be an admin of this workspace to remove a member.";
  }
  switch (reason) {
    case "not_found":
      return "That person is no longer a member. Reload the page.";
    case "illegal_transition":
      return "The owner cannot be removed, and you cannot remove yourself. Nothing changed.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
  }
  return "Could not remove that member. Nothing changed — try again shortly.";
}

/**
 * Invite a person by email (#1563). The answer is the only place the
 * invitation's join link exists in full — the port keeps a hash of its
 * token — so the caller shows it once and keeps it nowhere else.
 */
export function submitInviteMember(
  workspaceId: string,
  invite: { email: string; role: string },
): Promise<SubmitResult> {
  return submitCommand(workspaceId, "invite_member", {
    email: invite.email,
    role: invite.role,
  });
}

export function inviteMemberRefusalCopy(reason: unknown, status?: number, facts?: RefusalFacts): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be an admin of this workspace to invite someone.";
  }
  if (facts?.invitation === "inviting_closed") return INVITING_CLOSED_COPY;
  if (facts?.invitation === "too_many_pending") {
    return "This workspace has as many pending invitations as it can have. Revoke one, or wait until one is accepted.";
  }
  switch (reason) {
    // The route refuses a non-string address; the port gives every other invitation
    // refusal `invalid_args` too, and the form's role select cannot send a bad role.
    case "invalid_email":
    case "invalid_args":
      return "Check the email address and try again. Nothing was created.";
    case "invalid_role":
      return "Choose Member or Admin. Nothing was created.";
    case REPLAYED_ERROR:
      return "That invitation was already made, and its link cannot be shown again. Invite them again for a new link.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing was created.");
  }
  // Unreachable or a server error: the invitation may have committed before
  // the answer was lost, so this cannot say nothing was created.
  return "We couldn't confirm the invitation was made. Check Pending invitations before inviting them again.";
}

/**
 * Withdraw a pending invitation. Its link stops working at
 * once; one no longer pending (accepted, revoked, or expired and swept)
 * answers not found.
 */
export function submitRevokeInvitation(workspaceId: string, invitationId: string) {
  return submitCommand(workspaceId, "revoke_invitation", { invitation_id: invitationId });
}

export function revokeInvitationRefusalCopy(reason: unknown, status?: number): string {
  if (status === 403 || reason === "insufficient_role") {
    return "You need to be an admin of this workspace to revoke an invitation.";
  }
  switch (reason) {
    case "not_found":
      return "That invitation is no longer pending — it was accepted, revoked or has expired.";
    case REPLAYED_ERROR:
      return "That did not go through — the app sent it under a key the server had already seen. Reload and try again; report this if it repeats.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
  }
  // No answer, or a server's error: the revoke may have gone through anyway.
  // The card re-reads the list after every answer, so the list says which.
  if (!status || status >= 500) {
    return "We couldn't confirm the invitation was revoked. If it is still listed below, revoke it again.";
  }
  return "Could not revoke that invitation. Nothing changed — try again shortly.";
}

/**
 * Whether a Revoke's answer means the invitation's link is dead: revoked now,
 * or no longer pending already. The link on screen for it comes down either way.
 */
export function revokeEndedIt(result: { ok: boolean; error?: string }): boolean {
  return result.ok || result.error === "not_found";
}

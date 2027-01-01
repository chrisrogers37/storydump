/**
 * A port refusal's FACTS: the one structured part of a refusal that may cross
 * to the browser (#1413).
 *
 * The command port refuses with `{detail, reason, facts?}` (`src/api/app.py`,
 * `_command_body`). `readError` keeps only the reason, on purpose: a failed
 * call's body is where a token or a subject ends up if anything upstream is
 * careless, and that value reaches logs and error pages. `detail` is a sentence
 * and stays behind. `facts` is what a person needs to act on a refusal: whether
 * a lock can be overridden and what is in the way, which rule a planned time
 * broke, the day an item is not to run before, that a repeat rule was refused,
 * why an invitation was refused, which of two things was not found, why an item
 * can't be chosen, and the time of the story already holding an item, or that it
 * was cancelled a moment ago.
 *
 * So facts cross as an ALLOW-LIST, never as a filter over whatever arrived: the
 * nine keys below, each with its one type, and nothing else. The one nested
 * object is `existing`, with its own four keys. An unlisted key is dropped, and
 * so is a listed one whose value has the wrong type; `in_the_way` is all codes
 * or none, at most `IN_THE_WAY_MAX` of them; facts with nothing left are none.
 *
 * What this guarantees about a string is its shape, the one `readError` admits
 * for a reason: 1 to 64 lowercase letters, digits or underscores. So no
 * whitespace, markup, URL character or hyphenated id passes, but a lowercase hex
 * string of the right length would. The two exceptions are a story's time, which
 * must be a timestamp with its offset, and an item's day, which must be
 * `YYYY-MM-DD`. What bounds a fact's CONTENT is the port:
 * every other value at these keys comes from a closed set of codes (the lock
 * kinds, origins and intent states in `src/services/target/vocabulary.py`, the
 * media item states behind `item_<state>`, `invitations.REASONS`,
 * `schedule_item`'s `at_rule` and `missing` constants, the `repeat` fact's codes, and for `source_reason` what
 * `fn_source_asset_suitability` gives, or `not_found`), and ids, names and the
 * time a person just typed appear only in `detail`.
 *
 * Only the command route asks for them (`targetFetch`'s `refusalFacts`), and
 * the browser re-checks what it receives with this same function.
 */

import { scheduleInstant } from "./zoned-dates";

/** A refusal reason, or a fact's text: lower-case letters, digits and `_`, 1 to 64 of them. */
export function isPlainCode(value: unknown): value is string {
  return typeof value === "string" && /^[a-z0-9_]{1,64}$/.test(value);
}

export type RefusalFacts = {
  /** `locked`: whether `override_locks` gets past what is in the way. */
  overridable?: boolean;
  /** `locked`, as the reason or as `source_reason`: the lock kinds in the way, or `item_<state>` for the item itself. */
  in_the_way?: string[];
  /** `locked`: the day the item may run again, `YYYY-MM-DD`, when only that is in the way. */
  not_before?: string;
  /** `invalid_args` on a planned time or an item's day: the rule it broke. */
  at_rule?: string;
  /** `invalid_args` on a repeat rule (#485): its CHECKs refused it, or its days leave out the story's. */
  repeat?: string;
  /** `invalid_args` on an invitation: why it was refused (`invitations.REASONS`). */
  invitation?: string;
  /** `not_found`: which of the two was not found. */
  missing?: string;
  /** `media_unsuitable`: why the item can't be chosen (`fn_source_asset_suitability`), or `not_found`. */
  source_reason?: string;
  /** `illegal_transition` on a duplicate: the story that already holds the item. */
  existing?: { state?: string; origin?: string; cancel_requested?: boolean; schedule_slot_at?: string };
};

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function existingFacts(value: unknown): RefusalFacts["existing"] | null {
  if (!isPlainObject(value)) return null;
  const existing: NonNullable<RefusalFacts["existing"]> = {};
  if (isPlainCode(value.state)) existing.state = value.state;
  if (isPlainCode(value.origin)) existing.origin = value.origin;
  if (typeof value.cancel_requested === "boolean") {
    existing.cancel_requested = value.cancel_requested;
  }
  if (scheduleInstant(value.schedule_slot_at)) existing.schedule_slot_at = value.schedule_slot_at as string;
  return Object.keys(existing).length > 0 ? existing : null;
}

/**
 * The longest `in_the_way` that crosses. The port names at most the item's own
 * state and each lock kind once (`wire-contract.test.ts` holds the room under
 * this), so a longer list is not one it sent.
 */
export const IN_THE_WAY_MAX = 16;

/** The facts the allow-list admits from `value`, or null when none survive. */
export function refusalFacts(value: unknown): RefusalFacts | null {
  if (!isPlainObject(value)) return null;
  const facts: RefusalFacts = {};
  if (typeof value.overridable === "boolean") facts.overridable = value.overridable;
  // All codes and within the bound, or none: a partial list would misstate
  // what is in the way.
  const inTheWay = value.in_the_way;
  if (
    Array.isArray(inTheWay) &&
    inTheWay.length <= IN_THE_WAY_MAX &&
    inTheWay.every(isPlainCode)
  ) {
    facts.in_the_way = [...inTheWay];
  }
  if (typeof value.not_before === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value.not_before)) {
    facts.not_before = value.not_before;
  }
  if (isPlainCode(value.at_rule)) facts.at_rule = value.at_rule;
  if (isPlainCode(value.repeat)) facts.repeat = value.repeat;
  if (isPlainCode(value.invitation)) facts.invitation = value.invitation;
  if (isPlainCode(value.missing)) facts.missing = value.missing;
  if (isPlainCode(value.source_reason)) facts.source_reason = value.source_reason;
  const existing = existingFacts(value.existing);
  if (existing) facts.existing = existing;
  return Object.keys(facts).length > 0 ? facts : null;
}

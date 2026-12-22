import { LOCK_CLAUSES } from "./command-client";
import { isPlainCode } from "./refusal-facts";
import type { TargetResult } from "./target-api";

/**
 * What one chosen account can do with the items on a Library page.
 *
 * THE SERVER DECIDES, THIS SAYS. `GET …/library/eligibility` answers as the
 * schedule command would, and the command asks again when a Story is planned,
 * so an answer here is advice and never a permission.
 */
export type ItemEligibility = {
  eligible: boolean;
  /** The suitability function's code; null when the item can be scheduled. */
  reason: string | null;
  /** For a `locked` item: the lock kinds, and whether the command offers to go past them. */
  in_the_way: string[];
  overridable: boolean;
};

/**
 * The answers by item id. `pending`: the check is still in flight. `account`:
 * no Story can be planned onto this account. `unread`: the check did not
 * finish, which says nothing about any item.
 */
export type AccountCheck = Record<string, ItemEligibility> | "pending" | "account" | "unread";

const RECONNECT = "its source's Instagram access needs reconnecting";
const REINDEX = "it is waiting to be indexed again";
const GONE = "it is no longer available";
const NO_SOURCE = "its source is not available";
const UNCHECKED = "its media could not be checked";

/** Each reason as the clause that finishes "Can't be scheduled", beside `LOCK_CLAUSES` for a `locked` one. */
export const REASON_CLAUSES: Record<string, string> = {
  live_intent: "it is already waiting to post on this account",
  too_recent: "it is newer than its source's minimum age",
  slide_not_first: "its source uses only the first slide of each carousel",
  credited_excluded: "it credits another account, and its source leaves credited posts out",
  attribution_unknown: "who made it is unknown, and its source leaves such posts out",
  unsupported: "its format can't be posted as a Story",
  unavailable: GONE,
  identity_conflict_or_deleted: GONE,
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

/** A card's sentence. A code with no words here leaves the verdict to stand alone. */
export function eligibilityCopy({ eligible, reason, in_the_way, overridable }: ItemEligibility): string {
  if (eligible) return "Can be scheduled.";
  const [clauses, codes] = reason === "locked" ? [LOCK_CLAUSES, in_the_way] : [REASON_CLAUSES, [reason ?? ""]];
  const why = codes.filter((code) => Object.hasOwn(clauses, code)).map((code) => clauses[code]).join(" and ");
  const verdict = overridable ? "Schedule will ask first" : "Can't be scheduled";
  return why ? `${verdict}: ${why}.` : `${verdict}.`;
}

/** One item's line on its card, or null when the check says nothing about it. */
export function itemCheckCopy(answers: AccountCheck, id: string): string | null {
  if (answers === "pending") return "Checking…";
  if (typeof answers === "string" || !answers[id]) return null;
  return eligibilityCopy(answers[id]);
}

/** The page's line above the results. */
export function pageCheckCopy(answers: AccountCheck, account: string): string {
  if (answers === "pending") return `Checking these items for ${account}…`;
  if (answers === "account") return `Stories can't be planned onto ${account}. Choose another account.`;
  if (answers === "unread") return `The check for ${account} did not finish. Refresh this page to try again.`;
  const items = Object.values(answers);
  const now = items.filter(({ eligible }) => eligible).length;
  const asks = items.filter(({ overridable }) => overridable).length;
  return `${now} of ${items.length} can be scheduled on ${account} now${asks ? `, plus ${asks} after you confirm` : ""}.`;
}

/** The read's answer, all of it or none: a partly readable one is no verdict on any item. */
export function readAccountCheck(result: TargetResult<unknown>): AccountCheck {
  if (!result.ok) return result.status === 404 ? "account" : "unread";
  const items = (result.data as { items?: unknown } | null)?.items;
  if (!Array.isArray(items)) return "unread";
  const answers: Record<string, ItemEligibility> = {};
  for (const row of items) {
    const { id, eligible, reason, in_the_way, overridable } = row ?? {};
    if (typeof id !== "string" || typeof eligible !== "boolean" || typeof overridable !== "boolean" ||
        !(reason === null || isPlainCode(reason)) ||
        !Array.isArray(in_the_way) || !in_the_way.every(isPlainCode)) return "unread";
    answers[id] = { eligible, reason, in_the_way, overridable };
  }
  return answers;
}

import { LOCK_CLAUSES, REASON_CLAUSES, WARNING_LOCKS } from "./command-client";
import { isPlainCode } from "./refusal-facts";
import type { LibraryPage } from "./dashboard-payloads";
import type { TargetResult } from "./target-api";
import { scheduleInstant } from "./zoned-dates";

/**
 * What one chosen account can do with the items on a Library page.
 *
 * THE SERVER DECIDES, THIS SAYS. `GET …/library/eligibility`, or a page read with
 * `usable_on`, answers as the schedule command would, and the command asks again
 * when a Story is planned, so an answer here is advice and never a permission.
 */
export type ItemEligibility = {
  eligible: boolean;
  /** The suitability function's code; null when the item can be scheduled. */
  reason: string | null;
  /** For a `locked` item: the lock kinds, and whether the command offers to go past them. */
  in_the_way: string[];
  overridable: boolean;
  /** When its newest Story went out on this account. Absent when none is recorded. */
  last_used_at?: string;
  /** No use on this account is recorded, and the record has no gap. */
  never_used?: boolean;
};

/**
 * The answers by item id. `pending`: the check is still in flight. `account`:
 * no Story can be planned onto this account. `unread`: the check did not
 * finish, which says nothing about any item.
 */
export type AccountCheck = Record<string, ItemEligibility> | "pending" | "account" | "unread";

/** A card's sentence. A code with no words leaves the verdict to stand alone. */
export function eligibilityCopy({ eligible, reason, in_the_way, overridable }: ItemEligibility): string {
  if (eligible) return "Can be scheduled.";
  // From its date on Schedule takes it, and at most asks about what else is there.
  const stops = in_the_way.filter((kind) => !WARNING_LOCKS.includes(kind));
  if (reason === "locked" && stops.join() === "seasonal") return "Can be scheduled from its Not before date on.";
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

/** The answers by item id, all of them or null: a partly readable list is no verdict on any item. */
function readAnswers(items: unknown): Record<string, ItemEligibility> | null {
  if (!Array.isArray(items)) return null;
  const answers: Record<string, ItemEligibility> = {};
  for (const row of items) {
    const { id, eligible, reason, in_the_way, overridable, last_used_at, never_used } = row ?? {};
    if (typeof id !== "string" || typeof eligible !== "boolean" || typeof overridable !== "boolean" ||
        !(reason === null || isPlainCode(reason)) ||
        !Array.isArray(in_the_way) || !in_the_way.every(isPlainCode)) return null;
    answers[id] = { eligible, reason, in_the_way, overridable };
    // What is recorded of its use only words a suggestion, so without it the verdict stands.
    if (scheduleInstant(last_used_at)) answers[id].last_used_at = last_used_at;
    if (never_used === true) answers[id].never_used = true;
  }
  return answers;
}

/** What the check of a page's items came back with. */
export function readAccountCheck(result: TargetResult<unknown>): AccountCheck {
  if (!result.ok) return result.status === 404 ? "account" : "unread";
  return readAnswers((result.data as { items?: unknown } | null)?.items) ?? "unread";
}

/**
 * The answers of a page that lists only what the account can use, or null when
 * an item has none that lets it in. That item was not checked (an API without
 * the filter sends every item), so the page is not one to show.
 */
export function readUsableAnswers({ items, eligibility }: LibraryPage): Record<string, ItemEligibility> | null {
  const answers = readAnswers(eligibility);
  return answers && items.every(({ id }) => answers[id]?.eligible || answers[id]?.overridable) ? answers : null;
}

import type { LibraryItem } from "./dashboard-payloads";
import type { AccountCheck, ItemEligibility } from "./library-eligibility";
import { pastPostsProvenance } from "./past-posts-media";
import { dateInZone, formatInZone, instant } from "./zoned-dates";

export type Shortlist = { picks: string[]; passedGroups: string[] };

/** A parent reference is meaningful only within one workspace page and source. */
export function slideGroup(item: LibraryItem) {
  const parent = pastPostsProvenance(item)?.slide?.post_ref;
  return item.source_id && parent ? `${item.source_id}:${parent}` : null;
}

/** Remember the group when a pick is passed. A refresh can remove that slide. */
export function shortlistGroup(item: LibraryItem) {
  return slideGroup(item) ?? item.id;
}

/** Only describe variety that is still visible after a swap or dismissal. */
export function pickDetail(item: LibraryItem, picks: LibraryItem[]): string | null {
  const others = picks.filter(({ id }) => id !== item.id);
  if (!others.length) return null;
  if (others.every((other) => other.media_kind !== item.media_kind)) {
    if (item.media_kind === "video") return "The only video in these picks";
    if (item.media_kind === "image") return "The only photo in these picks";
  }
  if (item.source_id && others.every((other) => other.source_id && other.source_id !== item.source_id)) {
    return "From a different source than the other picks";
  }
  if (item.category && others.every((other) => other.category && other.category !== item.category)) {
    return "The only pick in this category";
  }
  return null;
}

const DAY_MS = 86_400_000;
/** A Story on the account this recent is a warning, so it comes before every other reason. */
const RECENT_DAYS = 90;
/** "Around this day" reaches this many days either side. */
const AROUND_DAYS = 3;

/** The full years since the day `posted` where it comes round within AROUND_DAYS of `today`, else 0. */
function yearsAround(posted: string, today: string): number {
  const [year, month, day] = posted.split("-").map(Number);
  const thisYear = Number(today.slice(0, 4));
  // At New Year the day can come round in the year before today's, or in the next.
  const round = [thisYear - 1, thisYear, thisYear + 1]
    .find((y) => Math.abs(Date.UTC(y, month - 1, day) - Date.parse(today)) <= AROUND_DAYS * DAY_MS);
  return round ? Math.max(0, round - year) : 0;
}

/**
 * The one line about a pick that helps to decide, or null: no reason is
 * better than a weak one. "Here" is the account the page was checked for, so
 * its use comes from that account's answer and never from `times_posted`, which
 * counts the whole workspace. Only the day a post went up on Instagram makes an
 * anniversary, never the day a file was added.
 */
export function pickReason(
  item: LibraryItem, picks: LibraryItem[], answer: ItemEligibility | undefined, tz: string, now: Date,
): string | null {
  const today = dateInZone(now, tz);
  const last = answer?.last_used_at ? instant(answer.last_used_at) : null;
  const year = last && dateInZone(last, tz).slice(0, 4) !== today.slice(0, 4) ? "numeric" : undefined;
  const used = last && `Last used here on ${formatInZone(last, tz, { month: "short", day: "numeric", year })}`;
  if (last && now.getTime() - last.getTime() <= RECENT_DAYS * DAY_MS) return used;

  const posted = instant(pastPostsProvenance(item)?.original_at ?? "");
  const years = Number.isNaN(posted.getTime()) ? 0 : yearsAround(dateInZone(posted, tz), today);
  if (years) return `Around this day, ${years === 1 ? "a year" : `${years} years`} ago`;

  // A past post comes from the very account it can go back to, so "never used here" would be wrong.
  const never = pastPostsProvenance(item) ? "Not used by Storydump yet" : "Never used here";
  return used ?? (answer?.never_used ? never : pickDetail(item, picks));
}

/**
 * One checked page, never the archive. A cursor fences imports, not eligibility.
 * Keep only current, unqualified yes answers, even on a usable-only page.
 * Prefer new sources, categories and formats, then less workspace rotation,
 * then stable page order. What an account used itself words a pick
 * (`pickReason`) and never ranks it.
 */
export function shortlist(items: readonly LibraryItem[], answers: AccountCheck | null, edits?: Shortlist | null) {
  const taken = new Set(edits?.passedGroups);
  const candidates = items.filter((item) => {
    const answer = answers && typeof answers !== "string" && answers[item.id];
    return answer && answer.eligible && answer.reason === null && !answer.overridable && !answer.in_the_way.length;
  });
  const chosen: LibraryItem[] = [];
  function take(item: LibraryItem) {
    taken.add(shortlistGroup(item));
    chosen.push(item);
  }
  function variety(row: LibraryItem) {
    if (!chosen.length) return 0;
    return (["source_id", "category", "media_kind"] as const)
      .filter((field) => row[field] && chosen.every((other) => other[field] !== row[field])).length;
  }
  function next() {
    return candidates.filter((item) => !taken.has(shortlistGroup(item)))
      .sort((a, b) => variety(b) - variety(a) || a.times_posted - b.times_posted)[0];
  }

  if (edits) {
    // Dismissing leaves a gap. Only an explicit swap fills a place.
    for (const id of edits.picks) {
      const row = candidates.find((item) => item.id === id);
      if (row && !taken.has(shortlistGroup(row))) take(row);
    }
  } else {
    while (chosen.length < 3) {
      const row = next();
      if (!row) break;
      take(row);
    }
  }
  return { picks: chosen.map(({ id }) => id), spare: next()?.id ?? null };
}

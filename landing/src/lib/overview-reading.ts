import { callBff } from "./bff";
import type { LibraryOptions, SourceRow } from "./dashboard-payloads";
import { PAST_POSTS_PROVIDER } from "./past-posts-media";
import { readinessDetail, readinessName, type Readiness } from "./readiness";
import { observedAt, type SourceMix } from "./source-mix";

/**
 * What Overview watches while past posts are being indexed, and when it is worth
 * reading the page again.
 *
 * The question goes to the Library's list of sources, which counts nothing and
 * takes no lock. The page itself counts every match, under the lock the worker
 * needs to index the next posts, so it is read again only for something a person
 * would want to see: indexing that ended, or a first match that is possible by now.
 */

/** A past-posts source that is being indexed, as the page last read it. */
export type Reading = {
  sourceId: string;
  accountId: string;
  oldest: string | null;
  /** While its account has no match: a post from this time or before is old enough to be one. */
  matchFrom: string | null;
};

/** How far one past-posts source is, as this tier's `library/reading` answers. */
export type SourceProgress = { id: string; coverage: string | null; oldest: string | null };

/** What each account's readiness says, and a key that changes when it is news. */
export type Heard = Record<string, { key: string; text: string }>;

/** A source's row, of whose policy only the age counts here (`source_policy.project_policy`). */
type PolicyRow = Pick<SourceRow, "id"> & { policy?: { effective?: { minimum_age_days?: number } } | null };

const DAY_MS = 24 * 60 * 60 * 1000;

/**
 * The sources to watch. One that is stalled or needs reconnecting is not among
 * them: nothing moves there until later, or until a person acts.
 */
export function sourcesBeingRead(
  mix: SourceMix | null, readiness: Readiness | null, sourceRows: readonly PolicyRow[], now: Date,
): Reading[] {
  const pastPosts = new Set(mix?.rows.filter((row) => row.enabled && row.provider === PAST_POSTS_PROVIDER)
    .map((row) => row.sourceId));
  return (mix?.destinations ?? []).flatMap(({ accountId, sources }) => {
    const candidates = readiness?.destinations.find((d) => d.accountId === accountId)?.candidates ?? 0;
    return sources
      .filter((view) => pastPosts.has(view.sourceId) && view.assignable === true && view.indexing === true &&
        view.stalled !== true && view.needsReconnect !== true)
      .map(({ sourceId, oldestObservedAt }) => {
        const days = sourceRows.find((row) => row.id === sourceId)?.policy?.effective?.minimum_age_days;
        return {
          sourceId, accountId, oldest: oldestObservedAt,
          matchFrom: candidates > 0 ? null
            : new Date(now.getTime() - (typeof days === "number" ? days : 0) * DAY_MS).toISOString(),
        };
      });
  });
}

export function whatIsHeard(readiness: Readiness | null, reading: readonly Reading[]): Heard {
  const all = readiness?.destinations ?? [];
  return Object.fromEntries(all.map((d) => {
    const [name, detail] = [readinessName(d), readinessDetail(d)];
    return [d.accountId, {
      key: `${d.state} ${reading.some(({ accountId }) => accountId === d.accountId)}`,
      // Heard alone, it has to say whose posts, where that is a question.
      text: all.length > 1 && !detail.includes(name) ? `${name}: ${detail}` : detail,
    }];
  }));
}

/** The past-posts sources of the Library's picker. Null for an answer that is not one. */
export function sourceProgress(options: Partial<LibraryOptions> | undefined): SourceProgress[] | null {
  if (!Array.isArray(options?.sources)) return null;
  return options.sources.filter((source) => source?.provider === PAST_POSTS_PROVIDER)
    .map(({ id, coverage, oldest_observed_at }) => ({
      id, coverage: typeof coverage === "string" ? coverage : null, oldest: observedAt(oldest_observed_at),
    }));
}

/**
 * Why the page is worth reading again: `ended` when a source is no longer being
 * indexed (done, stalled, or in need of reconnecting), `match` when an account
 * without one can have its first by now. A source the answer does not know says nothing.
 */
export function readingNews(
  reading: readonly Reading[], progress: readonly SourceProgress[],
): "ended" | "match" | null {
  const watched = reading.flatMap((source) => {
    const now = progress.find(({ id }) => id === source.sourceId);
    return now?.coverage ? [{ ...source, coverage: now.coverage, oldest: now.oldest }] : [];
  });
  if (watched.some(({ coverage }) => coverage !== "indexing")) return "ended";
  return watched.some(({ matchFrom, oldest }) =>
    matchFrom && oldest && Date.parse(oldest) <= Date.parse(matchFrom)) ? "match" : null;
}

/** One question. Null when it got no answer. */
export async function askProgress(workspaceId: string, signal: AbortSignal): Promise<SourceProgress[] | null> {
  const answer = await callBff(`/api/workspaces/${encodeURIComponent(workspaceId)}/library/reading`, {
    cache: "no-store", redirect: "error", signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
  });
  return answer.ok && Array.isArray(answer.data.sources) ? answer.data.sources as SourceProgress[] : null;
}

import type { LibraryOptions, LibrarySource } from "./dashboard-payloads";
import { folderLine } from "./drive";
import type { LibraryFilters } from "./library-query";
import { coverageLine, readinessDetail, readinessName, type ReadinessDestination } from "./readiness";
import { bareHandle } from "./source-mix";

/**
 * Which of the Library's sources have not been read to the end, so a person can
 * tell "nothing matches" from "not read yet".
 *
 * THE SERVER DECIDES, THIS SAYS: every source of the picker comes with its
 * `coverage` (`workspaces._source_coverage`). Where Overview or the Drive card has
 * a function for a sentence, that one says it, so a new wording reaches every page.
 */
export type LibraryCoverage = {
  /** Every source has been read, or not every answer is known. Null when `lines` say it all, or there is no source. */
  summary: string | null;
  /** One line for each source that is not all there. */
  lines: string[];
};

/** An Instagram source's account, as Overview's sentences take one. */
function account(source: LibrarySource): ReadinessDestination {
  return {
    accountId: source.id, handle: bareHandle(source.handle), displayName: source.display_name || null,
    state: source.coverage ?? "", oldestObservedAt: source.oldest_observed_at ?? null,
    tone: "attention", remedy: null, partialCoverage: false, candidates: null, possibleMatch: null,
    leadingExclusion: null, firstOldEnoughOn: null, nextFreeOn: null, drive: false, driveError: false, hasFolder: false,
  };
}

/** An Instagram source's account, by the name Overview gives it. */
export const sourceAccountName = (source: LibrarySource) => readinessName(account(source));

const overview = (source: LibrarySource) => readinessDetail(account(source));
const folder = ({ label, coverage }: LibrarySource) => folderLine(label, coverage ?? "");

/** What is said of a source by its `coverage`, those with trouble first. `complete` needs no line. */
const LINE: Record<string, (source: LibrarySource) => string> = {
  needs_reconnect: overview,
  stalled: overview,
  error: folder,
  indexing: overview,
  not_synced: folder,
  paused: folder,
  partial: (source) => source.provider === "gdrive" ? folder(source) : `Past-post coverage is partial for ${sourceAccountName(source)}.`,
  off: (source) => `${sourceAccountName(source)}'s past posts are Off, so nothing new is indexed.`,
};
/** Every `coverage` the API sends, in the order the lines are listed. */
export const SOURCE_COVERAGE = ["complete", ...Object.keys(LINE)];
const rank = ({ coverage }: LibrarySource) => SOURCE_COVERAGE.indexOf(coverage ?? "");

/** More than this many lines are counted, not listed. */
const LISTED = 3;

/** What the Library says of the sources its filters leave. */
export function libraryCoverage(
  options: LibraryOptions | null,
  { source, provider }: Pick<LibraryFilters, "source" | "provider">,
): LibraryCoverage {
  const sources = (options?.sources ?? []).filter((row) =>
    source ? row.id === source : !provider || row.provider === provider);
  const open = sources.filter((row) => rank(row) > 0).sort((a, b) => rank(a) - rank(b));
  const lines = open.slice(0, LISTED).map((row) =>
    [LINE[row.coverage!](row), coverageLine(account(row))].filter(Boolean).join(" "));
  const more = open.length - LISTED;
  // Past posts that are Off count here too, whether or not they were read to the end.
  if (more > 0) lines.push(`${more} more ${more === 1 ? "source" : "sources"} may not be fully indexed.`);

  const known = options && (source ? sources.length > 0 : !options.sources_truncated) &&
    sources.every((row) => rank(row) >= 0);
  if (!known) return { summary: "Coverage unknown", lines };
  if (open.length > 0 || sources.length === 0) return { summary: null, lines };
  const which = source ? "This" : provider === "gdrive" ? "Every Drive" : provider ? "Every Instagram" : "Every";
  return { summary: `${which} source was fully indexed when last checked`, lines };
}

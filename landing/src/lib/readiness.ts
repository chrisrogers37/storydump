import type { BadgeTone } from "@/components/dashboard/tone";
import { RESOLVED_IN, connectInstagramStep, nextSetupStep, type SetupProgress, type SetupStep } from "./conditions";
import { LIBRARY_PATH } from "./library-query";
import { PAST_POSTS_PROVIDER, type MediaProvenance } from "./past-posts-media";
import {
  MEDIA_CHECKED_COPY,
  bareHandle,
  observedAt,
  readLeadingExclusion,
  type DestinationSourceView,
  type LeadingExclusion,
} from "./source-mix";
import type { ThumbnailMedia } from "./thumbnails";

/**
 * Destination readiness, as the overview says it (the mix resource's
 * `destinations` and `guidance`).
 *
 * THE SERVER DECIDES, THIS SAYS. A converted workspace's mix resource lists
 * every listed account with its `state`, `tone` and `remedy`, computed from the
 * same facts selection and runway use, and a `guidance` rollup that orders the
 * accounts still being set up. Nothing here derives a state, counts candidates
 * or decides what is ready: it labels the state through a closed table, maps
 * the tone onto the dashboard's badge tones, and turns the remedy into a link
 * (an admin) or an ask (a member). A zero with nothing to set up links to where
 * its posts are dealt with (`exclusionLink`), by the server's own reason.
 *
 * Protocol 1 has none of this, and its setup step stays row existence
 * (`nextSetupStep`); `overviewSetup` is the one switch between the two.
 */

export type ReadinessState =
  | "inactive"
  | "needs_connection"
  | "needs_reconnect"
  | "sources_off"
  | "no_assignable_source"
  | "indexing"
  | "zero_eligible"
  | "ready"
  | "stalled"
  | "error";

/** One of the past posts that match, as an example: nothing has chosen it. */
export type PossibleMatch = ThumbnailMedia & { provenance: MediaProvenance };

export type ReadinessDestination = {
  accountId: string;
  handle: string | null;
  displayName: string | null;
  /** As sent; labelled through `STATE_LABEL`. */
  state: string;
  tone: BadgeTone;
  remedy: string | null;
  partialCoverage: boolean;
  /** Metadata-matching posts for this account, never verified media. */
  candidates: number | null;
  /** Current strict eligibility from the server. */
  eligible?: number | null;
  possibleMatch: PossibleMatch | null;
  leadingExclusion: LeadingExclusion | null;
  /** The oldest post indexed from a past-posts source it draws on: coverage evidence only. */
  oldestObservedAt: string | null;
  /** The day the first post left out only by its age is old enough, on the account's own clock. */
  firstOldEnoughOn: string | null;
  /** The day the first item that is locked is free again, on the same clock, while nothing else is left. */
  nextFreeOn: string | null;
  /** It draws on an enabled Drive folder. */
  drive: boolean;
  /** An enabled Drive folder it draws on is in `error`: where its retry is done. */
  driveError: boolean;
  /** The workspace has a Drive folder, on or Off in its mix. */
  hasFolder: boolean;
};

export type Guidance = {
  /** Accounts that are not inactive. */
  active: number;
  ready: number;
  intentional: "all_inactive" | "all_sources_off" | null;
  /** The accounts still being set up, in the server's order. */
  incomplete: string[];
};

export type Readiness = { destinations: ReadinessDestination[]; guidance: Guidance };

/**
 * The server's tone names onto the dashboard's badge tones (`tone.ts`): a
 * closed table, so the contract's five tones are named here once. A tone this
 * build does not know is `attention`, as `destinationStateBadge` treats a
 * state it does not know: worth looking at, never "nothing to see".
 */
const TONE: Record<string, BadgeTone> = {
  inert: "inert",
  attention: "attention",
  progress: "progress",
  active: "active",
  problem: "problem",
};

export function readinessTone(tone: unknown): BadgeTone {
  return typeof tone === "string" && Object.hasOwn(TONE, tone) ? TONE[tone] : "attention";
}

/** Each state's badge, in words. A `Record` on the union: a new state needs one. */
const STATE_LABEL: Record<ReadinessState, string> = {
  inactive: "Inactive",
  needs_connection: "Not connected",
  needs_reconnect: "Reconnect needed",
  sources_off: "Sources Off",
  no_assignable_source: "No source",
  indexing: "Indexing",
  zero_eligible: "No matching posts",
  ready: "Ready",
  stalled: "Indexing stalled",
  error: "Source stopped",
};

export function readinessStateLabel(state: string): string {
  return Object.hasOwn(STATE_LABEL, state) ? STATE_LABEL[state as ReadinessState] : "Unknown state";
}

export const PARTIAL_COVERAGE_BADGE = { label: "Partial coverage", tone: "attention" } as const;

// ── Reading the resource ────────────────────────────────────────────────────

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function count(value: unknown): number | null {
  return Number.isSafeInteger(value) && (value as number) >= 0 ? (value as number) : null;
}

/** The post the server names, or null when it names none or its picture could not be asked for. */
function readPossibleMatch(raw: unknown): PossibleMatch | null {
  if (!isRecord(raw) || !isRecord(raw.provenance) || raw.provenance.provider !== PAST_POSTS_PROVIDER) return null;
  const { media_item_id, file_name, thumbnail_version } = raw;
  if (
    typeof media_item_id !== "string" || typeof file_name !== "string" ||
    typeof thumbnail_version !== "string" || raw.has_thumbnail !== true
  ) {
    return null;
  }
  return {
    media_item_id,
    file_name,
    media_kind: raw.media_kind === "video" ? "video" : "image",
    has_thumbnail: true,
    thumbnail_version,
    provenance: {
      provider: PAST_POSTS_PROVIDER,
      origin_handle: bareHandle(raw.provenance.origin_handle),
      original_at: observedAt(raw.provenance.original_at),
    },
  };
}

type RowFacts = { provider: string; enabled: boolean; state: string };

function readDestination(raw: unknown, rows: Map<string, RowFacts>): ReadinessDestination | null {
  if (!isRecord(raw) || typeof raw.account_id !== "string" || typeof raw.state !== "string") {
    return null;
  }
  let oldest: string | null = null;
  let firstOldEnoughOn: string | null = null;
  let drive = false;
  let driveError = false;
  for (const source of Array.isArray(raw.sources) ? raw.sources : []) {
    if (!isRecord(source) || source.assignable !== true || typeof source.source_id !== "string") {
      continue;
    }
    const row = rows.get(source.source_id);
    if (!row?.enabled) continue;
    const at = source.oldest_observed_at;
    if (row.provider === "instagram_past_posts" && typeof at === "string" && !Number.isNaN(Date.parse(at))) {
      if (oldest === null || Date.parse(at) < Date.parse(oldest)) oldest = at;
    }
    const day = observedAt(source.first_old_enough_on);
    if (day && (firstOldEnoughOn === null || day < firstOldEnoughOn)) firstOldEnoughOn = day;
    if (row.provider === "gdrive") {
      drive = true;
      if (row.state === "error") driveError = true;
    }
  }
  return {
    accountId: raw.account_id,
    handle: bareHandle(raw.handle),
    displayName:
      typeof raw.display_name === "string" && raw.display_name.trim() ? raw.display_name : null,
    state: raw.state,
    tone: readinessTone(raw.tone),
    remedy: typeof raw.remedy === "string" ? raw.remedy : null,
    partialCoverage: raw.partial_coverage === true,
    candidates: count(raw.candidates),
    eligible: count(raw.eligible),
    possibleMatch: readPossibleMatch(raw.possible_match),
    leadingExclusion: readLeadingExclusion(raw.leading_exclusion),
    oldestObservedAt: oldest,
    firstOldEnoughOn,
    nextFreeOn: observedAt(raw.next_free_on),
    drive,
    driveError,
    hasFolder: [...rows.values()].some(({ provider }) => provider === "gdrive"),
  };
}

function readGuidance(raw: unknown): Guidance | null {
  if (!isRecord(raw)) return null;
  const active = count(raw.active);
  const ready = count(raw.ready);
  const { intentional } = raw;
  if (active === null || ready === null || !Array.isArray(raw.incomplete)) return null;
  if (intentional !== null && intentional !== "all_inactive" && intentional !== "all_sources_off") {
    return null;
  }
  return {
    active,
    ready,
    intentional,
    incomplete: raw.incomplete.flatMap((entry) =>
      isRecord(entry) && typeof entry.account_id === "string" ? [entry.account_id] : [],
    ),
  };
}

/**
 * The readiness a protocol-2 mix resource carries, or null: for protocol 1,
 * and for a protocol-2 answer without a readable `guidance` (an API a slice
 * behind), whose overview keeps its setup step.
 */
export function parseReadiness(data: unknown): Readiness | null {
  if (!isRecord(data) || data.protocol_version !== 2 || !Array.isArray(data.destinations)) {
    return null;
  }
  const guidance = readGuidance(data.guidance);
  if (!guidance) return null;
  const rows = new Map<string, RowFacts>();
  for (const row of Array.isArray(data.rows) ? data.rows : []) {
    if (isRecord(row) && typeof row.source_id === "string") {
      rows.set(row.source_id, {
        provider: typeof row.provider === "string" ? row.provider : "",
        enabled: row.enabled === true,
        state: typeof row.state === "string" ? row.state : "",
      });
    }
  }
  return {
    destinations: data.destinations.flatMap((raw) => {
      const read = readDestination(raw, rows);
      return read ? [read] : [];
    }),
    guidance,
  };
}

// ── Saying it ───────────────────────────────────────────────────────────────

/** Why a matching post is left out, after "because". The reasons are the
 * suitability function's (`fn_source_asset_suitability`); one this page does not know is said plainly. */
const EXCLUSION_COPY: Record<string, string> = {
  too_recent: "they are newer than the minimum age",
  slide_not_first: "this source uses only the first slide of each carousel",
  credited_excluded: "they credit another account, and credited posts are left out",
  attribution_unknown: "who made them is unknown, and such posts are left out",
  locked: "they were posted recently or are held back",
  live_intent: "they are already planned or waiting for approval",
  unsupported: "their format cannot be posted as a Story",
  unavailable: "they are no longer available",
  awaiting_reobservation: "they are waiting to be indexed again",
  destination_not_allowed: "they cannot be used for this account",
};

/** The count is of items: each slide of a carousel is one. */
export function exclusionSentence({ reason, count: n }: LeadingExclusion): string {
  const why = Object.hasOwn(EXCLUSION_COPY, reason)
    ? EXCLUSION_COPY[reason]
    : "they cannot be used right now";
  return `${n.toLocaleString("en-US")} ${n === 1 ? "item is" : "items are"} left out because ${why}.`;
}

/**
 * Why nothing matches and, where that is only their age, the day the first one
 * is old enough. Beside any other reason the day would read as that one's end.
 */
export function zeroReason({
  leadingExclusion: leading,
  firstOldEnoughOn: day,
}: Pick<DestinationSourceView, "leadingExclusion" | "firstOldEnoughOn">): string {
  if (!leading) return "";
  const date = leading.reason === "too_recent" && day ? longDate(day) : null;
  return `${exclusionSentence(leading)}${date ? ` The first one is old enough to match on ${date}.` : ""}`;
}

/**
 * Its past posts were read to the end and there are none, and no Drive folder is on
 * for it. A post that was indexed is a match or is counted under its reason.
 */
export function noPastPosts(d: ReadinessDestination): boolean {
  return d.state === "zero_eligible" && !d.leadingExclusion && !d.oldestObservedAt && !d.partialCoverage && !d.drive;
}

/** "The next one is free on January 25, 2027.", for an account that has used everything it has. */
export function nextFreeLine(d: ReadinessDestination): string | null {
  const date = d.state === "zero_eligible" && d.nextFreeOn ? longDate(d.nextFreeOn) : null;
  return date ? `The next one is free on ${date}.` : null;
}

/** Its posts only have to get older. */
function waitsForAge(d: ReadinessDestination): boolean {
  return d.state === "zero_eligible" && d.leadingExclusion?.reason === "too_recent";
}

/** How not to wait for the next one, in a workspace without a Drive folder that could fill the time until then. */
export function soonerLine(d: ReadinessDestination): string | null {
  if (waitsForAge(d)) return "To get a Story sooner, lower the minimum age or add a Google Drive folder.";
  return nextFreeLine(d) ? "To go on sooner, add a Google Drive folder." : null;
}

/** How an account is named on the overview: `@handle`, else its name. */
export function readinessName(d: Pick<ReadinessDestination, "handle" | "displayName">): string {
  if (d.handle) return `@${d.handle}`;
  return d.displayName ?? "This account";
}

/**
 * The sentence under an account. Indexing is progress, never completion: no
 * percentage, no promise of all history. While it runs, what is left out so
 * far is said as observed, not as a final yield.
 */
export function readinessDetail(d: ReadinessDestination): string {
  const name = readinessName(d);
  const leading = d.leadingExclusion ? exclusionSentence(d.leadingExclusion) : null;
  const nextFree = nextFreeLine(d);
  switch (d.state) {
    case "inactive":
      return `${name} is disabled or moved, so it is left out of setup.`;
    case "needs_connection":
      return `${name} is not connected to Instagram yet, so nothing is posted to it.`;
    case "needs_reconnect":
      return `${name}'s Instagram access needs reconnecting.`;
    case "sources_off":
      return `Every source is Off, so nothing is drawn for ${name}.`;
    case "no_assignable_source":
      return d.remedy === "enable_history"
        ? `${name}'s past posts are Off, and no Google Drive folder is on.`
        : `${name} has nothing to post from yet.`;
    case "indexing":
      return `Indexing ${name}'s past posts. Matching posts appear as indexing continues.${leading ? ` So far, ${leading}` : ""}`;
    case "zero_eligible":
      if (nextFree) return `Nothing is free for ${name} right now. ${nextFree} ${leading ?? ""}`.trim();
      // "Yet" would have somebody wait for posts that are not there.
      return noPastPosts(d) ? `${name} has no past posts to reuse.` : `No posts match for ${name} yet. ${zeroReason(d)}`.trim();
    case "ready": {
      const n = d.candidates ?? 0;
      const partial = d.partialCoverage ? " Not every past post is indexed yet." : "";
      return `${n.toLocaleString("en-US")} matching ${n === 1 ? "post" : "posts"}. ${MEDIA_CHECKED_COPY}${partial}`;
    }
    case "stalled":
      // The worker starts a spent scan again a day later (`work_loop.REARM_AFTER_SECONDS`).
      return `Indexing ${name}'s past posts has stalled. Storydump tries again within a day.`;
    case "error":
      return `A source ${name} posts from has stopped working.`;
  }
  return `${name} is in a state this page does not recognise.`;
}

/** A day in words, "October 1, 2020": a time's on UTC's clock, so every reader sees the same one, or the day named. */
function longDate(iso: string): string | null {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  return at.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** The oldest indexed post, as coverage evidence and nothing more. */
export function coverageLine({ oldestObservedAt }: Pick<ReadinessDestination, "oldestObservedAt">): string | null {
  const date = oldestObservedAt ? longDate(oldestObservedAt) : null;
  return date ? `Oldest post indexed so far: ${date}.` : null;
}

/** The same on Overview, where the line stands from the start of indexing, so that its first date moves nothing. */
export function overviewCoverage(d: ReadinessDestination): string | null {
  return coverageLine(d) ?? (d.state === "indexing" ? "Oldest post indexed so far: none yet." : null);
}

// ── One source's own status, on the Posting mix card ───────────────────────

/** A badge on a source's row: its words, and the tone it is drawn in. */
export type SourceBadge = { label: string; tone: BadgeTone };

/**
 * The tone of each per-source status that is also a destination state, by the
 * server's own tone names (`vocabulary.READINESS_TONES`, held equal by
 * `wire-contract.test.ts`), through `readinessTone`, the closed table the
 * destination badges use. Partial coverage's is `PARTIAL_COVERAGE_BADGE`'s.
 */
const SOURCE_STATUS_TONE = {
  needs_reconnect: "attention",
  stalled: "problem",
  indexing: "progress",
} as const;

/**
 * The badges for an Instagram source as the viewed destination's entry for it
 * sent it (`destinations[].sources[]`: `needs_reconnect`, `stalled`, `indexing`,
 * `partial_coverage`), in the destination badges' own words and tones. Only a
 * flag the API sent as true draws a badge: one it did not send, or sent false,
 * draws nothing, and nothing here works a status out from anything else.
 *
 * One status, then partial coverage. Stalled is indexing that has missed its
 * progress budget (`instagram_sync.status` sends it only while indexing), and a
 * source that needs reconnecting is not progressing until it does, so of those
 * three the one that says most is drawn, as the destination's own state takes
 * the first that matches (reconnect, then stalled, then indexing), never a
 * contradicting pair ("Indexing" beside "Indexing stalled"). Partial coverage
 * is a separate fact, and is drawn beside any of them.
 */
export function sourceStatusBadges(view: DestinationSourceView | null): SourceBadge[] {
  if (!view) return [];
  const status =
    view.needsReconnect === true
      ? "needs_reconnect"
      : view.stalled === true
        ? "stalled"
        : view.indexing === true
          ? "indexing"
          : null;
  const badges: SourceBadge[] = [];
  if (status) {
    badges.push({
      label: readinessStateLabel(status),
      tone: readinessTone(SOURCE_STATUS_TONE[status]),
    });
  }
  if (view.partialCoverage === true) badges.push({ ...PARTIAL_COVERAGE_BADGE });
  return badges;
}

/**
 * "Indexed back to October 1, 2020": the oldest post indexed from this source,
 * as coverage evidence and nothing more. It says how far back the index
 * reaches, never that the history is all there, and nothing like a progress.
 */
export function indexedBackLine(view: DestinationSourceView | null): string | null {
  const date = view?.oldestObservedAt ? longDate(view.oldestObservedAt) : null;
  return date ? `Indexed back to ${date}` : null;
}

/** Why a source has nothing the viewed account can use, in the overview's words; null while it has something. */
export function sourceZeroLine(view: DestinationSourceView | null): string | null {
  if (view?.candidates !== 0 || !view.leadingExclusion) return null;
  return `${view.indexing ? "So far, " : ""}${zeroReason(view)}`;
}

export type ReadinessLink = { href: string; label: string };

export const ADD_FOLDER: ReadinessLink = { href: RESOLVED_IN.integrations.href, label: "Add a Drive folder" };

/** A stalled scan runs again by itself, so nobody is sent to it. A Drive folder that stopped beside it still has its remedy. */
function runsAgainByItself(d: ReadinessDestination): boolean {
  return d.state === "stalled" && !d.driveError;
}

/** An admin's remedy: a link to where it is done, labelled with the account. */
export function remedyLink(d: ReadinessDestination): ReadinessLink | null {
  const name = readinessName(d);
  switch (d.remedy) {
    case "connect":
      return { href: RESOLVED_IN.accounts.href, label: `Connect ${name}` };
    case "reconnect":
      return { href: RESOLVED_IN.accounts.href, label: `Reconnect ${name}` };
    case "enable_history":
      return { href: RESOLVED_IN.mix.href, label: `Turn on ${name}'s past posts` };
    case "add_source":
      return {
        href: RESOLVED_IN.integrations.href,
        label: d.drive ? `Check ${name}'s Drive folder` : `Add a Drive folder for ${name}`,
      };
    case "review_policy":
      return { href: RESOLVED_IN.mix.href, label: `Review ${name}'s past-posts settings` };
    case "retry":
      if (runsAgainByItself(d)) return null;
      return d.driveError
        ? { href: RESOLVED_IN.integrations.href, label: `Check ${name}'s Drive folder` }
        : { href: RESOLVED_IN.mix.href, label: `Check ${name}'s past posts` };
  }
  return null;
}

/** Where the posts behind these reasons are dealt with. Nothing is set up there, so any member can go. */
const DEALT_WITH: Record<string, ReadinessLink> = {
  live_intent: { href: RESOLVED_IN.queue.href, label: RESOLVED_IN.queue.action },
  locked: { href: LIBRARY_PATH, label: "Open the Library" },
};

/** The way on from a zero the server names no remedy for. */
export function exclusionLink(d: ReadinessDestination): ReadinessLink | null {
  const reason = d.state === "zero_eligible" ? d.leadingExclusion?.reason : undefined;
  return reason && Object.hasOwn(DEALT_WITH, reason) ? DEALT_WITH[reason] : null;
}

/** A member's remedy: who can do it, with no button to a page that refuses them. */
export function remedyAsk(d: ReadinessDestination): string | null {
  const name = readinessName(d);
  switch (d.remedy) {
    case "connect":
      return `Ask an admin to connect ${name}.`;
    case "reconnect":
      return `Ask an admin to reconnect ${name}.`;
    case "enable_history":
      return `Ask an admin to enable ${name}'s past posts or add a Drive folder.`;
    case "add_source":
      return d.drive
        ? `Ask an admin to check ${name}'s Drive folder.`
        : `Ask an admin to add a Drive folder for ${name}.`;
    case "review_policy":
      return `Ask an admin to review ${name}'s past-posts settings${waitsForAge(d) && !d.hasFolder ? " or add a Drive folder" : ""}.`;
    case "retry":
      return runsAgainByItself(d) ? null : `Ask an admin to check the source ${name} posts from.`;
  }
  return null;
}

export type ReadinessLine = {
  key: string;
  name: string;
  badges: { label: string; tone: BadgeTone }[];
  detail: string;
  coverage: string | null;
  action: ReadinessLink | null;
  /** The other way on, where there are two. */
  also?: ReadinessLink;
  ask: string | null;
};

export type ReadinessView = {
  /** All accounts inactive, or every source Off: a choice, said as one. */
  intentional: boolean;
  title: string;
  detail: string | null;
  action: ReadinessLink | null;
  lines: ReadinessLine[];
};

function lineFor(d: ReadinessDestination, isAdmin: boolean): ReadinessLine {
  const sooner = isAdmin && !d.hasFolder ? soonerLine(d) : null;
  return {
    key: d.accountId,
    name: readinessName(d),
    badges: [
      { label: readinessStateLabel(d.state), tone: d.tone },
      ...(d.partialCoverage ? [PARTIAL_COVERAGE_BADGE] : []),
    ],
    detail: `${readinessDetail(d)}${sooner ? ` ${sooner}` : ""}`,
    coverage: overviewCoverage(d),
    action: (isAdmin ? remedyLink(d) : null) ?? exclusionLink(d),
    ...(sooner && { also: ADD_FOLDER }),
    ask: isAdmin ? null : remedyAsk(d),
  };
}

/**
 * The overview's guidance, or null when there is nothing to say (every active
 * account ready, none with partial coverage). The accounts still being set up
 * come first, in the server's order; a ready account with partial coverage
 * follows, since that badge never hides its matching posts. An intentional
 * workspace says its choice with an optional control and no setup pressure.
 */
export function readinessView(
  readiness: Readiness,
  { isAdmin }: { isAdmin: boolean },
): ReadinessView | null {
  const { destinations, guidance } = readiness;
  const byId = new Map(destinations.map((d) => [d.accountId, d]));
  const incomplete = guidance.incomplete.flatMap((id) => {
    const d = byId.get(id);
    return d ? [d] : [];
  });
  const listed = new Set(incomplete.map((d) => d.accountId));
  const partial = destinations.filter(
    (d) => !listed.has(d.accountId) && d.state !== "inactive" && d.partialCoverage,
  );
  const lines = [...incomplete, ...partial].map((d) => lineFor(d, isAdmin));
  if (guidance.intentional === "all_inactive") {
    return {
      intentional: true,
      title: "Every account is inactive",
      detail: "Nothing is scheduled while every account is disabled or moved, so there is nothing to set up.",
      action: isAdmin ? { href: RESOLVED_IN.accounts.href, label: RESOLVED_IN.accounts.action } : null,
      lines,
    };
  }
  if (guidance.intentional === "all_sources_off") {
    return {
      intentional: true,
      title: "Every source is Off",
      detail: `Nothing is drawn while every source is Off. ${isAdmin
        ? "Turn one on in Posting mix whenever you want posts again."
        : "An admin can turn one on in Posting mix."}`,
      action: isAdmin ? { href: RESOLVED_IN.mix.href, label: RESOLVED_IN.mix.action } : null,
      lines,
    };
  }
  if (lines.length === 0) return null;
  return {
    intentional: false,
    title: `${guidance.ready} of ${guidance.active} ${guidance.active === 1 ? "account" : "accounts"} ready`,
    detail: null,
    action: null,
    lines,
  };
}

/**
 * The overview's setup guidance — THE SWITCH between the two protocols, made
 * in one place. *readiness* is `parseReadiness`'s answer for the mix read.
 * Where there is one (protocol 2): with no account to post to, the one step
 * is to connect one (`connectInstagramStep`); otherwise the readiness
 * view, and no row-existence step, since a Drive folder is optional where an
 * account's own past posts serve. Where there is none (protocol 1, or an API
 * that sends none), `nextSetupStep`.
 */
export function overviewSetup(
  readiness: Readiness | null,
  progress: SetupProgress,
  { isAdmin }: { isAdmin: boolean },
): { setupStep: SetupStep | null; readiness: ReadinessView | null } {
  if (readiness === null) return { setupStep: nextSetupStep(progress, { isAdmin }), readiness: null };
  if (readiness.destinations.length === 0) {
    return { setupStep: connectInstagramStep({ isAdmin }), readiness: null };
  }
  return { setupStep: null, readiness: readinessView(readiness, { isAdmin }) };
}

/**
 * Why an account's runway is what it is, for every account that is not ready
 * or inactive: the readiness sentence beside its days of content left.
 */
export function runwayNotes(readiness: Readiness | null): Record<string, string> {
  const notes: Record<string, string> = {};
  for (const d of readiness?.destinations ?? []) {
    if (d.state !== "ready" && d.state !== "inactive") notes[d.accountId] = readinessDetail(d);
  }
  return notes;
}

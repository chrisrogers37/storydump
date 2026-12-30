import { RESOLVED_IN, type Condition } from "./conditions";
import type { SourceRow, WorkspaceConfig } from "./dashboard-payloads";
import { folderLine, sourceFolderName } from "./drive";
import { NON_TERMINAL_STATES } from "./intents";
import { libraryHref } from "./library-query";
import { PAST_POSTS_PROVIDER, provenanceLabel } from "./past-posts-media";
import {
  ADD_FOLDER,
  count,
  exclusionLink,
  exclusionSentence,
  nextFreeLine,
  noPastPosts,
  overviewCoverage,
  readinessDetail,
  readinessView,
  remedyLink,
  soonerLine,
  sourceStatusBadges,
  zeroReason,
  type PossibleMatch,
  type Readiness,
  type ReadinessLink,
} from "./readiness";
import type { RunwayAccount } from "./runway";
import type { SourceMix } from "./source-mix";
import type { ChannelBinding, Destination } from "./types";
import { overviewWaitingLine, waitsFor } from "./waiting";
import { accountScheduleSummary, accountScheduleZone, PAUSED_CHECKS_COPY } from "./schedule";
import { CHECK_DATE_OPTIONS, formatScheduleTime, scheduleInstant } from "./zoned-dates";

const QUEUE = { href: RESOLVED_IN.queue.href, label: RESOLVED_IN.queue.action };
const SCHEDULE = RESOLVED_IN.schedule.href;
const CHECK_SCHEDULE = { href: SCHEDULE, label: "Check schedule" };
const REFRESH = { href: "/dashboard", label: "Refresh status" };
const TELEGRAM = { href: RESOLVED_IN.telegram.href, label: RESOLVED_IN.telegram.action };
/** A linked Telegram account alone gets no message: Stories go to a workspace's chats. */
const ADD_A_CHAT = "To get a message when a Story waits, add a Telegram group.";

export type NextCheck = {
  title: string;
  /** The reads agree on how much matches, so a count of it may stand beside this. */
  supplyKnown: boolean;
  details: string[];
  actions: ReadinessLink[];
  checkClock?: { instant: string; zone: string };
  /** One of the posts counted, and where it came from. An example: nothing has chosen it. */
  possibleMatch?: { post: PossibleMatch; from: string };
  /** Which of the details says how far back the account's posts are indexed: it moves while they are. */
  coverage?: { accountId: string; line: string };
};

/** One account's next regular check, in the words Overview and an empty Queue share. Null when the reads can't confirm it. */
export function nextCheckTime(
  config: WorkspaceConfig,
  account: Destination,
  runway: RunwayAccount | undefined,
  readinessState: string | undefined,
  now: Date,
) {
  // Parallel reads can straddle an account change. Supply alone never decides timing.
  if (readinessState === "inactive" || readinessState === "needs_connection" ||
      readinessState === "needs_reconnect") return null;
  if (config.state !== "active" || config.is_paused !== false || account.state !== "active" ||
      account.credential_status !== "active" || runway?.posting !== true || runway.state !== "active") {
    return null;
  }
  const at = scheduleInstant(account.next_slot_at);
  const zone = accountScheduleZone(account, config);
  if (!at || !zone || at <= now) return null;
  const when = formatScheduleTime(at, zone, CHECK_DATE_OPTIONS);
  const text = `Next scheduled check is ${when}. A check may find nothing to review.`;
  return { when, text, zone, instant: at.toISOString() };
}

/** The Library with only what this account can use, each with its Schedule…. */
export function chooseOneYourself(accountId: string): ReadinessLink {
  return { href: libraryHref({ account: accountId, show: "usable" }), label: "Choose one yourself" };
}

/** The page that sends one first changes this line. */
const NO_EMAIL = "Storydump sends no email when a Story arrives";

/** What the next check brings, and how long it waits, on each page that says nothing is waiting. */
export function afterTheCheck(config: WorkspaceConfig, page: "overview" | "queue"): string {
  const time = waitsFor(config);
  const waits = `waits ${page === "queue" ? "here" : "in the Queue"}${time ? ` for ${time}, then it expires` : ""}`;
  // A rule may approve, and then nobody has to come back.
  if (config.api_publishing_enabled !== false) return `If a Story needs your decision, it ${waits}. ${NO_EMAIL}.`;
  return page === "queue" ? `If it finds something, your Story ${waits}. ${NO_EMAIL}.`
    : `If the check finds something, your Story ${waits}. ${NO_EMAIL}, so come back ${time ? "within that time" : "then"}.`;
}

function publishingCopy(config: WorkspaceConfig, hasOpenWork: boolean) {
  if (config.api_publishing_enabled === false) {
    const current = "Direct publishing is off for new approvals.";
    return hasOpenWork ? current : `${current} If a Story is waiting for your decision, you post it yourself in Instagram.`;
  }
  if (config.api_publishing_enabled === true) {
    if (config.dry_run_mode === true) return "New API approvals simulate publishing. Rules can approve a Story for simulation.";
    if (config.dry_run_mode === false) return "Under current settings, rules can approve and publish eligible new Stories without another tap.";
  }
  return null;
}

/**
 * Why nothing matches when nothing is left out either: a folder is not syncing or has
 * not finished its first sync, or the sources that are on hold no item. Empty otherwise.
 *
 * It speaks of the Library, not of the sources: one that is Off can hold items, and one
 * that is on can have some that no sync has brought in.
 */
function emptyReason(mix: SourceMix, accountId: string, sourceRows: readonly SourceRow[]): string {
  const views = mix.destinations.find((d) => d.accountId === accountId)?.sources ?? [];
  const on = mix.rows.filter((row) => row.enabled).map((row) => ({
    row,
    source: sourceRows.find((source) => source.id === row.sourceId),
    view: views.find((view) => view.sourceId === row.sourceId) ?? null,
  }));
  const unread = on.flatMap(({ row, source }) => {
    if (row.provider !== "gdrive" || !source || (source.state === "active" && source.last_sync_success_at)) return [];
    return folderLine(sourceFolderName(source), source.state === "active" ? "not_synced" : source.state);
  });
  if (unread.length > 0) return unread.join(" ");
  const nothing = on.every(({ row, source, view }) =>
    source && row.mediaCount === 0 && sourceStatusBadges(view).length === 0);
  return nothing ? "Nothing from the sources that are on is in the Library yet." : "";
}

/** Facts for one already identified destination. Each read can be a different snapshot. */
export function describeNextCheck({
  workspaceId, config, account, runway, readiness, mix, sourceRows, conditions, bindings, intentsByState, firstWaitsUntil, now,
}: {
  workspaceId: string;
  config: WorkspaceConfig;
  account: Destination;
  runway: RunwayAccount | undefined;
  readiness: Readiness | null;
  mix: SourceMix | null;
  sourceRows: readonly SourceRow[];
  conditions: readonly Condition[];
  /** The chats this workspace's Stories are sent to. */
  bindings: readonly Pick<ChannelBinding, "state">[];
  intentsByState: Record<string, number>;
  /** `stats.first_waits_until`. */
  firstWaitsUntil?: string | null;
  now: Date;
}): NextCheck {
  if (config.id !== workspaceId) {
    return { title: "Next step", supplyKnown: false, details: ["We can’t confirm this workspace’s status."], actions: [REFRESH] };
  }

  const destination = readiness?.destinations.length === 1 && readiness.destinations[0].accountId === account.id
    ? readiness.destinations[0] : null;
  const details: string[] = [];
  const actions: ReadinessLink[] = [];
  const hasOpenWork = NON_TERMINAL_STATES.some((state) => intentsByState[state] > 0);
  if (hasOpenWork) {
    details.push(overviewWaitingLine(intentsByState.awaiting_approval, firstWaitsUntil, config.tz)
      ?? "Check current Story activity in Queue.");
    actions.push(QUEUE);
  }
  for (const condition of conditions) {
    details.push(condition.text);
    actions.push({ href: condition.href, label: condition.action });
  }
  if (config.is_paused === true) {
    details.push(PAUSED_CHECKS_COPY);
    actions.push(CHECK_SCHEDULE);
  }

  const candidates = count(destination?.candidates);
  let possibleMatch: NextCheck["possibleMatch"];
  let coverage: NextCheck["coverage"];
  const supplyKnown = mix !== null && destination !== null && candidates !== null &&
    candidates === count(runway?.candidates) && (destination.state === "ready" ? candidates > 0 : candidates === 0);
  // None at all: one that is Off can be revisited in Posting mix.
  const noFolder = supplyKnown && !mix.rows.some((row) => row.provider === "gdrive");
  const sooner = noFolder && destination ? soonerLine(destination) : null;
  if (!supplyKnown) {
    details.push("We can’t confirm your matches right now.");
    actions.push(REFRESH);
  } else if (candidates > 0) {
    // Name a source only when it accounts for every match. Off rows can still be assignable.
    const sources = mix.destinations.find((d) => d.accountId === account.id)?.sources
      .filter((s) => s.assignable === true && s.candidates !== 0);
    const provider = sources?.length === 1 && sources[0].candidates === candidates
      ? mix.rows.find((row) => row.enabled && row.sourceId === sources[0].sourceId)?.provider : null;
    const from = provider === PAST_POSTS_PROVIDER ? " from past posts" : provider === "gdrive" ? " from Google Drive" : "";
    details.push(`${candidates} possible ${candidates === 1 ? "match" : "matches"}${from}.`);
    const post = destination.possibleMatch;
    if (post) possibleMatch = { post, from: provenanceLabel(post.provenance, config.tz ?? "UTC") };
  } else if (noFolder && noPastPosts(destination) && mix.rows.every((row) => !row.enabled || row.mediaCount === 0)) {
    details.push(`${readinessDetail(destination)} To get Stories, add a Google Drive folder with photos or videos.`);
  } else if (destination.state === "zero_eligible") {
    const nextFree = nextFreeLine(destination);
    if (nextFree) {
      details.push(`Nothing is free to post right now. ${nextFree}`);
      if (destination.leadingExclusion) details.push(exclusionSentence(destination.leadingExclusion));
    } else {
      details.push("No matches found so far.");
      const why = zeroReason(destination) || emptyReason(mix, account.id, sourceRows);
      if (why) details.push(why);
    }
    if (sooner) details.push(sooner);
  }
  if (destination && destination.state !== "ready" && destination.state !== "zero_eligible") {
    details.push(readinessDetail(destination));
  }
  if (destination) {
    const wayOn = remedyLink(destination) ?? exclusionLink(destination);
    if (wayOn) actions.push(wayOn);
    if (readiness?.guidance.intentional) {
      // The owner can revisit a deliberate choice even when no remedy is required.
      const optional = readinessView(readiness, { isAdmin: true })?.action;
      if (optional) actions.push(optional);
    }
    // Keep Off a valid choice.
    const keepsOff = destination.state === "sources_off" || destination.remedy === "enable_history";
    if (noFolder && keepsOff) {
      details.push("To keep past posts Off, you can use a Google Drive folder with eligible photos or videos.");
    }
    if (sooner || (noFolder && keepsOff)) actions.push(ADD_FOLDER);
    if (destination.partialCoverage) details.push("Past-post coverage is partial.");
    const line = overviewCoverage(destination);
    if (line) {
      details.push(line);
      coverage = { accountId: account.id, line };
    }
  }

  if (supplyKnown) {
    const verified = count(runway?.verified_ready);
    if (verified === null || verified !== count(destination.eligible) ||
        (runway?.eligible !== undefined && verified !== count(runway.eligible)) || verified > candidates) {
      details.push("We can’t confirm how many files are verified.");
      actions.push(REFRESH);
    } else if (verified === 0 && candidates > 0) {
      details.push("No files verified yet.");
    } else if (verified > 0) {
      details.push(verified === 1 ? "1 file verified for selection." : `${verified} files verified for selection.`);
    }
  }

  const time = nextCheckTime(config, account, runway, destination?.state, now);
  const leads = time !== null && !hasOpenWork && conditions.length === 0 && supplyKnown && candidates > 0;
  if (leads) {
    const noChat = !bindings.some((chat) => chat.state === "active");
    details.unshift(`Nothing is waiting. The next check is ${time.when}.`, afterTheCheck(config, "overview"), ...(noChat ? [ADD_A_CHAT] : []));
    actions.unshift(chooseOneYourself(account.id));
    if (noChat) actions.push(TELEGRAM);
  } else if (actions.length === 0) {
    // No page leads to one where nothing is, and the Queue is empty here.
    actions.push(REFRESH);
  }

  const configured = accountScheduleSummary(account, config);
  if (configured) details.push(`${configured.label}’s saved schedule · ${configured.details}.`);
  if (time) {
    if (!leads) details.push(time.text);
  } else if (config.is_paused !== true) {
    details.push("We can’t confirm the next scheduled check.");
  }

  const mode = publishingCopy(config, hasOpenWork);
  details.push(mode ?? "We can’t confirm the publishing settings.");
  // Repeated destinations are dropped below; the first label wins.
  actions.push(QUEUE, mode === null ? { href: SCHEDULE, label: "Check publishing settings" } : CHECK_SCHEDULE);

  return {
    title: config.name?.trim() ? `Next step for ${config.name}` : "Next step",
    supplyKnown,
    details,
    ...(time && { checkClock: { instant: time.instant, zone: time.zone } }),
    ...(possibleMatch && { possibleMatch }),
    ...(coverage && { coverage }),
    actions: actions.filter((action, index) => actions.findIndex(({ href }) => href === action.href) === index),
  };
}

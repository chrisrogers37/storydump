import { RESOLVED_IN, type Condition } from "./conditions";
import type { WorkspaceConfig } from "./dashboard-payloads";
import { NON_TERMINAL_STATES } from "./intents";
import {
  count,
  coverageLine,
  exclusionSentence,
  readinessDetail,
  readinessView,
  remedyLink,
  type Readiness,
  type ReadinessLink,
} from "./readiness";
import type { RunwayAccount } from "./runway";
import type { SourceMix } from "./source-mix";
import type { Destination } from "./types";
import { instant } from "./zoned-dates";

const QUEUE = { href: RESOLVED_IN.queue.href, label: RESOLVED_IN.queue.action };
const SCHEDULE = "/dashboard/settings?tab=general";
const CHECK_SCHEDULE = { href: SCHEDULE, label: "Check schedule" };
const REFRESH = { href: "/dashboard", label: "Refresh status" };

export type NextCheck = {
  title: string;
  details: string[];
  actions: ReadinessLink[];
};

function nextCheckTime(
  config: WorkspaceConfig,
  account: Destination,
  runway: RunwayAccount | undefined,
  now: Date,
) {
  if (config.state !== "active" || config.is_paused !== false || account.state !== "active" ||
      account.credential_status !== "active" || runway?.posting !== true || runway.state !== "active") {
    return null;
  }
  const { next_slot_at: cursor } = account;
  // An unzoned value would be read in the process's local zone.
  if (typeof cursor !== "string" || !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(cursor)) {
    return null;
  }
  const localDate = cursor.slice(0, 10);
  const calendarDate = new Date(`${localDate}T00:00:00Z`);
  // Date normalizes some impossible days (for example February 30).
  if (!Number.isFinite(calendarDate.getTime()) || calendarDate.toISOString().slice(0, 10) !== localDate) return null;
  const at = instant(cursor);
  if (!(at.getTime() > now.getTime())) return null;
  const zone = account.tz === null ? config.tz : account.tz;
  if (typeof zone !== "string" || !/^[A-Za-z]/.test(zone)) return null;

  try {
    const date = at.toLocaleDateString("en-US", {
      timeZone: zone, weekday: "long", month: "short", day: "numeric",
      ...(at.getUTCFullYear() === now.getUTCFullYear() ? {} : { year: "numeric" }),
    });
    const time = at.toLocaleTimeString("en-US", {
      timeZone: zone, hour: "numeric", minute: "2-digit", timeZoneName: "short",
    });
    return `${date} at ${time}`;
  } catch {
    // Bad settings should stay unknown. Do not silently offer a time in UTC.
    return null;
  }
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

/** Facts for one already identified destination. Each read can be a different snapshot. */
export function describeNextCheck({
  workspaceId, config, account, runway, readiness, mix, conditions, intentsByState, now,
}: {
  workspaceId: string;
  config: WorkspaceConfig;
  account: Destination;
  runway: RunwayAccount | undefined;
  readiness: Readiness | null;
  mix: SourceMix | null;
  conditions: readonly Condition[];
  intentsByState: Record<string, number>;
  now: Date;
}): NextCheck {
  if (config.id !== workspaceId) {
    return { title: "Next step", details: ["We can’t confirm this workspace’s status."], actions: [REFRESH] };
  }

  const destination = readiness?.destinations.length === 1 && readiness.destinations[0].accountId === account.id
    ? readiness.destinations[0] : null;
  const details: string[] = [];
  const actions: ReadinessLink[] = [];
  const hasOpenWork = NON_TERMINAL_STATES.some((state) => intentsByState[state] > 0);
  if (hasOpenWork) {
    details.push("Check current Story activity in Queue.");
    actions.push(QUEUE);
  }
  for (const condition of conditions) {
    details.push(condition.text);
    actions.push({ href: condition.href, label: condition.action });
  }
  if (config.is_paused === true) {
    details.push("This workspace is paused. New scheduled checks are on hold.");
    actions.push(CHECK_SCHEDULE);
  }

  const candidates = count(destination?.candidates);
  const supplyKnown = mix !== null && destination !== null && candidates !== null &&
    candidates === count(runway?.candidates) && (destination.state === "ready" ? candidates > 0 : candidates === 0);
  if (!supplyKnown) {
    details.push("We can’t confirm your matches right now.");
    actions.push(REFRESH);
  } else if (candidates > 0) {
    // Use the source label only when this destination attributes all matches to past posts.
    const sources = mix.destinations.find((d) => d.accountId === account.id)?.sources.filter((s) => s.assignable === true);
    const fromPastPosts = sources?.length === 1 && sources[0].candidates === candidates &&
      mix.rows.some((row) => row.sourceId === sources[0].sourceId && row.provider === "instagram_past_posts");
    details.push(`${candidates} possible ${candidates === 1 ? "match" : "matches"}${fromPastPosts ? " from past posts" : ""}.`);
  } else if (destination.state === "zero_eligible") {
    details.push("No matches found so far.");
    if (destination.leadingExclusion) details.push(exclusionSentence(destination.leadingExclusion));
  }
  if (destination && destination.state !== "ready" && destination.state !== "zero_eligible") {
    details.push(readinessDetail(destination));
  }
  if (destination) {
    const remedy = remedyLink(destination);
    if (remedy) actions.push(remedy);
    if (readiness?.guidance.intentional) {
      // The owner can revisit a deliberate choice even when no remedy is required.
      const optional = readinessView(readiness, { isAdmin: true })?.action;
      if (optional) actions.push(optional);
    }
    if (destination.partialCoverage) details.push("Past-post coverage is partial.");
    const coverage = coverageLine(destination);
    if (coverage) details.push(coverage);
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

  // Parallel reads can straddle an account change. Supply alone never decides timing.
  const inactive = destination?.state === "inactive" || destination?.state === "needs_connection" ||
    destination?.state === "needs_reconnect";
  const time = inactive ? null : nextCheckTime(config, account, runway, now);
  if (time) {
    details.push(`Next scheduled check is ${time}. A check may find nothing to review.`);
  } else if (config.is_paused !== true) {
    details.push("We can’t confirm the next scheduled check.");
  }

  const mode = publishingCopy(config, hasOpenWork);
  details.push(mode ?? "We can’t confirm the publishing settings.");
  // Repeated destinations are dropped below; the first label wins.
  actions.push(QUEUE, mode === null ? { href: SCHEDULE, label: "Check publishing settings" } : CHECK_SCHEDULE);

  return {
    title: config.name?.trim() ? `Next step for ${config.name}` : "Next step",
    details,
    actions: actions.filter((action, index) => actions.findIndex(({ href }) => href === action.href) === index),
  };
}

import { REVIEW_REQUIRED_STATE, type SourceRow, type StatsResponse, type WorkspaceConfig } from "./dashboard-payloads";
import {
  connectControlFor,
  destinationConnectionCaption,
  destinationIsActive,
  destinationName,
  destinationStateBadge,
} from "./destination";
import { listedDriveSources, sourceFolderName, sourceStateLabel } from "./drive";
import { POSTING_MIX_HREF, TELEGRAM_ID } from "./fragment-scroll";
import type { Intent } from "./intents";
import type { RunwayAccount } from "./runway";
import type { ChannelBinding, Destination } from "./types";
import { CHECK_DATE_OPTIONS, formatInZone, scheduleInstant } from "./zoned-dates";

/**
 * What needs the workspace's attention — the overview's condition surface.
 *
 * DERIVED, NEVER AN INBOX. Every line is a fact the database already holds (a
 * destination's state or Instagram access, a folder's sync state, a post
 * parked for review, the days since one went out), read through the payloads
 * the tabs render, in the tabs' own words where they have them. Nothing writes
 * a notification, so nothing here can be stale, unread, or disagree with the
 * row it describes: a condition clears when its row does. An inbox would need a
 * writer, a read state and a dedup policy, and could drift from the thing it
 * reports.
 *
 * This is the pull half of the rule every producer follows — a condition is
 * never gated on a channel. Whatever was or was not pushed, it renders here.
 */

/** Where each kind of condition is resolved: the tab, and the label that says so. */
export const RESOLVED_IN = {
  accounts: { href: "/dashboard/settings?tab=accounts", action: "Open Connections" },
  schedule: { href: "/dashboard/settings?tab=general", action: "Check schedule" },
  integrations: { href: "/dashboard/settings?tab=integrations", action: "Open Connections" },
  queue: { href: "/dashboard/queue", action: "Open Queue" },
  /** The Telegram card, on Connections: the groups Stories are sent to. */
  telegram: { href: `/dashboard/settings?tab=connections#${TELEGRAM_ID}`, action: "Open Telegram settings" },
  /** The Posting mix card, on General: sources, their On/Off and past-posts settings. */
  mix: { href: POSTING_MIX_HREF, action: "Open Posting mix" },
} as const;

/**
 * The all-clear, naming every kind of condition `deriveConditions` checks, so
 * it claims no more than was looked at. A new kind is a new clause here. The
 * lines of `stoppedConditions` have none: they are looked for only while the
 * schedule posts, and the all-clear stands in a paused workspace too.
 *
 * A post parked for review "needs attention", the Queue's own badge for it. A
 * post waiting for a tap is the Queue's ordinary work, not a condition, so the
 * all-clear must not read as if none were waiting (#1649).
 */
export const ALL_CLEAR_DETAIL =
  "No account needs reconnecting, no Drive folder has stopped syncing, and no post needs attention.";

export type Condition = {
  /** Stable per row, for React's key. */
  key: string;
  /** What is wrong, naming the thing the way its tab names it. */
  text: string;
  /** The tab where it is resolved. */
  href: string;
  /** The link's label — where it goes, never an action it does not take. */
  action: string;
};

export type ConditionInputs = {
  accounts: Pick<
    Destination,
    "id" | "handle" | "display_name" | "state" | "credential_status"
  >[];
  sources: Pick<SourceRow, "id" | "provider" | "state" | "folder_name" | "removed">[];
  /** `stats.intents_by_state` — counted where the rows are, never a bounded list re-summed. */
  intentsByState: Record<string, number>;
};

/** Why a destination needs attention, in the Accounts tab's words — or null. */
function destinationReason(account: ConditionInputs["accounts"][number]): string | null {
  // State first: a destination the clock will not act on is the stronger
  // fact, and its badge already says why.
  if (!destinationIsActive(account.state)) {
    return destinationStateBadge(account.state).label;
  }
  // An active destination whose Instagram access died says so on its row; the
  // overview must not show an all-clear beside that. A destination posted to
  // by hand was never connected, and that is not a fault.
  if (connectControlFor(account.credential_status)?.kind === "reconnect") {
    return destinationConnectionCaption(account.credential_status);
  }
  return null;
}

export function deriveConditions({
  accounts,
  sources,
  intentsByState,
}: ConditionInputs): Condition[] {
  const conditions: Condition[] = [];

  for (const account of accounts) {
    const reason = destinationReason(account);
    if (reason === null) continue;
    conditions.push({
      key: `account:${account.id}`,
      text: `${destinationName(account)} — ${reason}`,
      ...RESOLVED_IN.accounts,
    });
  }

  // `error` is the state reserved for a failed sync, which stops the folder
  // until a reconnect or a re-pick re-arms it. A removed or disconnected
  // folder is `paused`: a decision, not a condition. The line leads to the
  // Drive card, so it names what that card lists: never past posts.
  for (const source of listedDriveSources(sources)) {
    if (source.state !== "error") continue;
    conditions.push({
      key: `source:${source.id}`,
      text: `${sourceFolderName(source)} — ${sourceStateLabel(source.state)}`,
      ...RESOLVED_IN.integrations,
    });
  }

  // `review_required` is the one intent state that waits on the workspace:
  // the Queue resolves it. Every other open state is the Queue's ordinary work.
  const review = intentsByState[REVIEW_REQUIRED_STATE] ?? 0;
  if (review > 0) {
    conditions.push({
      key: REVIEW_REQUIRED_STATE,
      text: review === 1 ? "1 post needs attention" : `${review} posts need attention`,
      ...RESOLVED_IN.queue,
    });
  }

  return conditions;
}

/** When the newest of these Stories reached the state it is in, or 0 for none. */
function newestEnd(stories: Pick<Intent, "entered_state_at">[]): number {
  return Math.max(0, ...stories.map((story) => scheduleInstant(story.entered_state_at)?.getTime() ?? 0));
}

/**
 * What shows that Stories no longer go out where nothing the workspace holds is
 * broken. Looked for only while they should: the clock posts for an account
 * (never in a paused workspace), and approvals don't simulate.
 *
 * STOPPED is three days without a post, a skip or a rejection. A Story comes up
 * every day and by default waits a day for its answer, so by then two in a row
 * have expired, and a weekend is shorter. Where nobody has ever answered one, it
 * is two days since the first expired. The last one must have expired within
 * two days: an older one is from before a pause or a reconnect, and the Stories
 * since have not had their day.
 *
 * NO GROUP is said only beside that. `revoked` is a group the bot was thrown
 * out of and one an admin removed alike, and a workspace that answers in the
 * Queue needs none.
 *
 * LATE is a folder without a sync for two days: it syncs every six hours, and a
 * day after a sync whose retries all failed. Until then, and right after a
 * reconnect, `next_sync_at` is past or empty and the folder is not late yet.
 * It is said only where one of the outcomes in `history` is a real post.
 */
export function stoppedConditions({ runway, config, history, expired, unanswered, bindings, sources, isAdmin, now }: {
  runway: Pick<RunwayAccount, "posting">[];
  config: Pick<WorkspaceConfig, "dry_run_mode" | "api_publishing_enabled" | "tz">;
  /** The newest outcomes: posted, skipped, rejected. */
  history: Pick<Intent, "state" | "published_via" | "entered_state_at">[];
  /** The newest Story that expired. */
  expired: Pick<Intent, "entered_state_at">[];
  /** `stats.expired_unanswered`. */
  unanswered: StatsResponse["expired_unanswered"];
  bindings: Pick<ChannelBinding, "channel" | "state">[];
  sources: Pick<
    SourceRow, "id" | "provider" | "state" | "folder_name" | "removed" | "last_sync_success_at" | "next_sync_at"
  >[];
  /** Whether this person may add a Telegram group. */
  isAdmin: boolean;
  now: Date;
}): Condition[] {
  if (config.dry_run_mode !== false || !runway.some((account) => account.posting)) return [];

  const conditions: Condition[] = [];
  const daysSince = (at: number) => (now.getTime() - at) / (24 * 60 * 60 * 1000);
  const date = (at: number) => formatInZone(new Date(at), config.tz ?? "UTC", CHECK_DATE_OPTIONS);

  const answered = newestEnd(history);
  const since = scheduleInstant(unanswered?.since ?? null)?.getTime();
  const away = since !== undefined && (answered ? daysSince(answered) >= 3 : daysSince(since) >= 2);
  if (unanswered && away && daysSince(newestEnd(expired)) < 2) {
    const one = unanswered.count === 1;
    // Within the last six days a weekday names one day alone.
    const day = daysSince(since) < 6
      ? formatInZone(new Date(since), config.tz ?? "UTC", { weekday: "long" }) : date(since);
    // Where people post by hand, all that is known is what they marked.
    const posted = config.api_publishing_enabled ? "posted" : "marked as posted";
    conditions.push({
      key: "posting_stopped",
      text: `${unanswered.count.toLocaleString("en-US")} ${one ? "Story" : "Stories"} expired since ${day}${
        one ? ` and wasn't ${posted}` : `, none was ${posted}`}. Stories wait in the Queue for an answer, then expire.`,
      ...RESOLVED_IN.queue,
    });
    const groupIsGone = bindings.some((chat) => chat.channel === "telegram_group") &&
      !bindings.some((chat) => chat.state === "active");
    if (isAdmin && groupIsGone) {
      conditions.push({
        key: "telegram_group",
        text: "No Telegram group any more. Nobody is told when a Story waits.",
        ...RESOLVED_IN.telegram,
      });
    }
  }

  if (!history.some((story) => story.state === "posted" && story.published_via !== "dry_run")) return conditions;
  for (const source of listedDriveSources(sources)) {
    const synced = scheduleInstant(source.last_sync_success_at)?.getTime();
    const nextTry = scheduleInstant(source.next_sync_at);
    if (source.state !== "active" || !synced || daysSince(synced) < 2 || !nextTry || nextTry <= now) continue;
    conditions.push({
      key: `source:${source.id}`,
      text: `${sourceFolderName(source)} hasn't synced since ${date(synced)}.`,
      ...RESOLVED_IN.integrations,
    });
  }

  return conditions;
}

/**
 * The first setup step a workspace has not taken, for the overview to point
 * at instead of an all-clear: a brand-new workspace has nothing that needs
 * attention only because it has nothing at all, and "nothing needs your
 * attention" would read as "you are done".
 *
 * Two steps, in the order the setup guide takes them: an Instagram account to
 * post to (a destination exists only once one was connected), then a Drive
 * folder to post from. A folder counts while it is CONNECTED — not removed,
 * whatever its state; the API's own definition (`CONNECTED_SQL`).
 *
 * Both steps are an admin's (`connect_account`, the Drive connect), so a
 * member is told who is doing it, with no button to a page that refuses them.
 */
export type SetupStep = {
  /** 1-based, of `SETUP_STEP_COUNT`. Absent from a step that stands alone. */
  number?: number;
  title: string;
  detail: string;
  /** Absent for a member, who waits on an admin. */
  href?: string;
  action?: string;
};

export type SetupProgress = { accounts: unknown[]; sources: Pick<SourceRow, "removed">[] };

const SETUP_STEPS: {
  missing: (p: SetupProgress) => boolean;
  step: Required<Omit<SetupStep, "number">>;
  /** What a member sees instead: no button, and nothing they can't do. */
  waiting: Pick<SetupStep, "title" | "detail">;
}[] = [
  {
    missing: ({ accounts }) => accounts.length === 0,
    step: {
      title: "Connect your Instagram account to get started",
      detail: "That's the account your Stories will be posted to.",
      ...RESOLVED_IN.accounts,
    },
    waiting: {
      title: "Waiting on an admin to connect Instagram",
      detail: "That's the account your Stories will be posted to.",
    },
  },
  {
    missing: ({ sources }) => !sources.some((s) => !s.removed),
    step: {
      title: "Connect Google Drive and pick a folder",
      detail: "Storydump picks each Story from the photos and videos in the folders you choose.",
      ...RESOLVED_IN.integrations,
    },
    waiting: {
      title: "Waiting on an admin to connect Google Drive",
      detail: "Storydump picks each Story from the photos and videos in the folders an admin connects.",
    },
  },
];

export const SETUP_STEP_COUNT = SETUP_STEPS.length;

export function nextSetupStep(
  progress: SetupProgress,
  { isAdmin = true }: { isAdmin?: boolean } = {},
): SetupStep | null {
  const index = SETUP_STEPS.findIndex(({ missing }) => missing(progress));
  if (index < 0) return null;
  const { step, waiting } = SETUP_STEPS[index];
  const number = index + 1;
  return { number, ...(isAdmin ? step : waiting) };
}

/**
 * The step of a workspace whose accounts can post from their own past posts,
 * while it has no account. It stands alone: a Drive folder is optional there.
 */
export function connectInstagramStep({ isAdmin }: { isAdmin: boolean }): SetupStep {
  const { step, waiting } = SETUP_STEPS[0];
  return isAdmin ? step : waiting;
}

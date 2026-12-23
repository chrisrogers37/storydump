import { REVIEW_REQUIRED_STATE, type SourceRow } from "./dashboard-payloads";
import {
  connectControlFor,
  destinationConnectionCaption,
  destinationIsActive,
  destinationName,
  destinationStateBadge,
} from "./destination";
import { listedDriveSources, sourceFolderName, sourceStateLabel } from "./drive";
import { POSTING_MIX_HREF } from "./fragment-scroll";
import type { Destination } from "./types";

/**
 * What needs the workspace's attention — the overview's condition surface.
 *
 * DERIVED, NEVER AN INBOX. Every line is a fact the database already holds (a
 * destination's state or Instagram access, a folder's sync state, a post
 * parked for review), read through the payloads the tabs render and in
 * the tabs' own words. Nothing writes a notification, so nothing here can be
 * stale, unread, or disagree with the row it describes: a condition clears
 * when its row does. An inbox would need a writer, a read state and a dedup
 * policy, and could drift from the thing it reports.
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
  /** The Posting mix card, on General: sources, their On/Off and past-posts settings. */
  mix: { href: POSTING_MIX_HREF, action: "Open Posting mix" },
} as const;

/**
 * The all-clear, naming every kind of condition `deriveConditions` checks, so
 * it claims no more than was looked at. A new kind is a new clause here.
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
  sources: Pick<SourceRow, "id" | "provider" | "state" | "folder_name">[];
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

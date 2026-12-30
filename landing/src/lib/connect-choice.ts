import { callBff } from "./bff";
import {
  destinationConnectRefusalCopy,
  requestDestinationConnect,
  requestWorkspaceConnect,
} from "./destination";
import { bareHandle, isDecimalString } from "./source-mix";
import { SOURCE_REFUSAL_COPY, sourceRefusalCopy } from "./source-refusals";

/** Reads the API's Instagram history choice and starts only after explicit confirmation. */
export type ConnectEntry = "add" | "first_connect" | "reconnect";

/** One row of the mix an On choice would leave. */
export type ResetRow = {
  /** Null for the account being connected, whose source does not exist yet. */
  sourceId: string | null;
  provider: string;
  /** A folder's name, a past-posts source's handle; null for an account not yet known. */
  name: string | null;
  /** The share after the reset, as sent; `"0"` is a source that stays Off. */
  targetShare: string;
};

export type ConnectPreview = {
  /** Whether past posts are a choice here at all. */
  pastPostsAvailable: boolean;
  entry: ConnectEntry;
  /** The named account's handle, without the `@`; null for the header's Add. */
  handle: string | null;
  /** The switch's default (add, first connect). */
  defaultOn: boolean;
  /** The setting a reconnect keeps; null for every other entry. */
  savedEnabled: boolean | null;
  /** The revision a choice is checked against; null where there is no choice. */
  expectedMixRevision: number | null;
  previewVersion: number;
  /** The equal shares an On choice would leave; null when nothing would reset. */
  reset: ResetRow[] | null;
};

/** The one preview shape this page knows how to show and answer. */
const PREVIEW_VERSION = 1;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readResetRow(raw: unknown): ResetRow | null {
  if (!isRecord(raw) || typeof raw.provider !== "string" || !raw.provider.trim() ||
      !isDecimalString(raw.target_share) || Number(raw.target_share) > 1) return null;
  if (raw.source_id !== null && (typeof raw.source_id !== "string" || !raw.source_id.trim())) return null;
  return {
    sourceId: raw.source_id,
    provider: raw.provider,
    name: typeof raw.name === "string" && raw.name.trim() ? raw.name : null,
    targetShare: raw.target_share,
  };
}

function readEqualReset(raw: Record<string, unknown>): ResetRow[] | null {
  if (raw.mode_after !== "equal" || !Array.isArray(raw.rows_after)) return null;
  const rows: ResetRow[] = [];
  const sourceIds = new Set<string | null>();
  for (const entry of raw.rows_after) {
    const row = readResetRow(entry);
    if (!row || sourceIds.has(row.sourceId)) return null;
    sourceIds.add(row.sourceId);
    rows.push(row);
  }
  const prospective = rows.find((row) => row.sourceId === null);
  if (prospective?.provider !== "instagram_past_posts") return null;
  const expected = Number(prospective.targetShare);
  if (expected <= 0) return null;

  // Check that the disclosed percentages form an equal mix. The server
  // supplies the shares, including sources that remain Off.
  const shares = rows.map((row) => Number(row.targetShare));
  if (shares.some((share) => share !== 0 && Math.abs(share - expected) > Number.EPSILON) ||
      Math.abs(shares.reduce((sum, share) => sum + share, 0) - 1) > Number.EPSILON * rows.length) return null;
  return rows;
}

/**
 * A preview as the dialog's model, or null when it is not one this page can
 * answer. STRICT where the start is built from it: a choice is sent with the
 * revision and the version read here, so a preview missing either, or of a
 * version this page does not know, starts nothing rather than a guess. The
 * reset rows are what the switch promises, so a malformed one is no preview.
 */
export function parseConnectPreview(data: unknown): ConnectPreview | null {
  if (!isRecord(data) || typeof data.past_posts_available !== "boolean") return null;
  const { entry, history } = data;
  if (entry !== "add" && entry !== "first_connect" && entry !== "reconnect") return null;
  if (!isRecord(history)) return null;
  const pastPostsAvailable = data.past_posts_available;
  const choosing = pastPostsAvailable && entry !== "reconnect";
  const revision = data.expected_mix_revision;
  if (
    choosing &&
    (history.editable !== true ||
      typeof history.default !== "boolean" ||
      !Number.isSafeInteger(revision) ||
      (revision as number) < 0 ||
      data.preview_version !== PREVIEW_VERSION)
  ) {
    return null;
  }
  if (entry === "reconnect" && pastPostsAvailable && typeof history.saved_enabled !== "boolean") {
    return null;
  }
  let reset: ResetRow[] | null = null;
  if (choosing) {
    if (!isRecord(data.reset) || typeof data.reset.applies !== "boolean") return null;
    if (data.reset.applies) {
      reset = readEqualReset(data.reset);
      if (!reset) return null;
    }
  }
  return {
    pastPostsAvailable,
    entry,
    handle: bareHandle(data.handle),
    defaultOn: choosing && history.default === true,
    savedEnabled: typeof history.saved_enabled === "boolean" ? history.saved_enabled : null,
    expectedMixRevision: choosing ? (revision as number) : null,
    previewVersion: PREVIEW_VERSION,
    reset,
  };
}

/**
 * What the start posts. `{}` where past posts are no choice: the empty start,
 * byte for byte. `{"past_posts_choice": null}` for a reconnect, which keeps its
 * saved setting and must carry no choice. Otherwise the choice, with the
 * revision and version of the preview it was made on.
 */
export function startBody(preview: ConnectPreview, useHistory: boolean): Record<string, unknown> {
  if (!preview.pastPostsAvailable) return {};
  if (preview.entry === "reconnect") return { past_posts_choice: null };
  return {
    past_posts_choice: {
      use_history: useHistory,
      expected_mix_revision: preview.expectedMixRevision,
      preview_version: preview.previewVersion,
    },
  };
}

// ── The two doors and the flow over them ───────────────────────────────────

/** The connect a person pressed: the header's Add, or one row's. */
export type ConnectTarget = { workspaceId: string; accountId: string | null };

export const UNREADABLE_PREVIEW = "unreadable_preview";

export type ConnectMode = "manual" | "api" | "simulation";

type AccountStatus = { id: string; credential: string; connectedAt: string | null };

export type ConnectStatus = {
  mode: ConnectMode;
  accounts: AccountStatus[];
};

function readStatus(data: unknown, workspaceId: string): ConnectStatus | null {
  if (!isRecord(data) || data.workspace_id !== workspaceId || !Array.isArray(data.accounts)) {
    return null;
  }
  const api = data.api_publishing_enabled;
  const dryRun = data.dry_run_mode;
  const mode = api === false ? "manual" :
    api === true && typeof dryRun === "boolean" ? dryRun ? "simulation" : "api" : null;
  if (!mode) return null;

  const accounts: AccountStatus[] = [];
  const seen = new Set<string>();
  for (const row of data.accounts) {
    if (!isRecord(row) || typeof row.id !== "string" || !row.id || seen.has(row.id) ||
        typeof row.credential_status !== "string") return null;
    seen.add(row.id);
    accounts.push({
      id: row.id,
      credential: row.credential_status,
      connectedAt: typeof row.credential_connected_at === "string" &&
        Number.isFinite(Date.parse(row.credential_connected_at)) ? row.credential_connected_at : null,
    });
  }
  return { mode, accounts };
}

export const CONNECT_MODE_COPY: Record<ConnectMode, string> = {
  manual: "Direct publishing is off for new approvals. If a Story needs your decision and you choose to post it, you post it yourself in Instagram.",
  api: "Under current settings, rules can approve and publish eligible new Stories without another tap.",
  simulation: "New API approvals simulate publishing. Rules can approve a Story for simulation.",
};

/** Account evidence can confirm a change in Connections, but cannot attribute it to this attempt. */
export function hasConnectionChange(before: ConnectStatus, after: ConnectStatus, accountId: string | null) {
  return after.accounts.some((row) => {
    if (row.credential !== "active" || (accountId !== null && row.id !== accountId)) return false;
    const prior = before.accounts.find(({ id }) => id === row.id);
    return prior?.credential !== "active" ||
      (row.connectedAt !== null && prior.connectedAt !== row.connectedAt);
  });
}

type Refusal = { kind: "refused"; error: string; status: number };
type ChoiceRefresh = { kind: "ask"; preview: ConnectPreview; current: ConnectStatus | null; notice: string | null };
export type ConnectStep = { kind: "redirect"; url: string } | ChoiceRefresh | Refusal |
  { kind: "refresh_failed"; refusal: Refusal };
export type ConnectRead = ChoiceRefresh | Refusal;

/** Reads history and scoped Settings facts. An unavailable history feature is still a preview. */
export async function beginConnect({ workspaceId, accountId }: ConnectTarget): Promise<ConnectRead> {
  const query = new URLSearchParams({ status: "1" });
  if (accountId !== null) query.set("account_id", accountId);
  const result = await callBff(`/api/workspaces/${workspaceId}/accounts/connect-preview?${query}`, { cache: "no-store" });
  if (!result.ok) return { kind: "refused", error: result.error, status: result.status };
  const preview = parseConnectPreview(result.data);
  if (!preview || result.data.account_id !== accountId ||
      (accountId === null ? preview.entry !== "add" : preview.entry === "add")) {
    return { kind: "refused", error: UNREADABLE_PREVIEW, status: result.status };
  }
  const current = readStatus(result.data.connection_status, workspaceId);
  return {
    kind: "ask",
    preview,
    current: accountId === null || current?.accounts.some(({ id }) => id === accountId) ? current : null,
    notice: null,
  };
}

async function start(
  { workspaceId, accountId }: ConnectTarget,
  body: Record<string, unknown>,
): Promise<{ kind: "redirect"; url: string } | Refusal> {
  const result =
    accountId === null
      ? await requestWorkspaceConnect(workspaceId, body)
      : await requestDestinationConnect(workspaceId, accountId, body);
  return result.ok
    ? { kind: "redirect", url: result.authorizationUrl }
    : { kind: "refused", error: result.error, status: result.status };
}

/** Send the existing grant body. A conflict can only return a fresh question. */
export async function confirmConnect(
  target: ConnectTarget,
  preview: ConnectPreview,
  useHistory: boolean,
): Promise<ConnectStep> {
  const step = await start(target, startBody(preview, useHistory));
  if (step.kind !== "refused" || step.error !== "mix_conflict") return step;
  const fresh = await beginConnect(target);
  return fresh.kind === "ask" ? {
    ...fresh,
    notice: sourceRefusalCopy("mix_conflict", 409, { surface: "connect" }),
  } : { kind: "refresh_failed", refusal: fresh };
}

/**
 * The sentence for a refused connect. The past-posts reasons say themselves
 * (`source-refusals.ts`); everything else is the connect leg's own copy.
 */
export function connectRefusalCopy(error: string, status: number): string {
  if (error === UNREADABLE_PREVIEW) {
    return "We couldn’t read your connection choices. Retry to see them before continuing to Instagram.";
  }
  if (Object.hasOwn(SOURCE_REFUSAL_COPY, error)) {
    return sourceRefusalCopy(error, status, { surface: "connect" });
  }
  return destinationConnectRefusalCopy(error);
}

// ── Words ──────────────────────────────────────────────────────────────────

export const HISTORY_INDEXING_COPY =
  "When on, we store feed details, including available like and comment counts. We may check captions for credits. We wait until a post is picked or previewed to download media.";
export const ADD_EXISTING_COPY =
  "A new account uses this choice. An existing account keeps its source settings.";
export const PUBLISHING_ONLY_COPY =
  "For a new account, past posts stay Off. You can turn them on later in Posting mix.";
export const RECONNECT_KEEPS_COPY = "Reconnect keeps this setting.";
export const RESET_TO_EQUAL_COPY =
  "Turning past posts on resets every share to equal, custom percentages included:";

/** How one row of the reset preview is named: its handle or folder, and what it is. */
export function resetRowName(row: ResetRow, preview: ConnectPreview): string {
  if (row.sourceId === null) {
    const handle = bareHandle(row.name) ?? preview.handle;
    return handle ? `@${handle}'s past posts (new)` : "This account's past posts (new)";
  }
  if (row.provider === "instagram_past_posts") {
    const handle = bareHandle(row.name);
    return handle ? `@${handle}'s past posts` : "Past posts";
  }
  const name = row.name ?? "Unnamed folder";
  return row.provider === "gdrive" ? `${name} · Google Drive` : name;
}

/** A share that is zero, written any way the API might write it. */
export function isZeroShare(share: string): boolean {
  return /^0+(\.0+)?$/.test(share);
}

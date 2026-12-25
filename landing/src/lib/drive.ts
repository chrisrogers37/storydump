import { callBff, postJson } from "./bff";
import { notAuthenticatedCopy, unreachableCopy } from "./refusal-copy";
import { isHttpsUrlOnHost } from "./redirect-guard";
import { requestGrant } from "./start-grant";
import type { GrantResult } from "./start-grant";
import { MODE_COPY, enabledSharesLine, parseSourceMix, versionFields } from "./source-mix";
import type { SourceMix } from "./source-mix";
import { formatScheduleTime, scheduleInstant } from "./zoned-dates";
import type { BadgeTone } from "@/components/dashboard/tone";

/**
 * Google Drive, browser side — the WORKSPACE's grant and the folders picked
 * under it.
 *
 * Connect once, then pick folders from a browser of that Drive. The grant
 * is one per workspace; the same Google account connected from another
 * workspace is a second grant held there, and the same folder may be picked
 * in more than one workspace. Separate from `command-client.ts` on purpose:
 * an OAuth leg is a browser redirect the command port cannot express, and
 * a folder is a resource, so both are REST at the proxy.
 */

/** The one host the browser may be sent to by this flow. */
const AUTHORIZATION_HOST = "accounts.google.com";

/**
 * HTTPS, and Google's account host exactly. The value comes from the API,
 * which builds it from a fixed constant, so this can only pass; it
 * exists because the response is NAVIGATED TO, and a guard on a redirect
 * target is worth having before it is needed rather than after.
 */
export function isGoogleAuthorizationUrl(value: string): boolean {
  return isHttpsUrlOnHost(value, AUTHORIZATION_HOST);
}

export type DriveConnectResult = GrantResult;

/** Start (or restart) the WORKSPACE's Drive grant: the browser goes to Google. */
export function requestDriveConnect(
  workspaceId: string,
): Promise<DriveConnectResult> {
  return requestGrant(
    `/api/workspaces/${workspaceId}/drive/connect`,
    isGoogleAuthorizationUrl,
  );
}

export function driveConnectRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "http_403":
    case "insufficient_role":
      return "You need to be an admin of this workspace to connect Google Drive.";
    case "malformed_authorization_url":
      return "Storydump could not start the Google sign-in. Nothing changed — report this if it repeats.";
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not start the Google sign-in. Nothing changed — try again shortly.";
}

export type DriveBadge = {
  label: string;
  tone: BadgeTone;
};

/**
 * A `Record` keyed on the closed set rather than a `switch`, so a status
 * without a badge is a COMPILE error. The invariant, pinned by a test: only
 * `active` is ever green. `expired` and `revoked` share a tone because they
 * share a remedy, and keep distinct labels because they do not share a cause.
 */
const DRIVE_BADGE: Record<
  "none" | "active" | "expired" | "revoked",
  DriveBadge
> = {
  none: { label: "Not connected", tone: "attention" },
  active: { label: "Connected", tone: "active" },
  expired: { label: "Access expired — reconnect", tone: "attention" },
  revoked: { label: "Access revoked — reconnect", tone: "attention" },
};

export function driveStatusBadge(
  status: string | null | undefined,
): DriveBadge {
  return (
    DRIVE_BADGE[status as keyof typeof DRIVE_BADGE] ?? {
      label: "Connection status unknown",
      tone: "inert",
    }
  );
}

/** The vocabulary `ck_sources_state` admits. */
export type SourceState = "active" | "paused" | "error";

/**
 * A folder's operating state in words — the Drive card's badge and the
 * overview's condition line read the same label for the same row. `error` is
 * what a failed sync leaves (the folder stops until a reconnect or a re-pick
 * re-arms it); `paused` is a removal or a disconnect, a decision rather than a
 * fault. A `Record` over the closed set, so a state without a label is a
 * compile error; a value outside it prints itself rather than a guess.
 */
const SOURCE_STATE_LABEL: Record<SourceState, string> = {
  active: "Active",
  paused: "Paused",
  error: "Stopped syncing",
};

export function sourceStateLabel(state: string | null | undefined): string {
  return SOURCE_STATE_LABEL[state as SourceState] ?? (state || "Unknown state");
}

/** What the Drive card says in the place of a folder's last sync. */
export const NOT_SYNCED_COPY = "No sync has completed yet";

/** Why a folder may not be all there, beside its stored states. */
const FOLDER_COPY: Record<string, string> = {
  not_synced: NOT_SYNCED_COPY,
  partial: "The last sync skipped part of this folder",
};

/** Why a folder may not be all there, in one sentence: `state` is a stored one or one of those above. */
export function folderLine(name: string, state: string): string {
  return `${name}: ${FOLDER_COPY[state] ?? sourceStateLabel(state)}.`;
}

/**
 * The non-removed Drive folders, in their order, shared by the Drive and
 * Approvals cards. Disconnect pauses folders but keeps their positions and
 * synced media, so they remain listed until explicitly removed.
 */
export function listedDriveSources<T extends { provider: string; removed?: boolean }>(
  sources: T[],
): T[] {
  return sources.filter((s) => s.provider === "gdrive" && !s.removed);
}

/** What a folder is called on screen: the name the picker gave it, if any. */
export function sourceFolderName(source: { folder_name: string | null }): string {
  return source.folder_name ?? "Drive folder";
}

export type DriveConnectControl = {
  label: string;
  kind: "connect" | "reconnect";
};

/** Connect before a grant, Reconnect after a dead one, nothing for a live one. */
export function driveConnectControl(
  status: string | null | undefined,
): DriveConnectControl | null {
  switch (status) {
    case "none":
      return { label: "Connect Google Drive", kind: "connect" };
    case "expired":
    case "revoked":
      return { label: "Reconnect Google Drive", kind: "reconnect" };
    case "active":
      // Offered while live too: Google can revoke a grant on its side without
      // the projection knowing until the next call, and Disconnect → Connect
      // is a worse road back.
      return { label: "Reconnect Google Drive", kind: "reconnect" };
  }
  return { label: "Connect Google Drive", kind: "connect" };
}

/**
 * What a person should know BEFORE the browser leaves for Google.
 *
 * The Drive scope is not verified, so Google may put its own "hasn't
 * verified this app" page in front of the consent screen (the page is
 * Google's, worded and shown at its discretion, so the copy says "if"), and
 * the way on is Advanced, then the link that page labels "Go to storydump
 * (unsafe)": the consent screen's app name. The page is Google's, so nothing
 * on it says this is expected; said here, it is a step rather than an alarm.
 *
 * Shown wherever the card's main action leads to Google's consent: before the
 * first grant, and for an expired or revoked one, which must reconnect to sync
 * again. Not for a live grant: its Reconnect is an optional repair, the person
 * has been through Google's page once already, and a permanent sentence on
 * every connected workspace would cost more than it saves. "Read-only" is the
 * scope's own meaning: `drive.readonly`
 * (`src/services/target/google_drive_oauth.py`).
 */
export function driveConnectWarning(
  status: string | null | undefined,
): string | null {
  if (status === "active") return null;
  return "If Google says it hasn't verified this app, choose Advanced, then \"Go to storydump (unsafe)\". Storydump asks for read-only access to your Drive.";
}

/** The picker's second root — the folders shared TO the connected account. */
export const SHARED_ROOT = "shared-with-me";

export type DriveFolder = { id: string; name: string };

export type FoldersResult =
  | { ok: true; parent: string; folders: DriveFolder[]; truncated: boolean }
  | { ok: false; error: string; status: number };

/** The folders under `parent` (the Drive root when null), through the grant. */
export async function fetchDriveFolders(
  workspaceId: string,
  parent: string | null,
): Promise<FoldersResult> {
  const query = parent ? `?parent=${encodeURIComponent(parent)}` : "";
  const result = await callBff(
    `/api/workspaces/${workspaceId}/drive/folders${query}`,
  );
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  const page = parseDriveFolderPage(result.data, parent);
  return page ? { ok: true, ...page } : { ok: false, error: "malformed_response", status: result.status };
}

/** A complete listing from the requested root. Reject malformed rows instead
 * of making them look like an empty folder. Used at both web boundaries. */
export function parseDriveFolderPage(data: unknown, parent: string | null) {
  if (!data || typeof data !== "object") return null;
  const { parent: listedParent, folders: rows, truncated } = data as Record<string, unknown>;
  const expected = parent ?? "root";
  if (listedParent !== expected || typeof truncated !== "boolean" || !Array.isArray(rows)) return null;

  const folders: DriveFolder[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    if (typeof row?.id !== "string" || !row.id.trim() || typeof row.name !== "string" || !row.name.trim() || seen.has(row.id)) return null;
    seen.add(row.id);
    folders.push({ id: row.id, name: row.name });
  }
  return { parent: expected, folders, truncated };
}

/**
 * Why the folder browser has nothing to show. The page may have loaded before
 * the access ended, by a disconnect here or at Google, and the code does not
 * say which, so the sentence does not either. For the codes about the access
 * and about Google's answer, a pick says the same sentence and adds that
 * nothing was added (`addFolderRefusalCopy`).
 */
export function driveFoldersRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "drive_not_connected":
      return "Google Drive is not connected to this workspace. Connect it first.";
    case "drive_reconnect_needed":
    case "drive_grant_refused":
      return "This workspace's Google Drive access no longer works. Reconnect Google Drive first.";
    case "drive_unavailable":
      // Google may have answered, with a limit or an error of its own.
      return "Google Drive is not available just now. Try again in a moment.";
    case "drive_refused":
      return "Google would not open that folder. It may be deleted, or no longer shared with the connected account. Choose another folder.";
    case "drive_not_yours":
      // The grant reads one person's whole Drive (`oauth_credentials.granted_by_user_id`): only they browse it.
      return "Only the person who connected Google Drive can browse it. Ask them to add the folder. Reconnecting Drive with your own account moves every connected folder onto your Drive, and folders you can't see there stop syncing.";
    case "invalid_parent":
      return "That folder could not be opened.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "http_403":
      return "You need to be an admin of this workspace to browse its Drive.";
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not list your Drive folders. Try again shortly.";
}

export type AddFolderResult =
  | { ok: true; sourceId: string; created: boolean; mix?: SourceMix }
  | { ok: false; error: string; status: number };

/**
 * Pick a folder under the grant. REST rather than a command; no
 * submission id — the route is idempotent on the folder, so a repeat returns
 * the SAME source, revived if it had been removed, and `created` says which.
 *
 * *mixRevision* is the revision of the workspace's posting mix as the page read
 * it, or null while the workspace is on protocol 1. A converted workspace's mix
 * moves with its sources, so the pick carries the protocol and that revision
 * (`versionFields`) and the API applies the change: a folder picked is on, and
 * that resets every share to equal. It answers the whole new mix, handed back
 * as `mix` for the page to say. On protocol 1 the body is the folder alone.
 */
export async function addDriveFolder(
  workspaceId: string,
  folder: DriveFolder,
  mixRevision: number | null = null,
): Promise<AddFolderResult> {
  const result = await callBff(
    `/api/workspaces/${workspaceId}/sources`,
    postJson({
      folder_ref: folder.id,
      folder_name: folder.name,
      ...versionFields(mixRevision),
    }),
  );
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  if (typeof result.data.sourceId !== "string" || !result.data.sourceId.trim() || typeof result.data.created !== "boolean") {
    return { ok: false, error: "malformed_response", status: result.status };
  }
  const mix = mixRevision === null ? null : parseSourceMix(result.data.mix);
  return {
    ok: true,
    sourceId: result.data.sourceId,
    created: result.data.created,
    ...(mix ? { mix } : {}),
  };
}

/** The Drive folder ids that are CONNECTED here — sources not removed — for the picker to grey out. */
export function connectedFolderRefs(
  sources: { folder_ref: string | null; removed?: boolean; state?: string }[],
): Set<string> {
  return new Set(
    sources
      .filter(
        (s) =>
          s.folder_ref &&
          (s.removed === undefined ? s.state !== "paused" : !s.removed),
      )
      .map((s) => s.folder_ref as string),
  );
}

export function addFolderRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "drive_not_connected":
    case "drive_reconnect_needed":
    case "drive_grant_refused":
    case "drive_unavailable":
    case "drive_refused":
      return `${driveFoldersRefusalCopy(reason)} Nothing was added.`;
    case "sources_changed":
      return "The connected folders changed while checking this one. Try again. Nothing was added.";
    // The posting mix of a converted workspace (protocol 2) moves with its
    // sources: a pick is made against the revision the page read. Neither
    // sentence says "the current mix is shown", which the mix card's own would:
    // the mix is on General, and this dialog shows the folders.
    case "mix_conflict":
      return "The posting mix changed while you were picking this folder, so nothing was added. The page is reloading the current mix; pick the folder again to add it.";
    case "mix_protocol_required":
      return "This page is older than the workspace's posting mix, so nothing was added. Reload the page, then pick the folder again.";
    case "drive_not_yours":
      return driveFoldersRefusalCopy(reason);
    case "source_nested":
      return "That folder is inside, or contains, a folder that is already connected — everything inside a connected folder already syncs. Connect folders that don't contain each other. Nothing was added.";
    case "invalid_args":
    case "folder_required":
      return "That does not look like a Drive folder. Nothing was added.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing was added.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing was added");
  }
  return "Could not add that folder. Nothing was added — try again shortly.";
}

export type RemoveFolderResult =
  | { ok: true; mix?: SourceMix }
  | { ok: false; error: string; status: number };

/**
 * Remove a folder from the sync — a pause on the API side, never a delete.
 *
 * *mixRevision* is as for `addDriveFolder`: null on protocol 1, whose removal
 * is a bare DELETE; otherwise a DELETE that carries the
 * protocol and the revision, answered with the whole new mix.
 */
export async function removeDriveFolder(
  workspaceId: string,
  sourceId: string,
  mixRevision: number | null = null,
): Promise<RemoveFolderResult> {
  const result = await callBff(
    `/api/workspaces/${workspaceId}/sources/${sourceId}`,
    mixRevision === null
      ? { method: "DELETE" }
      : postJson(versionFields(mixRevision), "DELETE"),
  );
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  if (result.data.sourceId !== sourceId || result.data.state !== "paused") {
    return { ok: false, error: "malformed_response", status: result.status };
  }
  const mix = mixRevision === null ? null : parseSourceMix(result.data.mix);
  return mix ? { ok: true, mix } : { ok: true };
}

export function removeFolderRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "not found":
    case "http_404":
      return "That folder is no longer here. Reload the page.";
    case "mix_conflict":
      return "The posting mix changed before this folder was removed, so nothing was removed. The page is reloading the current mix; remove the folder again to continue.";
    case "mix_protocol_required":
      return "This page is older than the workspace's posting mix, so nothing was removed. Reload the page, then remove the folder again.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not remove that folder. Nothing changed — try again shortly.";
}

// ── What a source write does to the posting mix, said before and after ─────

/**
 * Said in the picker before a folder is picked, where the workspace's mix is
 * converted. A folder picked is on, and changing which sources are on resets
 * every share to equal; the API applies that, this only says it.
 */
export const ADD_FOLDER_RESET_COPY =
  "Adding a folder turns it on, which resets every share to equal, custom percentages included.";

/** The picker's sentence, or null on protocol 1, whose folders carry no shares of their own. */
export function addFolderResetNote(mix: SourceMix | null): string | null {
  return mix ? ADD_FOLDER_RESET_COPY : null;
}

/**
 * What taking a folder out of a converted workspace does to the shares, said
 * before it is done. A folder that is on holds a share, and removing it resets
 * every share to equal. One that is Off holds none, and the API changes no
 * share, so there is nothing to confirm. Null where there is nothing to say:
 * protocol 1 (no mix to reset) and an Off folder. A folder the mix does not
 * list is asked about, as one that is on is.
 */
export function removeFolderWarning(
  mix: SourceMix | null,
  sourceId: string,
  name: string,
): string | null {
  if (!mix) return null;
  const row = mix.rows.find((r) => r.sourceId === sourceId);
  if (row && !row.enabled) return null;
  return `Removing "${name}" resets every share to equal, custom percentages included.`;
}

/**
 * The Posting mix as the API answered it after a source write: its mode and
 * the shares of the sources that are on, exactly as sent. Never worked out
 * here, so it says what was applied whether or not the write reset anything.
 */
export function mixAfterWrite(mix: SourceMix | undefined): string | null {
  if (!mix) return null;
  return `Posting mix: ${MODE_COPY[mix.mode].label} — ${enabledSharesLine(mix) ?? "every source is Off"}.`;
}

/** The notice for a folder picked. `created` says whether it is new or was already a source here. */
export function addedFolderNotice(name: string, created: boolean, mix?: SourceMix): string {
  const said = created
    ? `"${name}" added. Its first sync starts shortly.`
    : `"${name}" was already a source here — it is syncing again.`;
  const after = mixAfterWrite(mix);
  return after ? `${said} ${after}` : said;
}

/** The notice for a folder removed. */
export function removedFolderNotice(mix?: SourceMix): string {
  const said =
    "Folder removed from syncing. What was already synced stays; pick it again to resume.";
  const after = mixAfterWrite(mix);
  return after ? `${said} ${after}` : said;
}

/** What a source write came to, for the surface that asked for it. */
export type FolderWriteOutcome =
  | { kind: "done"; message: string }
  /**
   * Refused. The surface stays as it is (a picked folder stays picked), says
   * why, and reads the mix again where `reload` is true: the refusal means the
   * page's view of it is out of date.
   */
  | { kind: "stay"; error: string; reload: boolean };

/** The refusals that mean the page's copy of the posting mix is out of date. */
const MIX_OUT_OF_DATE: readonly string[] = ["mix_conflict", "mix_protocol_required"];

export function folderPickOutcome(result: AddFolderResult, folder: DriveFolder): FolderWriteOutcome {
  if (!result.ok) {
    return {
      kind: "stay",
      error: addFolderRefusalCopy(result.error),
      reload: MIX_OUT_OF_DATE.includes(result.error),
    };
  }
  return { kind: "done", message: addedFolderNotice(folder.name, result.created, result.mix) };
}

export function folderRemoveOutcome(result: RemoveFolderResult): FolderWriteOutcome {
  if (!result.ok) {
    return {
      kind: "stay",
      error: removeFolderRefusalCopy(result.error),
      reload: MIX_OUT_OF_DATE.includes(result.error),
    };
  }
  return { kind: "done", message: removedFolderNotice(result.mix) };
}

/**
 * When a folder last synced, as the Drive card writes it, or null for never. It is
 * on the workspace's clock, never the machine's: the server draws the card first,
 * and the browser has to write the same words.
 */
export function driveMoment(value: string | null | undefined, tz: string): string | null {
  const at = scheduleInstant(value);
  return at && formatScheduleTime(at, tz, { month: "short", day: "numeric", year: "numeric" });
}

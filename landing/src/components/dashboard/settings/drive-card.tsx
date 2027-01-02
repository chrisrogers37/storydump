"use client";

import { SourceCode } from "./source-code";
import { HardDrive } from "lucide-react";

import { useContext, useEffect, useId, useLayoutEffect, useRef, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PortalScope } from "@/components/ui/portal-scope";
import { TONE_CLASS } from "@/components/dashboard/tone";
import type { DriveStatus, SourceRow } from "@/lib/dashboard-payloads";
import {
  NOT_SYNCED_COPY,
  connectedFolderRefs,
  driveConnectControl,
  driveConnectRefusalCopy,
  driveConnectWarning,
  driveMoment,
  driveStatusBadge,
  mixAfterWrite,
  removeFolderRefusalCopy,
  listedDriveSources,
  removeDriveFolder,
  removeFolderWarning,
  requestDriveConnect,
  sourceFolderName,
  sourceStateLabel,
} from "@/lib/drive";
import { onReturnAfterHandoff } from "@/lib/handoff-return";
import { PROVIDER_SETTINGS } from "@/lib/provider-settings";
import { selectionIsCurrent } from "@/lib/workspace-selection";
import type { SourceMix } from "@/lib/source-mix";
import { settingsRefusalCopy, submitCommand } from "@/lib/command-client";
import { DriveFolderPickerDialog } from "./drive-folder-picker";
import { SettingWriteStatus, useSettingsWrite } from "./editor-read-state";

/**
 * ── Google Drive is connected ONCE, per workspace ──────────────────────────
 *
 * #1165: one Google grant per workspace, every folder under
 * it. The card shows the grant (from `GET /workspaces/{ws}/drive`, the
 * `drive` prop) and the folders picked under it (the `gdrive` sources); "Add
 * folder" opens a browser of the connected Drive, read through the grant, and
 * a pick creates the source armed for its first sync. Removing a folder pauses
 * it (nothing is deleted); disconnecting Drive revokes the one grant and
 * pauses every folder.
 */
export function DriveCard({
  sources,
  tz,
  drive,
  mix,
  mixEstablished,
  isAdmin,
  canSync,
  workspaceId,
  onError,
  onNotice,
}: {
  /** The workspace's sources, unflattened — this card renders them per row. */
  sources: SourceRow[];
  /** The workspace's clock, on which the card writes when a folder last synced. */
  tz: string;
  /** The workspace's Google Drive grant; null = could not be loaded. */
  drive: DriveStatus | null;
  /**
   * The workspace's posting mix as the page read it, when it is converted
   * (protocol 2); null on protocol 1. A converted workspace's mix moves with
   * its sources: picking or removing a folder is made against its revision and
   * resets the shares (`lib/drive.ts`).
   */
  mix: SourceMix | null;
  mixEstablished: boolean;
  isAdmin: boolean;
  canSync: boolean;
  workspaceId: string;
  /** The tab owns the banner both cards speak through. */
  onError: (message: string | null) => void;
  onNotice: (message: string | null) => void;
}) {
  const router = useRouter();
  const [syncingId, setSyncingId] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [checkingReturn, checkReturn] = useTransition();
  const pendingGrant = useRef(false);
  const portal = useContext(PortalScope);
  const scopeHeld = portal?.held ?? false;
  const view = useRef<symbol | null>(null);
  useLayoutEffect(() => {
    view.current = scopeHeld ? null : Symbol();
    return () => { view.current = null; };
  }, [scopeHeld, workspaceId]);

  const stopListening = useRef<(() => void) | null>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      stopListening.current?.();
    };
  }, []);
  const grantBusy = connecting || checkingReturn;
  // The folder whose removal is waiting on a confirmation: only where removing
  // it resets the shares (`removeFolderWarning`).
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const hintId = useId();
  const confirmId = useId();

  // Only removal takes a folder off the list. A disconnect pauses it while
  // keeping its synced media and approval position.
  const driveSources = listedDriveSources(sources);
  const grant = driveStatusBadge(drive?.status);
  const connectControl = isAdmin && drive ? driveConnectControl(drive.status) : null;
  const connectWarning = connectControl ? driveConnectWarning(drive?.status) : null;
  const driveActive = drive?.status === "active";

  /** Folders that are sources here already: the picker greys them. */
  const connectedRefs = connectedFolderRefs(driveSources);
  const grantWrite = useSettingsWrite("drive-grant", drive?.status);
  const folderWrite = useSettingsWrite("drive-folders",
    canSync && mixEstablished ? [...connectedRefs].sort().join(",") : undefined,
  );
  const canChangeFolders = isAdmin && mixEstablished && !folderWrite.blocked && !grantWrite.blocked && !grantBusy;

  /** What removing this folder does to the shares, said first; null where it changes none. */
  const removalWarning = (source: SourceRow) =>
    removeFolderWarning(mix, source.id, sourceFolderName(source));
  /** What the card says of a folder's last sync. */
  const syncedLine = (source: SourceRow) => {
    const synced = driveMoment(source.last_sync_success_at, tz);
    return synced ? `Last synced ${synced}` : NOT_SYNCED_COPY;
  };
  /** Whether its removal is waiting on a Confirm. */
  const isConfirming = (source: SourceRow) =>
    confirmingId === source.id && removalWarning(source) !== null;

  function recheckDrive() {
    if (!mounted.current) return;
    pendingGrant.current = false;
    setConnecting(false);
    if (selectionIsCurrent(workspaceId)) checkReturn(() => router.refresh());
  }

  /** Preserve the normal same-tab provider handoff, and read saved status once on return. */
  async function connectDrive() {
    const startedIn = view.current;
    if (!startedIn || !connectControl || grantBusy || pendingGrant.current || grantWrite.blocked || !selectionIsCurrent(workspaceId)) return;
    onError(null);
    onNotice(null);
    pendingGrant.current = true;
    setConnecting(true);
    const result = await requestDriveConnect(workspaceId);
    if (startedIn !== view.current || !selectionIsCurrent(workspaceId)) {
      recheckDrive();
      return;
    }
    if (!result.ok) {
      pendingGrant.current = false;
      setConnecting(false);
      onError(driveConnectRefusalCopy(result.error));
      return;
    }
    stopListening.current?.();
    stopListening.current = onReturnAfterHandoff(recheckDrive);
    try {
      window.location.assign(result.authorizationUrl);
    } catch {
      stopListening.current();
      recheckDrive();
    }
  }

  /**
   * Remove a folder from syncing — a pause on the API side, never a delete.
   * On a converted workspace it is made against the mix's revision, and a
   * refusal that says the page's mix is out of date reads it again.
   */
  async function removeFolder(sourceId: string) {
    const source = driveSources.find((row) => row.id === sourceId);
    if (!canChangeFolders || !source || !source.folder_ref) return;
    onError(null);
    onNotice(null);
    setConfirmingId(null);
    const expected = [...connectedRefs].filter((ref) => ref !== source.folder_ref).sort().join(",");
    const result = await folderWrite.submit(expected, async () => {
      const response = await removeDriveFolder(workspaceId, sourceId, mix?.revision ?? null);
      return response.ok ? { ok: true, data: { outcome: "executed" } } : response;
    });
    if (result && !result.ok) {
      onError(removeFolderRefusalCopy(result.error));
      if (result.error === "mix_conflict" || result.error === "mix_protocol_required") router.refresh();
    }
  }

  /**
   * Remove is one press unless it resets the shares: a folder that is on in a
   * converted workspace holds one, so removing it says so first and waits for
   * a Confirm (`removeFolderWarning`).
   */
  function askRemove(source: SourceRow) {
    if (!canChangeFolders || !source.folder_ref) return;
    if (removalWarning(source) === null) {
      void removeFolder(source.id);
      return;
    }
    onError(null);
    onNotice(null);
    setConfirmingId(source.id);
  }

  /** Disconnect this workspace's Drive grant and pause its folders. */
  async function disconnectDrive() {
    if (!isAdmin || !drive || drive.status === "none" || grantWrite.blocked || grantBusy) return;
    onError(null);
    onNotice(null);
    const refusal = await grantWrite.submit("revoked", () => submitCommand(workspaceId, "disconnect_account", {}));
    if (refusal && !refusal.ok) onError(settingsRefusalCopy(refusal.error, refusal.status));
  }

  /**
   * Sync ONE source, now.
   *
   * This is the `sync_now` command. It is
   * per-SOURCE — the executor reads `source_id` and refuses without it — so
   * the button carries its row's id, the same shape as Connect.
   *
   * The port has two positive acknowledgments:
   * `enqueued` with a job id, or `executed` carrying `sync: "already_pending"`
   * when one is already queued for that source (`unless_pending`). Both are
   * 2xx. Reporting the second as a fresh sync would tell someone their click
   * did something it did not, so the two are said differently.
   */
  async function syncSource(sourceId: string) {
    if (!canSync || !driveActive || grantWrite.blocked || grantBusy || syncingId !== null ||
        !driveSources.some((source) => source.id === sourceId)) return;
    onError(null);
    onNotice(null);
    setSyncingId(sourceId);
    const result = await submitCommand(workspaceId, "sync_now", {
      source_id: sourceId,
    });
    setSyncingId(null);

    if (!result.ok) {
      onError(settingsRefusalCopy(result.error, result.status));
      return;
    }
    const { source_id: acknowledgedSource, outcome, job, job_id: jobId, sync } = result.data;
    if (acknowledgedSource === sourceId && outcome === "enqueued" &&
        job === "sync_media_source" && typeof jobId === "string" && jobId.trim() && sync === undefined) {
      onNotice("Sync queued for that folder.");
    } else if (acknowledgedSource === sourceId && outcome === "executed" && sync === "already_pending") {
      onNotice("A sync is already queued for that folder.");
    } else {
      onError("We couldn’t confirm whether a sync was queued. Check the folder before trying again.");
    }
    router.refresh();
  }

  return (
    <Card>
      <CardHeader>
        <h2 id={PROVIDER_SETTINGS.drive.id} tabIndex={-1} className="page-title flex scroll-mt-6 items-center gap-2 text-lg leading-tight sm:text-xl">
          <HardDrive aria-hidden className="size-5 text-tap-ink" />Google Drive
        </h2>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          {drive === null ? (
            <p className="text-sm text-muted-foreground">
              The Google Drive connection could not be loaded just now. Reload to
              try again.
            </p>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                {/* GREEN BELONGS TO THE GRANT ALONE: `driveStatusBadge` is
                    pinned so only `active` ever carries this tone. The map is
                    `components/dashboard/tone.ts`. */}
                <Badge variant="secondary" className={TONE_CLASS[grant.tone]}>
                  {grant.label}
                </Badge>
                <p className="text-sm text-muted-foreground">
                  {driveActive
                    ? "Connected. The folders below sync from this Google account."
                    : drive.status === "none"
                      ? "You can skip Drive if you use eligible Instagram past posts. If past posts are off or unavailable, scheduled Stories need an enabled Drive folder with eligible media."
                      : isAdmin
                        ? "Google no longer accepts this workspace's access. Reconnect to resume syncing."
                        : "Google no longer accepts this workspace's access. An owner or admin can reconnect Drive to resume syncing."}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {connectControl && (
                  <Button
                    size="sm"
                    variant={driveActive ? "outline" : "default"}
                    data-mix-leave
                    onClick={connectDrive}
                    disabled={grantBusy || grantWrite.blocked}
                    aria-describedby={connectWarning ? hintId : undefined}
                  >
                    {checkingReturn ? "Checking Google Drive…" : connecting ? "Opening Google..." : connectControl.label}
                  </Button>
                )}
                {isAdmin && drive.status !== "none" && (
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={disconnectDrive}
                    disabled={grantWrite.blocked || grantBusy}
                  >
                    {grantWrite.sending ? "Disconnecting..." : "Disconnect"}
                  </Button>
                )}
              </div>
            </div>
          )}
          {connectWarning && (
            <p id={hintId} className="text-xs text-muted-foreground">
              {connectWarning}
            </p>
          )}
        </div>

        <SettingWriteStatus write={grantWrite} />

        <div className="space-y-2 border-t pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm font-medium">Folders</p>
            <DriveFolderPickerDialog
              workspaceId={workspaceId}
              connectedRefs={connectedRefs}
              disabled={!driveActive || !canChangeFolders}
              write={folderWrite}
              mix={mix}
              onOpen={() => {
                onError(null);
                onNotice(null);
              }}
              onStale={() => router.refresh()}
            />
          </div>
          <SettingWriteStatus write={folderWrite} />
          {folderWrite.confirmed && mix && <p className="text-sm text-muted-foreground">{mixAfterWrite(mix)}</p>}
          {!mixEstablished && isAdmin && (
            <p className="text-sm text-muted-foreground">Check the posting mix before adding or removing folders.</p>
          )}
          {driveSources.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {driveActive && "No folder is picked yet."}
              {driveActive && canChangeFolders && " Add one to start syncing."}
              {driveActive && !isAdmin && " An owner or admin can add a folder."}
              {drive?.status === "none" && (isAdmin
                ? "To use Drive, select Connect Google Drive, then choose Add folder."
                : "An owner or admin can connect Drive and add a folder.")}
              {!driveActive && drive?.status !== "none" &&
                "No connected folders were found. Check the Drive connection status above."}
            </p>
          ) : (
            <ul className="divide-y">
              {driveSources.map((source) => (
                <li
                  key={source.id}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <p className="font-medium">
                        {sourceFolderName(source)}
                      </p>
                      {/* The source's own operating state, coloured only
                          when it is a problem: healthy is unremarkable. */}
                      {source.state !== "active" && (
                        <Badge
                          variant="secondary"
                          className="bg-amber-100 text-amber-900"
                        >
                          {sourceStateLabel(source.state)}
                        </Badge>
                      )}
                    </div>
                    <p className="text-sm text-muted-foreground">
                      {syncedLine(source)}<SourceCode id={source.id} />
                      {source.folder_name === null && source.folder_ref
                        ? ` · folder ${source.folder_ref}`
                        : ""}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => syncSource(source.id)}
                      disabled={!canSync || syncingId !== null || !driveActive || grantWrite.blocked || grantBusy}
                    >
                      {syncingId === source.id ? "Syncing..." : "Sync Now"}
                    </Button>
                    {isAdmin && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => askRemove(source)}
                        disabled={!canChangeFolders || !source.folder_ref || isConfirming(source)}
                      >
                        {folderWrite.sending ? "Changing folders..." : "Remove"}
                      </Button>
                    )}
                  </div>
                  {isAdmin && mixEstablished && (canChangeFolders || portal?.rechecking) && isConfirming(source) && (
                    <div
                      role="group"
                      aria-labelledby={`${confirmId}-${source.id}`}
                      className="basis-full space-y-2 rounded-md border p-3"
                    >
                      <p id={`${confirmId}-${source.id}`} className="break-words text-sm">
                        {removalWarning(source)}
                      </p>
                      <div className="flex flex-wrap gap-2">
                        <Button
                          size="sm"
                          onClick={() => removeFolder(source.id)}
                          disabled={!canChangeFolders}
                        >
                          Confirm remove
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setConfirmingId(null)}
                          disabled={!canChangeFolders}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="text-xs text-muted-foreground">
            Removing a folder stops syncing it and takes its media out of the
            library; its posting history stays, and the media comes back if you
            connect the folder again — or if another connected folder holds the
            same files. Disconnecting Google Drive pauses every folder and stops
            access in this workspace. Nothing new is planned from them until you
            connect it again. Removing Storydump in your Google Account
            permissions can also disconnect other workspaces using that account.
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

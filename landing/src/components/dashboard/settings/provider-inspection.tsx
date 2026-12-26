import { ScrollToHash } from "@/components/dashboard/scroll-to-hash";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";
import { connectionOutcomeCopy, isSuperseded, type ConnectionResult } from "@/lib/connection-result";
import { SETTINGS_TABS } from "@/lib/dashboard-links";
import { PROVIDER_SETTINGS } from "@/lib/provider-settings";
import type { DriveStatus } from "@/lib/dashboard-payloads";
import { connectControlFor, destinationName } from "@/lib/destination";
import { driveStatusBadge } from "@/lib/drive";
import type { Destination } from "@/lib/types";
import type { WorkspaceContext } from "@/lib/workspace-context";

type Inspection =
  | { provider: "instagram"; accounts: Destination[] | null; history?: ConnectionResult }
  /** `folders`: how many Drive folders the workspace has; null when that could not be read. */
  | { provider: "drive"; drive: DriveStatus | null; folders: number | null }
  | { provider: null };

/**
 * What the SAVED status confirms, and the one step that is left. Null where it
 * confirms no connection, or could not be read. The address says only which
 * provider was asked, never that it was connected.
 */
function confirmed(status: Inspection, isAdmin: boolean): { text: string; next?: string } | null {
  if (status.provider === "instagram") {
    // With one account that needs reconnecting, the list says which.
    return status.accounts?.length && status.accounts.every(({ credential_status }) => connectControlFor(credential_status) === null)
      ? { text: "Instagram is connected to this workspace." } : null;
  }
  if (status.provider !== "drive" || status.drive?.status !== "active") return null;
  const text = "Google Drive is connected to this workspace.";
  // Somebody who reconnects has folders already.
  if (status.folders !== 0) return { text };
  return isAdmin
    ? { text: `${text} Next, add the folder with your photos and videos.`, next: "Add a Drive folder" }
    : { text: `${text} An owner or admin can add a folder.` };
}

export function ProviderInspection({ workspaceId, status, fromReturn, isAdmin = false, several = false, resumeSettings }: {
  workspaceId: string;
  status: Inspection;
  fromReturn: boolean;
  isAdmin?: boolean;
  /** Whether this person has other workspaces: the one shown may not be the one the return is for. */
  several?: boolean;
  resumeSettings?: WorkspaceContext;
}) {
  const task = status.provider ? PROVIDER_SETTINGS[status.provider] : null;
  const heading = task?.heading ?? "Connection status";
  const id = task?.id ?? "connection-status";
  const connected = confirmed(status, isAdmin);
  const actions = resumeSettings ? [] : task ? [{ href: task.openHref, label: connected?.next ?? `Open ${SETTINGS_TABS[task.tab]}` }]
    : Object.values(PROVIDER_SETTINGS).map(({ inspectHref, heading }) => ({ href: inspectHref, label: heading }));
  const history = status.provider === "instagram" ? status.history : undefined;

  return (
    <section aria-labelledby={id} className="space-y-3 rounded-lg border bg-card p-5">
      <h1 id={id} tabIndex={-1} className="page-title scroll-mt-6">{heading}</h1>
      <ScrollToHash target={id} />
      <WorkspaceReadActions workspaceId={workspaceId} actions={actions} retry={!!task && !connected} resumeSettings={resumeSettings}>
        {connected
          ? <p role="status" className="text-sm font-medium">{connected.text}</p>
          : <p className="text-sm font-medium">Read-only connection status</p>}
        {history ? (
          <p role="status" className="text-sm">
            <span className="font-medium">Earlier result. </span>
            {connectionOutcomeCopy(history, false)}
            {isSuperseded(history) && " The posting mix has changed since this result."}
          </p>
        ) : fromReturn && !connected && (
          <p className="text-sm">The earlier connection result is unavailable. Check the saved status in this workspace.</p>
        )}
        {status.provider === "instagram" && (status.accounts === null ? (
          <p className="text-sm text-muted-foreground">Current Instagram status could not be confirmed.</p>
        ) : status.accounts.length === 0 ? (
          <p className="text-sm">No Instagram accounts are listed in this workspace.</p>
        ) : (
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {status.accounts.map((account) => {
              const action = connectControlFor(account.credential_status);
              return (
                <li key={account.id} className="wrap-anywhere">
                  {destinationName(account)} · {action === null ? "Saved connection is active"
                    : action.kind === "reconnect" ? "Current access needs reconnecting" : "No active access"}
                </li>
              );
            })}
          </ul>
        ))}
        {status.provider === "drive" && !connected && (
          <p className="text-sm">
            {status.drive ? `Current Google Drive status · ${driveStatusBadge(status.drive.status).label}`
              : "Current Google Drive status could not be confirmed."}
          </p>
        )}
        {resumeSettings && (
          <p className="text-sm text-muted-foreground">
            Continue to Settings to review any unsaved edits in this tab.
          </p>
        )}
        {fromReturn && !history && (!connected || several) && (
          <p className="text-sm text-muted-foreground">
            If you started in a different workspace, choose it before reopening the final Storydump Settings link.
          </p>
        )}
        {!history && (
          <a href="/workspaces" className="block w-fit text-sm underline underline-offset-2">Choose workspace</a>
        )}
      </WorkspaceReadActions>
    </section>
  );
}

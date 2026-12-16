import { callBff, postJson } from "./bff";
import { resolveWorkspaceContext, verifiedMemberships } from "./workspace-context";

export async function readWorkspaceSession(signal?: AbortSignal) {
  return callBff("/api/auth/session", { cache: "no-store", redirect: "error", signal: signal ?? AbortSignal.timeout(8000) });
}

/** Let the existing selection door check access. Verify the new preference
 * and membership on a separate read before leaving the chooser. */
export async function selectVerifiedWorkspace(
  workspaceId: string,
  userId: string,
  attempt?: { signal: AbortSignal; onSelected: () => void },
): Promise<boolean> {
  const before = await readWorkspaceSession();
  if (attempt?.signal.aborted || !before.ok || !before.data.user || typeof before.data.user !== "object") return false;
  const actor = before.data.user as Record<string, unknown>;
  if (actor.userId !== userId || !verifiedMemberships(actor.workspaces)?.some((row) => row.id === workspaceId)) {
    return false;
  }

  const timeout = AbortSignal.timeout(8000);
  const selected = await callBff(`/api/workspaces/${encodeURIComponent(workspaceId)}/select`, {
    ...postJson({}),
    signal: attempt ? AbortSignal.any([attempt.signal, timeout]) : timeout,
  });
  if (!selected.ok) return false;
  // The browser already accepted the preference. Other tabs need a fresh
  // read even if this tab cannot verify the response or the new session.
  attempt?.onSelected();
  if (attempt?.signal.aborted || selected.data.ok !== true) return false;
  const after = await readWorkspaceSession();
  if (!after.ok) return false;
  const scope = resolveWorkspaceContext(after.data.user);
  return scope.kind === "ready" && scope.context.userId === userId && scope.context.workspaceId === workspaceId;
}

/** A notification to re-read the session, with no workspace or actor data. */
function workspaceSelectionChannel(): BroadcastChannel | null {
  try {
    return typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("storydump:workspace-selection");
  } catch {
    return null;
  }
}

/** Use the chooser's own channel to avoid echoing a switch to its sender.
 * A response accepted just before Back can outlive that subscription. */
export function notifyWorkspaceSelection(watcher: ReturnType<typeof watchWorkspaceSession> | null) {
  const channel = watcher?.channel ?? workspaceSelectionChannel();
  channel?.postMessage("changed");
  if (!watcher?.channel) channel?.close();
}

/** A chooser and a dashboard must both observe a switch. Focus and history
 * restoration also cover browsers without a working BroadcastChannel. */
export function watchWorkspaceSession(onChange: (source: "focus" | "restore" | "selection") => void) {
  const channel = workspaceSelectionChannel();
  const focus = () => onChange("focus");
  const visible = () => {
    if (document.visibilityState === "visible") focus();
  };
  const restore = (event: PageTransitionEvent) => {
    if (event.persisted) onChange("restore");
  };
  const selection = () => onChange("selection");

  channel?.addEventListener("message", selection);
  window.addEventListener("focus", focus);
  window.addEventListener("pageshow", restore);
  document.addEventListener("visibilitychange", visible);
  return {
    channel,
    close() {
      channel?.close();
      window.removeEventListener("focus", focus);
      window.removeEventListener("pageshow", restore);
      document.removeEventListener("visibilitychange", visible);
    },
  };
}

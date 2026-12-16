import { callBff, postJson } from "./bff";
import { resolveWorkspaceContext, verifiedMemberships } from "./workspace-context";

export async function readWorkspaceSession(signal?: AbortSignal) {
  return callBff("/api/auth/session", { cache: "no-store", redirect: "error", signal: signal ?? AbortSignal.timeout(8000) });
}

/** Let the existing selection door check access. Verify the new preference
 * and membership on a separate read before leaving the chooser. */
export async function selectVerifiedWorkspace(workspaceId: string, userId: string): Promise<boolean> {
  const before = await readWorkspaceSession();
  if (!before.ok || !before.data.user || typeof before.data.user !== "object") return false;
  const actor = before.data.user as Record<string, unknown>;
  if (actor.userId !== userId || !verifiedMemberships(actor.workspaces)?.some((row) => row.id === workspaceId)) {
    return false;
  }

  const selected = await callBff(`/api/workspaces/${encodeURIComponent(workspaceId)}/select`, { ...postJson({}), signal: AbortSignal.timeout(8000) });
  if (!selected.ok || selected.data.ok !== true) return false;
  const after = await readWorkspaceSession();
  if (!after.ok) return false;
  const scope = resolveWorkspaceContext(after.data.user);
  return scope.kind === "ready" && scope.context.userId === userId && scope.context.workspaceId === workspaceId;
}

/** A notification to re-read the session, with no workspace or actor data. */
export function workspaceSelectionChannel(): BroadcastChannel | null {
  try {
    return typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("storydump:workspace-selection");
  } catch {
    return null;
  }
}

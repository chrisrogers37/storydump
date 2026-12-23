import type { Workspace } from "./workspaces";

export const workspaceRoleLabels: Record<Workspace["role"], string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
};

export const workspaceStateLabels: Record<Workspace["state"], string> = {
  active: "Active",
  offboarding: "Being deleted",
  suspended: "Suspended",
};

export type WorkspaceContext = {
  userId: string;
  workspaceId: string;
  name: string;
  role: Workspace["role"];
  state: Workspace["state"];
};

export type WorkspaceSelection =
  | { kind: "ready"; context: WorkspaceContext }
  | { kind: "choose"; empty: boolean }
  | { kind: "lost" }
  | { kind: "unavailable" };

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function isMembership(row: unknown): row is Workspace {
  return object(row) &&
    typeof row.id === "string" && row.id.length > 0 &&
    typeof row.name === "string" && row.name.trim().length > 0 &&
    (row.role === "owner" || row.role === "admin" || row.role === "member") &&
    (row.state === "active" || row.state === "offboarding" || row.state === "suspended");
}

/** A partial or ambiguous list cannot establish membership or prove there are none. */
export function verifiedMemberships(value: unknown): Workspace[] | null {
  if (!Array.isArray(value) || !value.every(isMembership)) return null;
  if (new Set(value.map((row) => row.id)).size !== value.length) return null;
  return value;
}

/** The preference selects an exact membership from this signed-in person's current read. */
export function resolveWorkspaceContext(session: unknown): WorkspaceSelection {
  if (!object(session) || typeof session.userId !== "string" || !session.userId) {
    return { kind: "unavailable" };
  }
  const memberships = verifiedMemberships(session.workspaces);
  if (!memberships) return { kind: "unavailable" };
  const selected = session.activeWorkspaceId;
  if (selected === null) return { kind: "choose", empty: memberships.length === 0 };
  if (typeof selected !== "string" || !selected) return { kind: "unavailable" };
  const workspace = memberships.find((row) => row.id === selected);
  if (!workspace) return { kind: "lost" };
  return {
    kind: "ready",
    context: {
      userId: session.userId, workspaceId: workspace.id,
      name: workspace.name, role: workspace.role, state: workspace.state,
    },
  };
}

export function sameWorkspace(a: WorkspaceContext, b: WorkspaceContext): boolean {
  return a.userId === b.userId && a.workspaceId === b.workspaceId;
}

/** A rename updates the display without resetting unrelated editor drafts. */
export function workspaceEditorKey(context: WorkspaceContext): string {
  return JSON.stringify([context.userId, context.workspaceId, context.role, context.state]);
}

export function sameWorkspaceContext(a: WorkspaceContext, b: WorkspaceContext): boolean {
  return workspaceEditorKey(a) === workspaceEditorKey(b) && a.name === b.name;
}

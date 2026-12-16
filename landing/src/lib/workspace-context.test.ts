import { describe, expect, it } from "vitest";
import { resolveWorkspaceContext, sameWorkspace, sameWorkspaceContext, verifiedMemberships } from "./workspace-context";

const A = { id: "a", name: "Sample Studio", role: "owner", state: "offboarding" };
const B = { id: "b", name: "Sample Studio", role: "member", state: "active" };
const session = { userId: "creator", activeWorkspaceId: "a", workspaces: [B, A] };

describe("verified dashboard context", () => {
  it("matches exact membership even with same names, including an offboarding owner", () => {
    expect(resolveWorkspaceContext(session)).toEqual({
      kind: "ready",
      context: { userId: "creator", workspaceId: "a", name: A.name, role: "owner", state: "offboarding" },
    });
  });

  it("distinguishes first run, unselected membership, revoked access and unread membership", () => {
    expect(resolveWorkspaceContext({ ...session, workspaces: [], activeWorkspaceId: null })).toEqual({ kind: "choose", empty: true });
    expect(resolveWorkspaceContext({ ...session, activeWorkspaceId: null })).toEqual({ kind: "choose", empty: false });
    expect(resolveWorkspaceContext({ ...session, workspaces: [B] })).toEqual({ kind: "lost" });
    expect(resolveWorkspaceContext({ ...session, workspaces: null })).toEqual({ kind: "unavailable" });
  });

  it("never treats unknown fields or duplicate rows as a valid roster", () => {
    expect(verifiedMemberships([{ ...A, role: "unrecognized" }])).toBeNull();
    expect(verifiedMemberships([{ ...A, state: "unrecognized" }])).toBeNull();
    expect(verifiedMemberships([{ ...A, name: "" }])).toBeNull();
    expect(verifiedMemberships([A, A])).toBeNull();
  });

  it("does not confuse same place with the same rendered role or lifecycle", () => {
    const result = resolveWorkspaceContext(session);
    if (result.kind !== "ready") throw new Error("invalid test fixture");
    const scope = result.context;
    const demoted = { ...scope, role: "member" as const };
    expect(sameWorkspace(scope, demoted)).toBe(true);
    expect(sameWorkspaceContext(scope, demoted)).toBe(false);
    expect(sameWorkspaceContext(scope, { ...scope, state: "active" })).toBe(false);
    expect(sameWorkspace(scope, { ...scope, userId: "other" })).toBe(false);
    expect(sameWorkspaceContext(scope, { ...scope })).toBe(true);
  });
});

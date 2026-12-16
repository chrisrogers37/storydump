import { describe, expect, it, vi } from "vitest";

const { entry } = vi.hoisted(() => ({ entry: vi.fn() }));
vi.mock("./entry-session", () => ({ resolveEntrySession: entry }));
vi.mock("next/navigation", () => ({
  redirect: (to: string): never => { throw new Error(to); },
  notFound: (): never => { throw new Error("not found"); },
}));

import { requireWorkspacePage } from "./page-guards";

const membership = { id: "sample", name: "Example Studio", role: "owner", state: "offboarding" };
const session = { userId: "creator", activeWorkspaceId: "sample", workspaces: [membership] };

describe("workspace page entry", () => {
  it("gives layout and page the same verified snapshot and keeps offboarding selectable", async () => {
    entry.mockResolvedValue({ kind: "session", session });
    expect(await requireWorkspacePage()).toEqual({
      workspaceId: "sample", session,
      context: { userId: "creator", workspaceId: "sample", name: "Example Studio", role: "owner", state: "offboarding" },
    });
  });

  it.each([
    [{ kind: "signed_out" }, "/login"],
    [{ kind: "unavailable", status: 503 }, "/workspaces?context=unavailable"],
    [{ kind: "session", session: { ...session, workspaces: null } }, "/workspaces?context=unavailable"],
    [{ kind: "session", session: { ...session, workspaces: [] } }, "/workspaces?context=lost"],
    [{ kind: "session", session: { ...session, activeWorkspaceId: null } }, "/workspaces?context=choose"],
    [{ kind: "session", session: { ...session, activeWorkspaceId: null, workspaces: [] } }, "/welcome"],
  ])("redirects a non-ready scope before workspace reads %#", async (state, target) => {
    entry.mockResolvedValue(state);
    await expect(requireWorkspacePage()).rejects.toThrow(target);
  });
});

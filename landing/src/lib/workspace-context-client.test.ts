import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { selectVerifiedWorkspace } from "./workspace-context-client";

const fetchMock = vi.fn();
const a = { id: "a", name: "Sample A", role: "owner", state: "active" };
const b = { id: "b", name: "Sample B", role: "admin", state: "suspended" };
const read = (activeWorkspaceId: string | null, userId = "creator", workspaces: unknown = [a, b]) =>
  Response.json({ user: { activeWorkspaceId, userId, workspaces } });
const ok = () => Response.json({ ok: true });

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("explicit workspace chooser", () => {
  it("checks membership, submits once, and verifies exact scope before succeeding", async () => {
    fetchMock.mockResolvedValueOnce(read("a")).mockResolvedValueOnce(ok()).mockResolvedValueOnce(read("b"));
    expect(await selectVerifiedWorkspace("b", "creator")).toBe(true);
    expect(fetchMock.mock.calls.map(([path, init]) => [path, init.method ?? "GET"])).toEqual([
      ["/api/auth/session", "GET"], ["/api/workspaces/b/select", "POST"], ["/api/auth/session", "GET"],
    ]);
  });

  it.each([
    ["another actor", () => read("a", "other")],
    ["revoked target", () => read("a", "creator", [a])],
    ["unread memberships", () => read("a", "creator", null)],
    ["unreachable session", () => Response.json({}, { status: 503 })],
  ])("sends no selection request for %s", async (_, first) => {
    fetchMock.mockResolvedValueOnce(first());
    expect(await selectVerifiedWorkspace("b", "creator")).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("leaves the user in the chooser after a refused POST", async () => {
    fetchMock.mockResolvedValueOnce(read("a")).mockResolvedValueOnce(Response.json({}, { status: 403 }));
    expect(await selectVerifiedWorkspace("b", "creator")).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["the old preference", () => read("a")],
    ["a different person", () => read("b", "other")],
    ["an invalid role", () => read("b", "creator", [a, { ...b, role: "unknown" }])],
    ["a failed membership read", () => Response.json({}, { status: 503 })],
  ])("does not leave the chooser when the read after the POST finds %s", async (_, after) => {
    fetchMock.mockResolvedValueOnce(read("a")).mockResolvedValueOnce(ok()).mockResolvedValueOnce(after());
    expect(await selectVerifiedWorkspace("b", "creator")).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});

import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchDriveFolders } from "@/lib/drive";
import { GET } from "./route";

const WS = "11111111-1111-4111-8111-111111111111";
const { backend } = vi.hoisted(() => ({ backend: vi.fn() }));
vi.mock("@/lib/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session")>()),
  getSessionToken: async () => "synthetic-session",
}));
vi.mock("@/lib/target-api", () => ({ targetFetch: backend }));

beforeEach(() => {
  backend.mockReset();
  vi.stubGlobal("fetch", (path: string) => GET(
    new NextRequest(new URL(path, "http://loopback.test")),
    { params: Promise.resolve({ id: WS }) },
  ));
});
afterEach(() => vi.unstubAllGlobals());

describe("the browser's folder reader through the real GET", () => {
  it.each([
    [null, "root", false],
    ["shared-with-me", "shared-with-me", true],
    ["folder-fixture", "folder-fixture", false],
  ] as const)("preserves all three response fields for %s", async (parent, returned, truncated) => {
    const data = { parent: returned, folders: [{ id: "child-fixture", name: "Sample" }], truncated };
    backend.mockResolvedValue({ ok: true, data });
    expect(await fetchDriveFolders(WS, parent)).toEqual({ ok: true, ...data });
    expect(backend).toHaveBeenCalledExactlyOnceWith(
      `/workspaces/${WS}/drive/folders${parent ? `?parent=${parent}` : ""}`, "synthetic-session",
    );
  });

  it.each([
    {},
    { parent: "root", folders: [], truncated: null },
    { parent: "root", folders: [], truncated: true },
    { parent: "folder-fixture", folders: [{ name: "Malformed" }], truncated: false },
    { parent: "folder-fixture", folders: [{ id: "same", name: "One" }, { id: "same", name: "Two" }], truncated: true },
  ])("does not invent an empty listing from %j", async (data) => {
    backend.mockResolvedValue({ ok: true, data });
    expect(await fetchDriveFolders(WS, "folder-fixture"))
      .toEqual({ ok: false, error: "malformed_response", status: 502 });
  });

  it("preserves a proven empty listing and the distinct grantor refusal", async () => {
    const data = { parent: "root", folders: [], truncated: false };
    backend.mockResolvedValueOnce({ ok: true, data })
      .mockResolvedValueOnce({ ok: false, status: 403, error: "drive_not_yours" });
    expect(await fetchDriveFolders(WS, null)).toEqual({ ok: true, ...data });
    expect(await fetchDriveFolders(WS, null)).toEqual({ ok: false, status: 403, error: "drive_not_yours" });
  });
});

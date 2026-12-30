import { NextRequest, NextResponse } from "next/server";
import { beforeEach, expect, it, vi } from "vitest";

const { targetFetch, requireWorkspace } = vi.hoisted(() => ({ targetFetch: vi.fn(), requireWorkspace: vi.fn() }));
vi.mock("@/lib/target-api", () => ({ targetFetch }));
vi.mock("@/lib/route-guards", async (load) => ({
  ...(await load<typeof import("@/lib/route-guards")>()), requireWorkspace,
}));
import { GET } from "./route";

const id = "11111111-1111-4111-8111-111111111111";
const other = "22222222-2222-4222-8222-222222222222";

function get(cookie = `storydump_workspace=${id}`) {
  return GET(new NextRequest(`https://fixture.example.test/api/workspaces/${id}/library/reading`, { headers: { cookie } }),
    { params: Promise.resolve({ id }) });
}

beforeEach(() => {
  targetFetch.mockReset();
  requireWorkspace.mockResolvedValue({ token: "fixture-only", id });
});

it("passes on how far past posts are indexed, and nothing else of the Library's list", async () => {
  targetFetch.mockResolvedValueOnce({ ok: true, data: {
    sources: [
      { id: "posts", provider: "instagram_past_posts", label: "Northside", handle: "northside", status: "connected",
        coverage: "indexing", oldest_observed_at: "2026-11-01T00:00:00+00:00" },
      { id: "folder", provider: "gdrive", label: "Private folder", status: "connected", coverage: "complete" },
    ],
    sources_truncated: false, categories: ["Private category"], categories_truncated: false,
  } });
  const response = await get();
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
  expect(await response.json()).toEqual({
    sources: [{ id: "posts", coverage: "indexing", oldest: "2026-11-01T00:00:00+00:00" }],
  });
  expect(targetFetch.mock.calls.map(([path, token]) => [path, token])).toEqual([
    [`/workspaces/${id}/library/options`, "fixture-only"],
  ]);
  expect(targetFetch.mock.calls[0][2].signal).toBeInstanceOf(AbortSignal);
});

it("answers for nobody without a session", async () => {
  requireWorkspace.mockResolvedValueOnce(NextResponse.json({ error: "unauthenticated" }, { status: 401 }));
  expect((await get()).status).toBe(401);
  expect(targetFetch).not.toHaveBeenCalled();
});

it.each([
  ["another workspace is selected", `storydump_workspace=${other}`],
  ["none is", ""],
  ["the selection comes twice", `storydump_workspace=${id}; storydump_workspace=${id}`],
])("reads nothing when %s", async (_, cookie) => {
  const response = await get(cookie);
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ error: "workspace_changed" });
  expect(targetFetch).not.toHaveBeenCalled();
});

it("preserves a real refusal", async () => {
  targetFetch.mockResolvedValueOnce({ ok: false, status: 403, error: "not_allowed" });
  const response = await get();
  expect(response.status).toBe(403);
  expect(await response.json()).toEqual({ error: "not_allowed" });
});

it.each([
  ["a body that is not JSON", { ok: false, status: 200, error: "malformed_response" }],
  ["no body", { ok: true, data: undefined }],
  ["a missing list", { ok: true, data: { categories: [] } }],
])("does not turn %s into an answer", async (_, options) => {
  targetFetch.mockResolvedValueOnce(options);
  const response = await get();
  expect(response.status).toBe(502);
  expect(await response.json()).toEqual({ error: "reading_unavailable" });
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
});

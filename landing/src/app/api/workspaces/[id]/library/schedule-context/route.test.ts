import { NextRequest } from "next/server";
import { beforeEach, expect, it, vi } from "vitest";

const { targetFetch, requireWorkspace } = vi.hoisted(() => ({
  targetFetch: vi.fn(), requireWorkspace: vi.fn(),
}));
vi.mock("@/lib/target-api", () => ({ targetFetch }));
vi.mock("@/lib/route-guards", async (load) => ({
  ...(await load<typeof import("@/lib/route-guards")>()), requireWorkspace,
}));
import { GET } from "./route";

const id = "11111111-1111-4111-8111-111111111111";
const fixture = { params: Promise.resolve({ id }) };
const request = (cookie: string) => new NextRequest(
  `https://fixture.example.test/api/workspaces/${id}/library/schedule-context`,
  { headers: { cookie } },
);
beforeEach(() => {
  targetFetch.mockReset();
  requireWorkspace.mockResolvedValue({ token: "fixture-only", id });
});

it("rejects duplicate selection cookies before any destination reads, even when both values match", async () => {
  const response = await GET(request(`storydump_workspace=${id}; storydump_workspace=${id}`), fixture);
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ error: "workspace_changed" });
  expect(targetFetch).not.toHaveBeenCalled();
});

it("reads only accounts and workspace configuration for a matching selection", async () => {
  targetFetch.mockResolvedValueOnce({ ok: true, data: { accounts: [] } })
    .mockResolvedValueOnce({ ok: true, data: { id, tz: "America/New_York" } });
  const response = await GET(request(`storydump_workspace=${id}`), fixture);
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
  expect(await response.json()).toEqual({ accounts: [], workspaceTz: "America/New_York" });
  expect(targetFetch.mock.calls.map(([path]) => path)).toEqual([
    `/workspaces/${id}/accounts`, `/workspaces/${id}`,
  ]);
});

it.each([
  [{ ok: false, status: 200, error: "malformed_response" }, { ok: true, data: { id, tz: null } }],
  [{ ok: true, data: { accounts: [] } }, { ok: false, status: 200, error: "malformed_response" }],
  [{ ok: true, data: undefined }, { ok: true, data: { id, tz: null } }],
  [{ ok: true, data: { accounts: [null] } }, { ok: true, data: { id, tz: null } }],
  [{ ok: true, data: { accounts: [{}] } }, { ok: true, data: { id, tz: null } }],
  [{ ok: true, data: { accounts: [] } }, { ok: true, data: { id } }],
  [{ ok: true, data: { accounts: [] } }, { ok: true, data: { tz: null } }],
  [{ ok: true, data: { accounts: [] } }, { ok: true, data: { id: "different", tz: null } }],
  [{ ok: true, data: { accounts: [] } }, { ok: true, data: { id, tz: 123 } }],
  [{ ok: true, data: { accounts: [{ id, state: "unrecognized", display_name: null, handle: null, tz: null }] } },
    { ok: true, data: { id, tz: "UTC" } }],
  [{ ok: true, data: { accounts: [] } }, { ok: true, data: { id, tz: "Not/AZone" } }],
])("does not turn an invalid success into an empty schedule context %#", async (accounts, config) => {
  targetFetch.mockResolvedValueOnce(accounts).mockResolvedValueOnce(config);
  const response = await GET(request(`storydump_workspace=${id}`), fixture);
  expect(response.status).toBe(502);
  expect(await response.json()).toEqual({ error: "schedule_context_unavailable" });
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
});

it("accepts a valid destination with no workspace zone", async () => {
  const destination = { id, state: "active", handle: null, display_name: "Fixture", tz: "Europe/Paris" };
  targetFetch.mockResolvedValueOnce({ ok: true, data: { accounts: [destination] } })
    .mockResolvedValueOnce({ ok: true, data: { id, tz: null } });
  const response = await GET(request(`storydump_workspace=${id}`), fixture);
  expect(await response.json()).toEqual({ accounts: [destination], workspaceTz: null });
});

it("preserves a real refusal without exposing scheduler fields", async () => {
  targetFetch.mockResolvedValueOnce({ ok: false, status: 403, error: "not_allowed" })
    .mockResolvedValueOnce({ ok: true, data: { id, tz: null } });
  const response = await GET(request(`storydump_workspace=${id}`), fixture);
  expect(response.status).toBe(403);
  expect(await response.json()).toEqual({ error: "not_allowed" });
});

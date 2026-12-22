import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { targetFetch, requireWorkspace, knownTimeZone } = vi.hoisted(() => ({
  targetFetch: vi.fn(), requireWorkspace: vi.fn(), knownTimeZone: vi.fn(),
}));
vi.mock("@/lib/target-api", () => ({ targetFetch }));
vi.mock("@/lib/route-guards", async (load) => ({
  ...(await load<typeof import("@/lib/route-guards")>()), requireWorkspace,
}));
vi.mock("@/lib/zoned-dates", async (load) => {
  const real = await load<typeof import("@/lib/zoned-dates")>();
  return { ...real, knownTimeZone: knownTimeZone.mockImplementation(real.knownTimeZone) };
});
import { GET } from "./route";

const id = "11111111-1111-4111-8111-111111111111";
const account = "22222222-2222-4222-8222-222222222222";
const asked = { account, from: "2027-01-04", tz: "America/New_York" };
const empty = {
  planned: [], repeating: [], predicted: [],
  planned_truncated: false, repeating_truncated: false, predicted_truncated: false,
};

function get(query: Record<string, string> = asked, cookie = `storydump_workspace=${id}`) {
  return GET(new NextRequest(
    `https://fixture.example.test/api/workspaces/${id}/library/schedule-week?${new URLSearchParams(query)}`,
    { headers: { cookie } },
  ), { params: Promise.resolve({ id }) });
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2027-01-06T12:00:00Z"), toFake: ["Date"] });
  targetFetch.mockReset();
  knownTimeZone.mockClear();
  requireWorkspace.mockResolvedValue({ token: "fixture-only", id });
});
afterEach(() => { vi.useRealTimers(); });

it("answers with the chosen account's week from one read of what is coming up", async () => {
  targetFetch.mockResolvedValueOnce({ ok: true, data: {
    ...empty,
    planned: [
      { ig_account_id: account, schedule_slot_at: "2027-01-07T19:30:00+00:00", file_name: "harbor.jpg", caption: "private" },
      { ig_account_id: id, schedule_slot_at: "2027-01-07T19:30:00+00:00", file_name: "theirs.jpg" },
    ],
  } });
  const response = await get();
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
  const none = { planned: [], repeats: [], slots: [] };
  // Wednesday to Sunday: the week is under way.
  expect(await response.json()).toEqual({ current: true, partial: false, days: [
    { date: "2027-01-06", ...none },
    { date: "2027-01-07", ...none, planned: [{ at: "2027-01-07T19:30:00+00:00", name: "harbor.jpg" }] },
    { date: "2027-01-08", ...none }, { date: "2027-01-09", ...none }, { date: "2027-01-10", ...none },
  ] });
  expect(targetFetch.mock.calls.map(([path, token]) => [path, token])).toEqual([
    [`/workspaces/${id}/upcoming?from=2027-01-02&to=2027-01-13`, "fixture-only"],
  ]);
  expect(targetFetch.mock.calls[0][2].signal).toBeInstanceOf(AbortSignal);
});

it("rejects duplicate selection cookies before any read, even when both values match", async () => {
  const response = await get(asked, `storydump_workspace=${id}; storydump_workspace=${id}`);
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ error: "workspace_changed" });
  expect(targetFetch).not.toHaveBeenCalled();
});

it.each([
  ["no account", { from: asked.from, tz: asked.tz }],
  ["an account that is not an id", { ...asked, account: "../accounts" }],
  ["a date that is not one", { ...asked, from: "2027-02-30" }],
])("refuses %s before any read", async (_, query) => {
  const response = await get(query);
  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({ error: "invalid_week" });
  expect(targetFetch).not.toHaveBeenCalled();
});

it("refuses a zone nobody knows", async () => {
  targetFetch.mockResolvedValueOnce({ ok: true, data: empty });
  const response = await get({ ...asked, tz: "Not/AZone" });
  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({ error: "invalid_week" });
});

it.each([
  ["refuses", { ok: false, status: 403, error: "not_allowed" }],
  ["sends something else", { ok: false, status: 200, error: "malformed_response" }],
])("reads the zone after the API's answer, so not when the API %s", async (_, upcoming) => {
  targetFetch.mockResolvedValueOnce(upcoming);
  await get();
  expect(knownTimeZone).not.toHaveBeenCalled();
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
  ["a missing list", { ok: true, data: { ...empty, repeating: undefined } }],
])("does not turn %s into an empty week", async (_, upcoming) => {
  targetFetch.mockResolvedValueOnce(upcoming);
  const response = await get();
  expect(response.status).toBe(502);
  expect(await response.json()).toEqual({ error: "schedule_week_unavailable" });
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
});

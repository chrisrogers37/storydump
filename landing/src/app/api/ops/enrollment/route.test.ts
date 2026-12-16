import { beforeEach, expect, it, vi } from "vitest";

const { getSessionToken, targetFetch } = vi.hoisted(() => ({
  getSessionToken: vi.fn(),
  targetFetch: vi.fn(),
}));

vi.mock("@/lib/session", async (actual) => ({
  ...(await actual<typeof import("@/lib/session")>()),
  getSessionToken,
}));
vi.mock("@/lib/target-api", () => ({ targetFetch }));

const { POST } = await import("./route");

const change = {
  action: "pause",
  expected_revision: 7,
  reason: "incident",
  request_key: "00000000-0000-4000-8000-000000000001",
};

function post(body: unknown, headers: Record<string, string> = {}) {
  const request = new Request("https://storydump.app/api/ops/enrollment", {
    method: "POST",
    headers: { "content-type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
  return POST(request as Parameters<typeof POST>[0]);
}

beforeEach(() => {
  vi.resetAllMocks();
  getSessionToken.mockResolvedValue("test-session");
});

it("refuses a cross-site action before reading the session or contacting the API", async () => {
  expect((await post(change, { "sec-fetch-site": "cross-site" })).status).toBe(403);
  expect(getSessionToken).not.toHaveBeenCalled();
  expect(targetFetch).not.toHaveBeenCalled();
});

it("refuses a missing session and a malformed body before contacting the API", async () => {
  getSessionToken.mockResolvedValueOnce(null);
  expect((await post(change)).status).toBe(401);
  expect((await post([change])).status).toBe(400);
  expect(targetFetch).not.toHaveBeenCalled();
});

it("forwards the unchanged compare-and-set key and preserves a stale refusal", async () => {
  targetFetch.mockResolvedValue({
    ok: false,
    status: 409,
    error: "enrollment_stale",
  });
  const response = await post(change);
  expect(targetFetch).toHaveBeenCalledExactlyOnceWith("/ops/enrollment", "test-session", {
    method: "POST",
    body: JSON.stringify(change),
  });
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({
    error: "enrollment_stale",
  });
});

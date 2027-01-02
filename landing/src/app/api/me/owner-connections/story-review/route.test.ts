import { NextRequest } from "next/server";
import { afterAll, afterEach, beforeEach, expect, it, vi } from "vitest";
import { POST } from "./route";

vi.hoisted(() => { vi.stubEnv("TARGET_API_URL", "https://api.storydump.app"); });
const actor = crypto.randomUUID();
const workspace = crypto.randomUUID();
const session = { token: "fixture-session" };
vi.mock("@/lib/session", () => ({
  getSessionToken: async () => session.token,
  resolveSessionToken: async () => ({ userId: actor }),
}));

const upstream = vi.fn<typeof fetch>();
const origin = "https://storydump.app";
const endpoint = origin + "/api/me/owner-connections/story-review";
const body = { workspace_id: workspace, review_ref: "a".repeat(64) };
const review = {
  state: "posted", origin: "planned", scheduled_at: "2026-12-14T16:15:00Z",
  state_since: "2026-12-14T16:15:32.123456Z", evidence: "Instagram confirmation recorded",
  review_url: origin + "/dashboard/story-review#" + body.review_ref,
};
const headers = {
  origin, "sec-fetch-site": "same-origin", "X-Owner-Actor": actor, "content-type": "application/json",
  cookie: "storydump_workspace=" + workspace,
};

function post(raw = JSON.stringify(body), extra: Record<string, string> = {}, url = endpoint) {
  return POST(new NextRequest(url, { method: "POST", headers: { ...headers, ...extra }, body: raw }));
}

beforeEach(() => {
  session.token = "fixture-session";
  vi.stubGlobal("fetch", upstream.mockReset());
});
afterEach(() => { vi.unstubAllGlobals(); });
afterAll(() => { vi.unstubAllEnvs(); });

it("relays the reference only in the session-authenticated body and returns the exact private record", async () => {
  upstream.mockResolvedValueOnce(Response.json(review));
  const response = await post();
  expect(await response.json()).toEqual(review);
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  expect(upstream).toHaveBeenCalledOnce();
  const [url, init] = upstream.mock.calls[0];
  expect(url).toBe("https://api.storydump.app/api/v1/me/owner-connections/story-review");
  expect(init).toMatchObject({ method: "POST", body: JSON.stringify(body), cache: "no-store", redirect: "manual", credentials: "omit" });
  const sent = new Headers(init?.headers);
  expect(sent.get("authorization")).toBe("Bearer fixture-session");
  for (const key of ["origin", "cookie", "X-Owner-Actor"]) expect(sent.has(key)).toBe(false);
});

it("refuses cross-site requests, alternate origins, changed actors, selections and client credentials", async () => {
  const refused: Record<string, string>[] = [{ origin: "https://other.invalid" }, { origin: "" }, { "sec-fetch-site": "same-site" },
    { cookie: headers.cookie + "; " + headers.cookie }, { cookie: "storydump_workspace=" + crypto.randomUUID() }];
  for (const extra of refused) {
    expect((await post(undefined, extra)).status).toBe(403);
  }
  expect((await post(undefined, {}, "https://other.invalid/api/me/owner-connections/story-review")).status).toBe(404);
  expect((await post(undefined, { "X-Owner-Actor": crypto.randomUUID() })).status).toBe(401);
  expect((await post(undefined, { authorization: "Bearer ignored" })).status).toBe(401);
  session.token = "";
  expect((await post()).status).toBe(401);
  expect(upstream).not.toHaveBeenCalled();
});

it("accepts only one canonical workspace and a 64-character lowercase hex reference", async () => {
  for (const edit of [{ workspace_id: "not-a-workspace" }, { request: "extra" },
    ...[null, "", "a".repeat(63), "a".repeat(65), "A".repeat(64), "g".repeat(64), review.review_url]
      .map(review_ref => ({ review_ref }))]) {
    expect((await post(JSON.stringify({ ...body, ...edit }))).status).toBe(400);
  }
  const duplicateRef = '{"review_ref":"' + "b".repeat(64) + '",' + JSON.stringify(body).slice(1);
  expect((await post(duplicateRef)).status).toBe(400);
  expect((await post(undefined, {}, endpoint + "?ref=extra")).status).toBe(400);
  expect((await post("a".repeat(8193))).status).toBe(413);
  expect(upstream).not.toHaveBeenCalled();
});

it("does not relay another review, extra data or an unsupported outcome", async () => {
  for (const edit of [
    { state: "scheduled" }, { state: "unknown" }, { evidence: "Confirmed" }, { origin: "unknown" },
    { state: "posted", evidence: "Pending" }, { state: "review_required", evidence: "No confirmed outcome" },
    { scheduled_at: "2026-02-31T00:00:00Z" }, { state_since: "2026-12-14T16:15:00+00:00" },
    { review_url: review.review_url.replace(origin, "https://other.invalid") },
    { review_url: review.review_url + "?extra" }, { review_url: review.review_url.slice(0, -1) + "b" },
    { review_url: null }, { caption: "private" }, { id: crypto.randomUUID() },
  ]) {
    upstream.mockResolvedValueOnce(Response.json({ ...review, ...edit }));
    const response = await post();
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: "malformed_response" });
  }
});

import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TARGET_API_URL } from "@/lib/target-api";
import { POST } from "./route";

const actor = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const workspace_id = "11111111-1111-4111-8111-111111111111";
const connection_ref = "22222222-2222-4222-8222-222222222222";
const operation_id = "1790000000000." + connection_ref;
const receipt = { operation_id, stopped: true, retired_at: "2026-09-21T14:00:00Z" };
const issuer = "https://issuer.invalid";
const redirect_uri = "http://127.0.0.1:53214/callback";
const state = "fixture";
const client = { client_id: "test-cli", resource: issuer + "/owner", redirect_uri };
const request = {
  ...client, state, response_type: "code", scope: "workspace:status",
  code_challenge_method: "S256", code_challenge: "A".repeat(43),
};
const review = {
  ...client, connection_ref, audience: "cli", scopes: [request.scope],
  workspace_ref: "ws_" + "a".repeat(32), pending_until: "2026-09-21T14:00:00Z",
};
const revoke = { workspace_id, connection_ref };
const allow = { ...revoke, decision: "allow", state };
const callback = redirect_uri + "?" + new URLSearchParams({ iss: issuer, state });
const session = { token: "fixture-session" };
vi.mock("@/lib/session", async actual => ({
  ...await actual<typeof import("@/lib/session")>(),
  getSessionToken: async () => session.token,
}));

const upstream = vi.fn<typeof fetch>();
beforeEach(() => {
  session.token = "fixture-session";
  vi.stubGlobal("fetch", upstream.mockReset());
});
afterEach(() => { vi.unstubAllGlobals(); });

function post(action: string, body: unknown, headers: Record<string, string> = {}) {
  const request = new NextRequest("https://web.invalid/api/me/owner-connections/" + action, {
    method: "POST", body: typeof body === "string" ? body : JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Owner-Actor": actor,
      origin: "https://web.invalid", cookie: "unrelated=private", ...headers },
  });
  return POST(request, { params: Promise.resolve({ action }) });
}

function reply(data: unknown, status = 200) {
  upstream.mockResolvedValueOnce(Response.json({ user: { id: actor } }))
    .mockResolvedValueOnce(Response.json(data, { status }));
}

it.each([
  ["review", { workspace_id, request }, review],
  ["decision", allow, { redirect_uri: callback + "&code=" + "A".repeat(43) }],
  ["decision", { ...allow, decision: "deny" }, { redirect_uri: callback + "&error=access_denied" }],
  ["revoke", revoke, { revoked: true }],
  ["stop", { operation_id }, receipt],
  ["stop-status", { operation_id }, receipt],
] as const)("confirms %s only through the session and the fixed management path", async (action, body, result) => {
  reply(result);
  const response = await post(action, body);
  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  expect(await response.json()).toEqual(result);
  const base = TARGET_API_URL + "/api/v1/me";
  expect(upstream.mock.calls.map(([url]) => url)).toEqual([base, base + "/owner-connections/" + action]);
  for (const [, init] of upstream.mock.calls) {
    expect(init).toMatchObject({ redirect: "manual", credentials: "omit", cache: "no-store" });
    expect(init).not.toHaveProperty("expectedStatus");
    const headers = new Headers(init?.headers);
    expect(headers.get("Authorization")).toBe("Bearer fixture-session");
    for (const header of ["origin", "cookie", "X-Owner-Actor"]) expect(headers.has(header)).toBe(false);
  }
  expect(upstream.mock.calls[1][1]).toMatchObject({ method: "POST", body: JSON.stringify(body) });
});

it("checks provenance before authentication and binds a stop to the same person across tabs", async () => {
  session.token = "";
  expect((await post("stop", { operation_id }, { origin: "https://other.invalid" })).status).toBe(403);
  expect((await post("stop", { operation_id })).status).toBe(401);
  session.token = "fixture-session";
  expect((await post("stop", { operation_id }, { Authorization: "Bearer ignored" })).status).toBe(401);
  expect(upstream).not.toHaveBeenCalled();
  upstream.mockResolvedValueOnce(Response.json({ user: { id: workspace_id } }));
  expect((await post("stop", { operation_id })).status).toBe(401);
  expect(upstream).toHaveBeenCalledTimes(1);
});

it("rejects extra actions, duplicate fields, non-JSON and oversized bytes before forwarding", async () => {
  expect((await post("tokens", {})).status).toBe(404);
  expect((await post("revoke", revoke, { "Content-Type": "text/plain" })).status).toBe(400);
  expect((await post("stop", JSON.stringify({ operation_id }) + " ".repeat(8192))).status).toBe(413);
  expect((await post("stop", `{"operation_id":"old","operation_id":"${operation_id}"}`)).status).toBe(400);
  expect((await post("stop", { operation_id: "1790000000000." + actor.replace("-4", "-5") })).status).toBe(400);
  expect((await post("decision", { ...allow, decision: "auto" })).status).toBe(400);
  expect((await post("revoke", { ...revoke, actor })).status).toBe(400);
  for (const edit of [{ scope: "publish" }, { redirect_uri: "http://localhost:53214/callback" },
    { code_challenge_method: "plain" }, { resource: issuer + "/mcp" }, { token: "private" }]) {
    expect((await post("review", { workspace_id, request: { ...request, ...edit } })).status).toBe(400);
  }
  expect(upstream).not.toHaveBeenCalled();
});

it("rejects redirects, unexpected success, unreadable bodies and mismatched receipts without replay", async () => {
  for (const status of [202, 206, 307]) {
    reply(receipt, status);
    expect((await post("stop", { operation_id })).status).toBe(502);
  }
  upstream.mockResolvedValueOnce(Response.json({ user: { id: actor } })).mockResolvedValueOnce(new Response("{"));
  expect((await post("stop", { operation_id })).status).toBe(502);
  for (const edit of [{ secret: "private" }, { stopped: false }, { retired_at: null },
    { operation_id: "1790000000000." + actor }]) {
    reply({ ...receipt, ...edit });
    const response = await post("stop-status", { operation_id });
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: "malformed_response" });
  }
  expect(upstream).toHaveBeenCalledTimes(16);
});

it("rejects mismatched selections, ambiguous callbacks and unconfirmed revokes", async () => {
  reply({ ...review, client_id: "other" });
  expect((await post("review", { workspace_id, request })).status).toBe(502);
  for (const suffix of ["&error=access_denied", "&code=bad", "&code=" + "a".repeat(43) + "&state=other"]) {
    reply({ redirect_uri: callback + suffix });
    expect((await post("decision", allow)).status).toBe(502);
  }
  reply({ revoked: false });
  expect((await post("revoke", revoke)).status).toBe(502);
});

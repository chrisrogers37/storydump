import { NextRequest } from "next/server";
import { afterAll, afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET } from "./route";
import { POST } from "../[action]/route";
import { GET as list } from "../route";

vi.hoisted(() => { vi.stubEnv("TARGET_API_URL", "https://api.storydump.app"); });
vi.mock("@/lib/session", async actual => ({
  ...await actual<typeof import("@/lib/session")>(),
  getSessionToken: async () => "fixture-session",
}));

const actor = crypto.randomUUID();
const workspace = crypto.randomUUID();
const issuer = "https://api.storydump.app";
const base = issuer + "/api/v1/me";
const web = "https://storydump.app";
const path = "/api/me/owner-connections";
const client = {
  label: "Codex", client_id: "storydump-codex", audience: "mcp", redirect_uri: "http://127.0.0.1/callback",
};
const profile = { issuer, clients: [client] };
const disabled = { issuer, clients: [] };
const headers = {
  "X-Owner-Actor": actor, "sec-fetch-site": "same-origin",
  cookie: "storydump_workspace=" + workspace, "X-Owner-Workspace": workspace,
};
const upstream = vi.fn<typeof fetch>();
beforeEach(() => {
  vi.stubGlobal("fetch", upstream.mockReset());
});
afterEach(() => vi.unstubAllGlobals());
afterAll(() => vi.unstubAllEnvs());

function reply(data: unknown, status = 200) {
  upstream.mockResolvedValueOnce(Response.json({ user: { id: actor } }))
    .mockResolvedValueOnce(Response.json(data, { status }));
}
function get(init: Record<string, string> = headers, origin = web) {
  return GET(new NextRequest(origin + path + "/profile", { headers: init }));
}

it("forwards only a session and the current selection and omits stale selections for account recovery", async () => {
  reply(profile);
  const response = await get();
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  expect(await response.json()).toEqual(profile);
  reply(disabled);
  expect(await (await get({ "X-Owner-Actor": actor, cookie: headers.cookie })).json()).toEqual(disabled);
  expect(upstream.mock.calls.map(([url]) => url)).toEqual([
    base, base + "/owner-connections/profile?workspace_id=" + workspace,
    base, base + "/owner-connections/profile",
  ]);
  for (const [, init] of upstream.mock.calls) {
    expect(init).toMatchObject({ credentials: "omit", cache: "no-store", redirect: "manual" });
    const sent = new Headers(init?.headers);
    expect(sent.get("authorization")).toBe("Bearer fixture-session");
    for (const key of ["X-Owner-Actor", "X-Owner-Workspace", "cookie", "origin"]) expect(sent.has(key)).toBe(false);
  }
});

it("never sends a session to a different configured API, even during account recovery", async () => {
  vi.stubEnv("TARGET_API_URL", "https://other.invalid");
  vi.resetModules();
  try {
    const { GET: mismatched } = await import("./route");
    for (const init of [headers, { "X-Owner-Actor": actor }]) {
      const response = await mismatched(new NextRequest(web + path + "/profile", { headers: init }));
      expect(response.status).toBe(503);
    }
    expect(upstream).not.toHaveBeenCalled();
  } finally {
    vi.stubEnv("TARGET_API_URL", issuer);
    vi.resetModules();
  }
});

it("keeps disabled distinct from management and rejects untrusted or identifying public fields", async () => {
  reply(null, 404);
  expect((await get()).status).toBe(404);
  reply(disabled);
  expect(await (await get()).json()).toEqual(disabled);
  const planning = { ...profile, contract: "sd3" };
  reply(planning);
  expect(await (await get()).json()).toEqual(planning);
  const readiness = { ...profile, contract: "sd4" };
  reply(readiness);
  expect(await (await get()).json()).toEqual(readiness);
  reply(profile);
  expect((await get({ "X-Owner-Actor": actor })).status).toBe(502);
  for (const malformed of [
    { ...disabled, contract: "sd3" }, { ...disabled, contract: "sd4" },
    { ...profile, contract: "sd2" }, { ...profile, contract: "sd5" },
    { ...planning, extra: "field" }, ...[planning, readiness].map(offer => ({ ...offer, clients: [
      { ...client, client_id: "storydump-claude", label: "Claude", redirect_uri: "https://claude.ai/api/mcp/auth_callback" },
    ] })),
    { ...profile, user: actor }, { ...profile, issuer: "https://issuer.invalid" },
    { issuer, clients: [client, client] },
    ...[{ client_id: "storydump-workspace-cli" }, { audience: "cli" }, { label: "Claude" },
      { workspace_id: workspace }, { redirect_uri: "https://client.invalid/callback" },
    ].map(change => ({ issuer, clients: [{ ...client, ...change }] })),
  ]) {
    reply(malformed);
    const response = await get();
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: "malformed_response" });
  }
});

it("never forwards an untrusted origin, bearer, duplicate selection or workspace switch", async () => {
  expect((await get(headers, "https://other.invalid")).status).toBe(404);
  expect((await get({ ...headers, authorization: "Bearer ignored" })).status).toBe(401);
  expect((await get({ ...headers, "sec-fetch-site": "same-site" })).status).toBe(403);
  expect((await get({ ...headers, origin: "https://other.invalid" })).status).toBe(403);
  expect((await get({ ...headers, cookie: headers.cookie + "; " + headers.cookie })).status).toBe(403);
  expect((await get({ ...headers, "X-Owner-Workspace": crypto.randomUUID() })).status).toBe(403);
  expect((await list(new NextRequest(web + path + "?workspace_id=" + crypto.randomUUID(), { headers }))).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
});

const setup = {
  client_id: client.client_id, resource: issuer + "/mcp", state: "sample", redirect_uri: "http://127.0.0.1:1234/callback",
  response_type: "code", scope: "workspace:status", code_challenge_method: "S256", code_challenge: "A".repeat(43),
};

it("preserves each connection’s consent version on a mixed page and refuses unknown versions", async () => {
  const row = {
    client_id: setup.client_id, audience: "mcp", resource: setup.resource,
    connection_ref: crypto.randomUUID(), workspace_ref: "ws_" + "a".repeat(32), scopes: [setup.scope],
    state: "blocked", expires_at: "2026-01-01T00:00:00Z", first_read_at: null, last_read_at: null, access_until: null,
  };
  const planning = { ...row, connection_ref: crypto.randomUUID(), contract: "sd3", state: "pending" };
  const current = { ...planning, connection_ref: crypto.randomUUID(), contract: "sd4", scopes: ["workspace:readiness"] };
  const narrowed = { ...row, connection_ref: crypto.randomUUID(), contract: "sd4", state: "revoked" };
  const url = web + path + "?workspace_id=" + workspace;
  const page = { connections: [row, planning, current, narrowed], next_cursor: null };
  reply(page);
  expect(await (await list(new NextRequest(url, { headers }))).json()).toEqual(page);
  for (const malformed of [
    { ...row, scopes: current.scopes }, { ...planning, scopes: current.scopes },
    { ...current, scopes: row.scopes }, { ...current, contract: "sd5" },
    { ...current, client_id: "storydump-claude" }, { ...current, resource: "https://issuer.invalid/mcp" },
  ]) {
    reply({ ...page, connections: [malformed] });
    expect((await list(new NextRequest(url, { headers }))).status).toBe(502);
  }
});

function post(action: string, body: object, origin = web) {
  return POST(new NextRequest(web + path + "/" + action, {
    method: "POST", body: JSON.stringify(body), headers: { ...headers, origin, "Content-Type": "application/json" },
  }), { params: Promise.resolve({ action }) });
}

it("binds the hosted review to the session selection and accepts a registered MCP loopback callback", async () => {
  const review = {
    client_id: setup.client_id, audience: "mcp", resource: setup.resource, redirect_uri: setup.redirect_uri,
    connection_ref: crypto.randomUUID(), workspace_ref: "ws_" + "a".repeat(32),
    scopes: [setup.scope], pending_until: "2026-01-01T00:00:00Z",
  };
  const body = { workspace_id: workspace, request: setup };
  expect((await post("review", body, "https://other.invalid")).status).toBe(403);
  expect((await post("review", { ...body, workspace_id: crypto.randomUUID() })).status).toBe(403);
  expect((await post("review", { ...body, request: { ...setup, client_id: "storydump-workspace-cli" } })).status).toBe(400);
  expect(upstream).not.toHaveBeenCalled();
  reply(review);
  expect(await (await post("review", body)).json()).toEqual(review);
  const planning = { ...review, contract: "sd3" };
  reply(planning);
  expect(await (await post("review", body)).json()).toEqual(planning);
  reply({ ...review, contract: "sd4" });
  expect((await post("review", body)).status).toBe(502);
  const request = { ...setup, scope: "workspace:status workspace:readiness" };
  const ready = { ...review, contract: "sd4", scopes: ["workspace:readiness", "workspace:status"] };
  reply(ready);
  expect(await (await post("review", { ...body, request })).json()).toEqual(ready);
  for (const malformed of [
    { ...review, scopes: ready.scopes }, { ...planning, scopes: ready.scopes },
    { ...ready, scopes: ["workspace:readiness"] }, { ...ready, scopes: [...ready.scopes, "stories:planned"] },
  ]) {
    reply(malformed);
    expect((await post("review", { ...body, request })).status).toBe(502);
  }
  const decision = { workspace_id: workspace, connection_ref: review.connection_ref, decision: "deny", state: setup.state };
  const callback = (iss: string) => ({
    redirect_uri: setup.redirect_uri + "?" + new URLSearchParams({ iss, state: setup.state, error: "access_denied" }),
  });
  reply(callback("https://issuer.invalid"));
  expect((await post("decision", decision)).status).toBe(502);
  reply(callback(issuer));
  expect(await (await post("decision", decision)).json()).toEqual(callback(issuer));
});

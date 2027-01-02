import { NextRequest } from "next/server";
import { afterAll, afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET } from "./route";
import { POST } from "../[action]/route";
import { GET as list } from "../route";
import { GET as changes } from "../changes/route";
import { POST as decide } from "../changes/decision/route";
import { POST as proposedImage } from "../changes/image/route";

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
  const inspection = { ...profile, contract: "sd5", contracts: ["sd3", "sd4", "sd5"] };
  for (const offer of [inspection, { ...inspection, contracts: ["sd3", "sd5"] }]) {
    reply(offer);
    expect(await (await get()).json()).toEqual(offer);
  }
  reply(profile);
  expect((await get({ "X-Owner-Actor": actor })).status).toBe(502);
  for (const malformed of [
    { ...disabled, contract: "sd3" }, { ...disabled, contract: "sd4" },
    { ...profile, contract: "sd2" }, { ...profile, contract: "sd5" },
    { ...inspection, clients: [] }, { ...inspection, contract: "sd4" }, { ...inspection, user: actor },
    ...[null, "sd5", ["sd5"], ["sd3", "sd4"], ["sd5", "sd3"], ["sd3", "sd5", "sd5"],
      ["sd3", "sd4", "sd5", "sd6"]].map(contracts => ({ ...inspection, contracts })),
    { ...planning, extra: "field" }, ...[planning, readiness, inspection].map(offer => ({ ...offer, clients: [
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
  const inspection = { ...planning, connection_ref: crypto.randomUUID(), contract: "sd5", scopes: ["stories:history"] };
  const blocked = { ...inspection, connection_ref: crypto.randomUUID(), state: "blocked", scopes: ["workspace:settings"] };
  const expired = { ...inspection, connection_ref: crypto.randomUUID(), state: "expired", scopes: current.scopes };
  const url = web + path + "?workspace_id=" + workspace;
  const page = { connections: [row, planning, current, narrowed, inspection, blocked, expired], next_cursor: null };
  reply(page);
  expect(await (await list(new NextRequest(url, { headers }))).json()).toEqual(page);
  for (const malformed of [
    { ...row, scopes: current.scopes }, { ...planning, scopes: current.scopes },
    { ...current, scopes: row.scopes }, { ...current, contract: "sd5" },
    { ...row, scopes: inspection.scopes }, { ...planning, scopes: blocked.scopes },
    { ...narrowed, scopes: inspection.scopes }, { ...inspection, contract: "sd6" },
    { ...narrowed, scopes: ["stories:media"] }, { ...inspection, scopes: ["stories:media"] },
    { ...blocked, scopes: [...blocked.scopes, "stories:write"] }, { ...blocked, contracts: ["sd3", "sd5"] },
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

it("relays new reads only under the exact requested scopes and pinned registration", async () => {
  const request = { ...setup, scope: "workspace:settings stories:history" };
  const body = { workspace_id: workspace, request };
  const review = {
    client_id: request.client_id, audience: "mcp", resource: request.resource, redirect_uri: request.redirect_uri,
    connection_ref: crypto.randomUUID(), workspace_ref: "ws_" + "a".repeat(32),
    scopes: ["stories:history", "workspace:settings"], contract: "sd5", pending_until: "2026-01-01T00:00:00Z",
  };
  for (const scope of ["workspace:settings stories:write", "stories:history stories:history",
    "stories:media", "workspace:settings stories:media", "stories:media stories:history stories:media"]) {
    expect((await post("review", { ...body, request: { ...request, scope } })).status).toBe(400);
  }
  expect(upstream).not.toHaveBeenCalled();
  reply(review);
  expect(await (await post("review", body)).json()).toEqual(review);
  const previewBody = { ...body, request: { ...request, scope: request.scope + " stories:media" } };
  const preview = { ...review, scopes: [...review.scopes, "stories:media"].sort() };
  reply(preview);
  expect(await (await post("review", previewBody)).json()).toEqual(preview);
  reply(review);
  expect((await post("review", previewBody)).status).toBe(502);
  for (const malformed of [
    preview,
    { ...review, contract: "sd4" }, { ...review, contracts: ["sd3", "sd5"] },
    { ...review, scopes: ["stories:history"] }, { ...review, scopes: [...review.scopes, "workspace:status"] },
    { ...review, redirect_uri: "http://127.0.0.1:1235/callback" },
  ]) {
    reply(malformed);
    expect((await post("review", body)).status).toBe(502);
  }
  reply({ ...review, scopes: ["workspace:readiness"] });
  expect((await post("review", { ...body, request: { ...request, scope: "workspace:readiness" } })).status).toBe(502);
});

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

it("permits only independently enabled extensions in the ordered management offer", async () => {
  const offer = { ...profile, contract: "sd6" };
  for (const middle of [[], ["sd4"], ["sd5"], ["sd4", "sd5"]]) {
    const allowed = { ...offer, contracts: ["sd3", ...middle, "sd6"] };
    reply(allowed);
    expect(await (await get()).json()).toEqual(allowed);
  }
  for (const contracts of [null, ["sd6"], ["sd3"], ["sd3", "sd6", "sd4"], ["sd3", "sd5", "sd4", "sd6"],
    ["sd3", "sd4", "sd4", "sd6"], ["sd3", "other", "sd6"]]) {
    reply({ ...offer, contracts });
    expect((await get()).status).toBe(502);
  }
});

const selection = { workspace_id: workspace, connection_ref: crypto.randomUUID() };
const change = {
  change_ref: crypto.randomUUID(), operation: "preview_settings", state: "pending", target: "Posting frequency",
  before: "2 per day", after: "1 per day", effects: "New plans use this default.",
  publishing: false, confirmation: "browser", expires_at: "2027-02-01T14:44:59.123456Z",
};
const changePath = web + path + "/changes";
const query = "?" + new URLSearchParams(selection);
const decision = { ...selection, change_ref: change.change_ref, decision: "apply" };
function readChanges(suffix = query, extra = {}) {
  return changes(new NextRequest(changePath + suffix, { headers: { ...headers, ...extra } }));
}
function apply(body = JSON.stringify(decision), extra = {}) {
  return decide(new NextRequest(changePath + "/decision", {
    method: "POST", headers: { ...headers, "content-type": "application/json", origin: web, ...extra }, body,
  }));
}

it("checks current actor, route, selection and exact fields before relaying a review or decision", async () => {
  for (const extra of [{ origin: "https://other.invalid" }, { "sec-fetch-site": "same-site" },
    { cookie: "storydump_workspace=" + crypto.randomUUID() }]) {
    expect((await readChanges(query, extra)).status).toBe(403);
    expect((await apply(undefined, extra)).status).toBe(403);
  }
  expect((await apply(undefined, { origin: "" })).status).toBe(403);
  expect((await apply(undefined, { authorization: "Bearer ignored" })).status).toBe(401);
  expect((await readChanges(query + "&workspace_id=" + workspace)).status).toBe(400);
  expect((await readChanges(query + "&decision=apply")).status).toBe(400);
  expect((await readChanges("?workspace_id=" + workspace)).status).toBe(400);
  for (const altered of [{ change_ref: "bad" }, { decision: "allow" }, { connection_ref: "INVALID" },
    { confirm: true }, { settings: {} }]) {
    expect((await apply(JSON.stringify({ ...decision, ...altered }))).status).toBe(400);
  }
  const duplicateDecision = '{"decision":"decline",' + JSON.stringify(decision).slice(1);
  expect((await apply(duplicateDecision)).status).toBe(400);
  expect(upstream).not.toHaveBeenCalled();
  upstream.mockResolvedValueOnce(Response.json({ user: { id: crypto.randomUUID() } }));
  expect((await apply()).status).toBe(401);
  expect(upstream).toHaveBeenCalledTimes(1);
});

it("returns only a bounded private list and the exact decision's terminal receipt", async () => {
  reply({ changes: [change] });
  const response = await readChanges();
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  expect(await response.json()).toEqual({ changes: [change] });
  expect(upstream.mock.calls[1][0]).toBe(base + "/owner-connections/changes" + query);
  for (const state of ["verified", "declined", "expired", "stale", "refused"]) {
    reply({ ...change, state });
    const body = JSON.stringify({ ...decision, decision: state === "declined" ? "decline" : "apply" });
    expect(await (await apply(body)).json()).toEqual({ ...change, state });
    expect(upstream.mock.calls.at(-1)?.[0]).toBe(base + "/owner-connections/changes/decision");
    expect(upstream.mock.calls.at(-1)?.[1]).toMatchObject({ method: "POST", body });
  }
  for (const malformed of [change, { ...change, state: "verified", change_ref: crypto.randomUUID() }]) {
    reply(malformed);
    expect((await apply()).status).toBe(502);
  }
  for (const changes of [
    [change, change], Array.from({ length: 21 }, () => ({ ...change, change_ref: crypto.randomUUID() })),
    ...[{ operation: "anything" }, { state: "success" }, { publishing: 1 }, { confirmation: "unknown" },
      { expires_at: "2027-02-31T00:00:00Z" }, { target: "x".repeat(113) }, { before: "x".repeat(201) },
      { after: "x".repeat(201) }, { effects: "x".repeat(501) }, { target: "Title\u202e" },
      { private: "omitted" }].map(field => [{ ...change, ...field }]),
  ]) {
    reply({ changes });
    expect(await (await readChanges()).json()).toEqual({ error: "malformed_response" });
  }
});

it("binds exact request history to the workspace, connection and one opaque reference", async () => {
  const exact = query + "&change_ref=" + change.change_ref;
  for (const malformed of [query + "&change_ref=", query + "&change_ref=bad", exact + "&extra=1",
    exact + "&change_ref=" + change.change_ref, "?workspace_id=" + workspace + "&change_ref=" + change.change_ref]) {
    expect((await readChanges(malformed)).status).toBe(400);
  }
  expect((await readChanges(exact, { cookie: "storydump_workspace=" + crypto.randomUUID() })).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
  for (const changes of [[], [change]]) {
    reply({ changes });
    const response = await readChanges(exact);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.json()).toEqual({ changes });
    expect(upstream.mock.calls.at(-1)?.[0]).toBe(base + "/owner-connections/changes" + exact);
  }
  const other = { ...change, change_ref: crypto.randomUUID() };
  for (const changes of [[other], [change, other], [change, change]]) {
    reply({ changes });
    const response = await readChanges(exact);
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: "malformed_response" });
  }
});

const photo = {
  change_ref: change.change_ref, review_code: "a".repeat(64),
  image: { type: "image", mimeType: "image/jpeg", data: "/9j/2Q==" },
};
const photoRequest = { ...selection, change_ref: change.change_ref };
function readPhoto(body: unknown = photoRequest, extra = {}) {
  return proposedImage(new NextRequest(changePath + "/image", {
    method: "POST", headers: { ...headers, "content-type": "application/json", origin: web, ...extra }, body: JSON.stringify(body),
  }));
}

it("relays a private image only to the selected actor and workspace for the exact pending review", async () => {
  for (const extra of [{ cookie: "storydump_workspace=" + crypto.randomUUID() }, { origin: "https://other.invalid" }]) {
    expect((await readPhoto(undefined, extra)).status).toBe(403);
  }
  expect((await readPhoto(undefined, { authorization: "Bearer ignored" })).status).toBe(401);
  expect((await readPhoto(decision)).status).toBe(400);
  expect(upstream).not.toHaveBeenCalled();
  reply(photo);
  const response = await readPhoto();
  expect(upstream.mock.calls.at(-1)?.[0]).toBe(base + "/owner-connections/changes/image");
  expect(upstream.mock.calls.at(-1)?.[1]).toMatchObject({ method: "POST", body: JSON.stringify(photoRequest) });
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  expect(await response.json()).toEqual(photo);
  for (const wrong of [
    { ...photo, change_ref: crypto.randomUUID() }, { ...photo, review_code: "bad" },
    { ...photo, image: { ...photo.image, mimeType: "image/svg+xml" } },
    { ...photo, image: { ...photo.image, data: "AAAA" } },
    { ...photo, image: { ...photo.image, url: "https://other.invalid" } },
    { ...photo, caption: "untrusted" },
  ]) {
    reply(wrong);
    expect((await readPhoto()).status).toBe(502);
  }
  // Oversized but otherwise valid JSON must fail even without a Content-Length.
  upstream.mockResolvedValueOnce(Response.json({ user: { id: actor } }))
    .mockResolvedValueOnce(new Response(JSON.stringify(photo) + " ".repeat(3 * 1024 * 1024)));
  expect((await readPhoto()).status).toBe(502);
});

it("accepts an review code only on apply and a signed-in outcome link only on a queued publication", async () => {
  const publishing = { ...change, operation: "preview_publish", publishing: true };
  const queued = { ...publishing, state: "queued", review_url: web + "/dashboard/story-review#" + "e".repeat(64) };
  const applyPhoto = JSON.stringify({ ...decision, review_code: photo.review_code });
  expect((await apply(JSON.stringify({ ...decision, review_code: "bad" }))).status).toBe(400);
  expect((await apply(JSON.stringify({ ...decision, decision: "decline", review_code: photo.review_code }))).status).toBe(400);
  expect(upstream).not.toHaveBeenCalled();
  reply(queued);
  expect(await (await apply(applyPhoto)).json()).toEqual(queued);
  expect(upstream.mock.calls.at(-1)?.[1]?.body).toBe(applyPhoto);
  reply(queued);
  expect((await apply()).status).toBe(502);
  for (const wrong of [
    { ...queued, review_url: "https://other.invalid" }, { ...queued, state: "pending" },
    { ...queued, operation: "preview_settings" }, { ...publishing, state: "queued" },
    { ...publishing, state: "verified" }, { ...publishing, publishing: false },
  ]) {
    reply({ changes: [wrong] });
    expect((await readChanges()).status).toBe(502);
  }
});

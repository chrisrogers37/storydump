import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TARGET_API_URL } from "@/lib/target-api";
import { GET } from "./route";

const actor = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const workspace = "11111111-1111-4111-8111-111111111111";
const session = { token: "session-fixture" };
vi.mock("@/lib/session", () => ({
  getSessionToken: async () => session.token,
  resolveSessionToken: async () => ({ userId: actor }),
}));

const row = {
  connection_ref: crypto.randomUUID(), workspace_ref: "ws_" + "a".repeat(32),
  client_id: "synthetic", audience: "mcp", resource: "https://issuer.invalid/mcp",
  scopes: ["workspace:status"], state: "verified", access_until: "2026-10-01T12:00:00Z",
  first_read_at: "2026-10-01T10:00:00.000001+00:00", last_read_at: "2026-10-01T11:00:00Z",
  expires_at: "2026-10-30T12:00:00Z",
};
const empty = { connections: [], next_cursor: null };
const upstream = vi.fn<typeof fetch>();

function get(query = "workspace_id=" + workspace, user = actor) {
  return GET(new NextRequest("https://web.invalid/api/me/owner-connections?" + query, {
    headers: { "X-Owner-Actor": user },
  }));
}

beforeEach(() => {
  session.token = "session-fixture";
  vi.stubGlobal("fetch", upstream.mockReset());
});
afterEach(() => { vi.unstubAllGlobals(); });

it("forwards exactly one workspace with a canonical cursor and distinguishes an empty page", async () => {
  const connections = Array.from({ length: 20 }, () => ({ ...row, connection_ref: crypto.randomUUID() }));
  const page = { connections, next_cursor: connections[19].connection_ref };
  upstream.mockResolvedValueOnce(Response.json(page)).mockResolvedValueOnce(Response.json(empty));
  const first = await get();
  expect(first.headers.get("cache-control")).toBe("private, no-store");
  expect(await first.json()).toEqual(page);
  const query = `workspace_id=${workspace}&cursor=${page.next_cursor}`;
  expect(await (await get(query)).json()).toEqual(empty);
  expect(upstream.mock.calls[1][0]).toBe(`${TARGET_API_URL}/api/v1/me/owner-connections?${query}`);
});

it("rejects absent sessions, switched actors, ambiguous selectors and extra routing fields", async () => {
  for (const q of ["", "workspace_id=no", "workspace_id=" + workspace + "&cursor=no",
    `workspace_id=${workspace}&workspace_id=${actor}`, `workspace_id=${workspace}&url=elsewhere`]) {
    expect((await get(q)).status).toBe(400);
  }
  expect((await get(undefined, workspace)).status).toBe(401);
  session.token = "";
  expect((await get()).status).toBe(401);
  expect(upstream).not.toHaveBeenCalled();
});

it("fails closed for unexpected fields, inconsistent states, unsafe resources or malformed pages", async () => {
  for (const data of [
    { ...empty, next_cursor: workspace }, { ...empty, details: "private" },
    { ...empty, connections: Array(21).fill(row) },
    ...[{ access_token: "private" }, { first_read_at: null }, { last_read_at: "no" },
      { state: "unknown" }, { resource: "https://issuer.invalid/owner" },
      { scopes: ["publish"] }].map(edit => ({ ...empty, connections: [{ ...row, ...edit }] })),
  ]) {
    upstream.mockResolvedValueOnce(Response.json(data));
    const response = await get();
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: "malformed_response" });
  }
});

it("never substitutes an empty list for a refusal or outage", async () => {
  upstream.mockResolvedValueOnce(Response.json({ reason: "private" }, { status: 404 }))
    .mockRejectedValueOnce(new Error("private"));
  for (const status of [404, 503]) {
    const response = await get();
    expect(response.status).toBe(status);
    expect(await response.json()).toEqual({ error: `http_${status}` });
  }
});

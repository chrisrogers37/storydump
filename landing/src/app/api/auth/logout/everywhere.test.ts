/**
 * Sign out of all devices: `?everywhere=1` on the BFF's sign-out reaches the
 * API as `POST /auth/signout?everywhere=true`, and nothing else does.
 *
 * The plain sign-out must stay the plain one — a route that sent `everywhere`
 * on every call would sign a person out of their phone each time they signed
 * out of a shared laptop. And the local half is unchanged either way: both
 * cookies go and the browser lands on `/login`.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const state: { token: string | null; apiOk: boolean; data: unknown } = {
  token: "tok-test",
  apiOk: true,
  data: null,
};
const captured: Array<{ path: string; init?: Record<string, unknown> }> = [];

vi.mock("@/lib/session", () => ({
  SESSION_COOKIE: "__Host-sd_session",
  WORKSPACE_COOKIE: "storydump_workspace",
  getSessionToken: async () => state.token,
}));

vi.mock("@/lib/target-api", () => ({
  targetFetch: async (
    path: string,
    _token: string | null,
    init?: Record<string, unknown>,
  ) => {
    captured.push({ path, init });
    return state.apiOk
      ? { ok: true, data: state.data }
      : { ok: false, status: 503, error: "target_router_unreachable" };
  },
}));

const { POST } = await import("./route");

function post(
  query = "",
  headers: Record<string, string> = {},
  origin = "https://storydump.app",
) {
  return new NextRequest(`${origin}/api/auth/logout${query}`, {
    method: "POST",
    headers,
  });
}

beforeEach(() => {
  state.token = "tok-test";
  state.apiOk = true;
  state.data = { signed_out: true, revoked: 2, revoked_tokens: 3 };
  captured.length = 0;
});

describe("sign out of all devices", () => {
  it("asks the API to revoke every session when everywhere=1", async () => {
    const response = await POST(post("?everywhere=1", { accept: "application/json" }));
    expect(captured).toEqual([
      { path: "/signout?everywhere=true", init: { method: "POST", plane: "auth", expectedStatus: 200 } },
    ]);
    expect(response.status).toBe(200);
    expect(response.headers.get("location")).toBeNull();
    expect(await response.json()).toEqual({ revoked: 2, revoked_tokens: 3 });
    expect(response.headers.getSetCookie().join(" ")).toMatch(/sd_session=;/);
    expect(response.headers.get("cache-control")).toContain("no-store");
  });

  it("reports zero tokens separately from zero sessions", async () => {
    state.data = { signed_out: true, revoked: 1, revoked_tokens: 0 };
    const response = await POST(post("?everywhere=1", { accept: "application/json" }));
    expect(await response.json()).toEqual({ revoked: 1, revoked_tokens: 0 });
  });

  it("preserves a prior API's session count without inventing a token count", async () => {
    state.data = { signed_out: true, revoked: 2 };
    const response = await POST(post("?everywhere=1", { accept: "application/json" }));
    expect(await response.json()).toEqual({ revoked: 2, revoked_tokens: null });
    expect(response.headers.get("cache-control")).toContain("no-store");
  });

  it("never places counts or a success claim in an older button's redirect", async () => {
    const response = await POST(post("?everywhere=1"));
    expect(response.headers.get("location")).toBe("https://storydump.app/login?signout=incomplete");
  });

  it.each([
    null, {}, { signed_out: true, revoked: 2, revoked_tokens: null },
    { signed_out: false, revoked: 2, revoked_tokens: 1 },
    { signed_out: true, revoked: 0, revoked_tokens: 1 },
    { signed_out: true, revoked: true, revoked_tokens: 1 },
    { signed_out: true, revoked: -1, revoked_tokens: 0 },
    { signed_out: true, revoked: 1, revoked_tokens: "2" },
    { signed_out: true, revoked: 1, revoked_tokens: 0.5 },
    { signed_out: true, revoked: 1, revoked_tokens: -1 },
    { signed_out: true, revoked: 1, revoked_tokens: Number.MAX_SAFE_INTEGER + 1 },
  ])("treats a malformed receipt as incomplete (%j)", async (data) => {
    state.data = data;
    const response = await POST(post("?everywhere=1"));
    expect(response.headers.get("location")).toBe("https://storydump.app/login?signout=incomplete");
  });

  it("says so when the API could not sign the other devices out", async () => {
    state.apiOk = false;
    const response = await POST(post("?everywhere=1"));
    expect(response.headers.get("location")).toBe(
      "https://storydump.app/login?signout=incomplete",
    );
    // This browser is still signed out: the local half always happens.
    expect(response.headers.getSetCookie().join("\n")).toMatch(/sd_session=;/);
  });

  it("says a plain sign-out was not confirmed when the API fails", async () => {
    state.apiOk = false;
    const response = await POST(post());
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(
      "https://storydump.app/login?signout=unconfirmed",
    );
    expect(response.headers.getSetCookie().join("\n")).toMatch(/sd_session=;/);
  });

  it("lands a plain sign-out on /login when it worked", async () => {
    const response = await POST(post());
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("https://storydump.app/login");
  });

  it.each([undefined, 0])("says nothing else was signed out when this session was already dead", async (count) => {
    state.data = { signed_out: true, revoked: 0, revoked_tokens: count };
    const response = await POST(post("?everywhere=1"));
    expect(response.headers.get("location")).toBe(
      "https://storydump.app/login?signout=stale",
    );
  });

  it("revokes only this session without it", async () => {
    await POST(post());
    expect(captured.map((c) => c.path)).toEqual(["/signout"]);
  });

  it("does not read any other value as everywhere", async () => {
    await POST(post("?everywhere=true"));
    await POST(post("?everywhere=0"));
    expect(captured.map((c) => c.path)).toEqual(["/signout", "/signout"]);
  });

  it("clears both cookies either way", async () => {
    const response = await POST(post("?everywhere=1"));
    const cleared = response.headers.getSetCookie().join("\n");
    expect(cleared).toMatch(/sd_session=;/);
    expect(cleared).toMatch(/storydump_workspace=;/);
  });

  it("still calls nothing when there is no session, and says so", async () => {
    state.token = null;
    const everywhere = await POST(post("?everywhere=1"));
    const plain = await POST(post());
    expect(captured).toEqual([]);
    expect(everywhere.headers.get("location")).toBe(
      "https://storydump.app/login?signout=stale",
    );
    expect(plain.headers.get("location")).toBe("https://storydump.app/login");
  });

  it("expires the host-prefixed credential on the web host only", async () => {
    const response = await POST(post("", {}, "https://www.storydump.app"));
    const cookie = response.headers.getSetCookie().find(line => line.startsWith("__Host-sd_session="));
    expect(cookie).toMatch(/Max-Age=0/);
    expect(cookie).toMatch(/Path=\//);
    expect(cookie).toMatch(/Secure/);
    expect(cookie).not.toMatch(/Domain=/);
  });

  it("refuses a cross-site post before it revokes anything", async () => {
    const response = await POST(post("?everywhere=1", { "sec-fetch-site": "same-site" }));
    expect(response.status).toBe(403);
    expect(captured).toEqual([]);
  });
});

import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function configure(base: string) {
  vi.stubEnv("TARGET_API_URL", base);
  vi.resetModules();
  return {
    ...await import("./target-api"),
    ...await import("./browser-auth"),
  };
}

describe("API transport shared by SSR and browser auth", () => {
  it.each([
    "http://api.example.test", "file:///tmp/api", "https://name:pass@api.example.test",
    "https://api.example.test?base=yes", "https://api.example.test/#base", "invalid",
  ])("refuses an unsafe or malformed configured API before any call", async base => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const log = vi.spyOn(console, "warn").mockImplementation(() => {});
    const api = await configure(base);
    expect(await api.targetFetch("/me", "session")).toEqual({
      ok: false, status: 503, error: "target_router_unreachable",
    });
    expect((await api.targetFetchBytes("/thumbnail", "session")).status).toBe(503);
    const browser = new NextRequest("https://app.example.test/auth/google-drive/callback", {
      headers: { Cookie: api.SESSION_COOKIE + "=session" },
    });
    const relay = await api.relayBrowserAuth(browser, "/auth/google-drive/callback");
    expect(relay.headers.get("location")).toBe("/auth/error?reason=unavailable&flow=drive");
    expect(fetch).not.toHaveBeenCalled();
    expect(log.mock.calls).toEqual([["Browser auth relay unavailable", {
      path: "/auth/google-drive/callback", reason: "api_url", status: undefined,
    }]]);
  });

  it("requires HTTPS on Vercel and preserves a configured path prefix", async () => {
    vi.stubEnv("VERCEL", "1");
    const fetch = vi.fn(() => new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    let api = await configure("http://localhost:8000");
    expect((await api.targetFetch("/me", "session")).ok).toBe(false);
    expect(fetch).not.toHaveBeenCalled();

    api = await configure("https://api.example.test/base/");
    expect((await api.targetFetch("/me", "session", {
      headers: { Host: "other.example.test", Cookie: "unrelated=x", Authorization: "Bearer unrelated" },
    })).ok).toBe(true);
    const outgoing = new Headers(vi.mocked(globalThis.fetch).mock.calls[0][1]?.headers);
    expect(outgoing.get("host")).toBeNull();
    expect(outgoing.get("cookie")).toBeNull();
    expect(outgoing.get("authorization")).toBe("Bearer session");
    expect(fetch).toHaveBeenCalledWith("https://api.example.test/base/api/v1/me", expect.objectContaining({
      cache: "no-store", credentials: "omit", redirect: "manual",
    }));
  });

  it("requires a route under the selected plane", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const api = await configure("https://api.example.test");
    for (const path of ["https://elsewhere.example.test/me", "//elsewhere.example.test", "/../public/waitlist"]) {
      expect((await api.targetFetch(path, "session")).ok).toBe(false);
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("never follows a resource redirect, even when the caller requests it", async () => {
    let sameOriginVisits = 0;
    let otherOriginVisits = 0;
    const other = createServer((_req, res) => { otherOriginVisits++; res.end(); });
    const api = createServer((req, res) => {
      if (req.url === "/destination") sameOriginVisits++;
      const destination = req.url === "/api/v1/me" ? "/destination" :
        `http://127.0.0.1:${(other.address() as AddressInfo).port}/destination`;
      if (req.url?.startsWith("/api/v1/")) res.writeHead(307, { Location: destination });
      res.end();
    });
    const listen = (server: typeof api) =>
      new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
    await Promise.all([listen(other), listen(api)]);
    try {
      vi.stubEnv("VERCEL", "");
      const client = await configure(`http://127.0.0.1:${(api.address() as AddressInfo).port}`);
      const json = await client.targetFetch("/me", "synthetic", { redirect: "follow" });
      expect(json).toEqual({ ok: false, status: 307, error: "http_307" });
      const bytes = await client.targetFetchBytes("/thumbnail", "synthetic");
      expect(bytes.status).toBe(307);
      await bytes.body?.cancel();
      expect(sameOriginVisits).toBe(0);
      expect(otherOriginVisits).toBe(0);
    } finally {
      await Promise.all([api, other].map(server => {
        server.closeAllConnections();
        return new Promise<void>(resolve => server.close(() => resolve()));
      }));
    }
  });
});

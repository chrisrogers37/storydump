import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { readFileSync } from "node:fs";
import { NextRequest } from "next/server";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const origin = "https://app.example.test";
// Use the actual API cookie names on the HTTP peer. A spelling drift on either tier breaks the handoff.
const apiAuth = readFileSync(new URL("../../../src/api/routes/auth.py", import.meta.url), "utf8");
const principal = readFileSync(new URL("../../../src/api/principal.py", import.meta.url), "utf8");
function apiCookie(source: string, name: string) {
  const value = new RegExp(`^${name} = "(__Host-[A-Za-z0-9_-]+)"$`, "m").exec(source)?.[1];
  if (!value) throw new Error(`Missing host-prefixed API cookie ${name}`);
  return value;
}
const session = apiCookie(principal, "COOKIE");
const nonce = apiCookie(apiAuth, "NONCE_COOKIE");
const claim = apiCookie(apiAuth, "CLAIM_COOKIE");
const mailbox = apiCookie(apiAuth, "MAILBOX_COOKIE");
const invite = apiCookie(apiAuth, "INVITE_MARKER_COOKIE");
const cookies = `${session}=session; ${nonce}=nonce; ${claim}=claim; ${invite}=secret-invite; ${mailbox}=proof==; sd_session=old; other=x`;
const google = `https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=${encodeURIComponent(origin + "/auth/google/callback")}`;

let respond: (res: ServerResponse) => void;
const incoming: { url?: string; headers: IncomingMessage["headers"]; body: string }[] = [];
const api = createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  incoming.push({ url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString() });
  respond(res);
});

function upstream(location: string, set: string[] = [], status = 302) {
  respond = res => {
    res.writeHead(status, { Location: location, "Set-Cookie": set, "X-Unrelated": "omit" });
    res.end();
  };
}

function setCookie(name: string, value: string, age = 600) {
  return `${name}=${value}; Path=/; Max-Age=${age}; Secure; HttpOnly; SameSite=Lax`;
}

function get(path: string) {
  return new NextRequest(origin + path, {
    headers: { Cookie: cookies, Authorization: "Bearer unrelated", "X-Forwarded-For": "192.0.2.10" },
  });
}

function post(path: string, body: string, from = origin) {
  return new NextRequest(origin + path, {
    method: "POST", headers: { Origin: from, Cookie: cookies, "Content-Type": "application/x-www-form-urlencoded" }, body,
  });
}

beforeAll(async () => {
  await new Promise<void>(resolve => api.listen(0, "127.0.0.1", resolve));
  vi.resetModules();
});
beforeEach(() => {
  incoming.length = 0;
  vi.stubEnv("TARGET_API_URL", `http://127.0.0.1:${(api.address() as AddressInfo).port}`);
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
  vi.resetModules();
});
afterAll(async () => {
  api.closeAllConnections();
  await new Promise<void>(resolve => api.close(() => resolve()));
});

describe("browser auth route handlers over HTTP", () => {
  it("starts sign-in with no browser credential and returns the provider redirect untouched", async () => {
    const { GET } = await import("../app/auth/google/route");
    upstream(google, [setCookie(nonce, "new"), setCookie("unrelated", "a")]);
    const response = await GET(get("/auth/google?verify=mailbox&extra=ignored"));
    expect(incoming).toHaveLength(1);
    expect(incoming[0].url).toBe("/auth/google?verify=mailbox");
    for (const header of ["authorization", "cookie", "x-forwarded-for"]) expect(incoming[0].headers[header]).toBeUndefined();
    expect(response.headers.get("location")).toBe(google);
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(response.headers.get("cache-control")).toContain("no-store");
    expect(response.headers.get("x-unrelated")).toBeNull();
    expect(response.headers.getSetCookie()).toHaveLength(1);
    expect(response.headers.getSetCookie()[0]).not.toMatch(/Domain=/i);
  });

  it("carries one fixed word for the way back to the API tokens tab, and nothing else", async () => {
    const { GET } = await import("../app/auth/google/route");
    upstream(google, [setCookie(nonce, "new")]);
    for (const [asked, sent] of [
      ["?to=api-tokens", "?to=api-tokens"],
      ["?to=api-tokens&extra=ignored", "?to=api-tokens"],
      ["?to=%2Fdashboard%2Fsettings", ""],
      ["?to=https%3A%2F%2Felsewhere.example.test", ""],
      ["?to=", ""],
    ]) {
      await GET(get("/auth/google" + asked));
      expect(incoming.at(-1)?.url, asked).toBe("/auth/google" + sent);
    }
  });

  it("lands a sign-in on the API tokens tab only together with its session", async () => {
    const { resolveSettingsDestination } = await import("./dashboard-links");
    const { GET } = await import("../app/auth/google/callback/route");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    // The API's own spelling of where the word leads.
    const path = /^API_TOKENS_LANDING = "(\/[^"]+)"$/m.exec(apiAuth)?.[1] ?? "missing in auth.py";
    const search = Object.fromEntries(new URL(path, origin).searchParams);
    expect(resolveSettingsDestination(search)).toMatchObject({ kind: "legacy", tab: "tokens" });
    upstream(origin + path, [setCookie(session, "new")]);
    const done = await GET(get("/auth/google/callback?code=c&state=s"));
    expect(done.headers.get("location")).toBe(path);
    expect(done.headers.getSetCookie()).toEqual([expect.stringContaining(`${session}=new;`)]);
    upstream(origin + path, []);
    const without = await GET(get("/auth/google/callback?code=c&state=s"));
    expect(without.headers.get("location")).toBe("/auth/error?reason=unavailable");
  });

  it("rejects an automatic HEAD probe before the callback reaches the API", async () => {
    const { GET } = await import("../app/auth/google/callback/route");
    const response = await GET(new NextRequest(origin + "/auth/google/callback", { method: "HEAD" }));
    expect(response.status).toBe(405);
    expect(response.headers.get("allow")).toBe("GET");
    expect(incoming).toEqual([]);
  });

  it("forwards the claim field alone and refuses foreign-origin or oversize forms before dispatch", async () => {
    const { POST } = await import("../app/auth/google/claim/route");
    upstream(google, [setCookie(nonce, "new"), setCookie(claim, "claim")], 303);
    const path = "/auth/google/claim";
    expect((await POST(post(path, "claim=hello&unknown=x"))).status).toBe(303);
    expect(incoming[0].body).toBe("claim=hello");
    expect(incoming[0].headers.cookie).toBeUndefined();
    expect(incoming[0].headers.origin).toBe(origin);
    expect((await POST(post(path, "claim=test", "https://other.example.test"))).status).toBe(403);
    const invalid = await POST(post(path, "claim=" + "x".repeat(4091)));
    expect(invalid.headers.get("location")).toBe("/login?error=claim_refused");
    expect(incoming).toHaveLength(1);
  });

  it("passes only sign-in cookies and an invite marker, then carries a padded mailbox proof through the form", async () => {
    const callback = await import("../app/auth/google/callback/route");
    upstream(origin + "/login/mailbox", [setCookie(mailbox, '"proof=="'), setCookie(claim, '""', 0)]);
    const start = await callback.GET(get("/auth/google/callback?state=s&code=c&unrelated=x"));
    expect(incoming[0].url).toBe("/auth/google/callback?code=c&state=s");
    expect(incoming[0].headers.cookie).toBe(`${nonce}=nonce; ${claim}=claim; ${invite}=1`);
    expect(start.headers.getSetCookie().join("\n")).toContain(`${mailbox}=proof==;`);
    expect(start.headers.getSetCookie().join("\n")).toContain(`${claim}=; Max-Age=0;`);
    const verify = await import("../app/auth/google/mailbox/route");
    upstream(origin + "/welcome", [setCookie(session, "new")]);
    const done = await verify.POST(post("/auth/google/mailbox", "code=12345678"));
    expect(incoming[1].headers.cookie).toBe(`${mailbox}=proof==`);
    expect(incoming[1].body).toBe("code=12345678");
    expect(done.headers.get("location")).toBe("/welcome");
    expect(done.headers.getSetCookie()).toEqual([expect.stringContaining(`${session}=new;`)]);
  });

  it("passes only the session to each connect presenter, without forwarding response cookies", async () => {
    const drive = await import("../app/auth/google-drive/callback/route");
    const instagram = await import("../app/auth/instagram-login/callback/route");
    upstream(origin + "/dashboard/settings?connected=ok", [setCookie(session, "unexpected")]);
    for (const route of [drive, instagram]) {
      const response = await route.GET(get("/ignored?code=c&state=s"));
      expect(incoming.at(-1)?.headers.cookie).toBe(`${session}=session`);
      expect(response.headers.get("location")).toBe("/dashboard/settings?connected=ok");
      expect(response.headers.getSetCookie()).toEqual([]);
    }
  });

  it("keeps form referrers to the origin and accepts same-origin forms without Fetch Metadata", async () => {
    const config = (await import("../../next.config")).default;
    const rules = await config.headers!();
    for (const page of ["/claim/:path*", "/login/mailbox"]) {
      const rule = rules.find(r => r.source === page);
      expect(rule?.headers).toContainEqual({ key: "Referrer-Policy", value: "strict-origin" });
      expect(rule?.headers).toContainEqual({ key: "Cache-Control", value: "private, no-store" });
    }
    const { POST: claimStart } = await import("../app/auth/google/claim/route");
    const { POST: verify } = await import("../app/auth/google/mailbox/route");
    upstream(google, [setCookie(nonce, "new"), setCookie(claim, "claim")], 303);
    expect((await claimStart(post("/auth/google/claim", "claim=hello"))).status).toBe(303);
    upstream(origin + "/welcome", [setCookie(session, "new")]);
    expect((await verify(post("/auth/google/mailbox", "code=12345678"))).headers.get("location")).toBe("/welcome");
    expect((await verify(post("/auth/google/mailbox", "code=12345678", "null"))).status).toBe(403);
    expect(incoming).toHaveLength(2);
  });

  it.each(["vercel", "custom proxy"])("requires trusted visitor attribution in production on %s", async host => {
    const log = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.stubEnv("TARGET_API_URL", "https://api.example.test");
    vi.resetModules();
    const { GET } = await import("../app/auth/google/route");
    const path = "/auth/google";
    if (host === "vercel") {
      vi.stubEnv("VERCEL", "1");
      vi.stubEnv("VERCEL_ENV", "production");
    } else {
      vi.stubEnv("AUTH_RELAY_TRUST_REAL_IP", "1");
    }
    vi.stubEnv("AUTH_RELAY_SECRET", undefined);
    await GET(get(path));
    expect(log.mock.lastCall).toEqual(["Browser auth relay unavailable", { path, reason: "relay_configuration", status: undefined }]);
    vi.stubEnv("AUTH_RELAY_SECRET", "local-fixture");
    await GET(get(path));
    expect(log.mock.lastCall).toEqual(["Browser auth relay unavailable", { path, reason: "visitor_address", status: undefined }]);
    expect(incoming).toHaveLength(0);
    // Hosted upstreams require HTTPS. Use a mock for transport in this test.
    const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 503 }));
    vi.stubGlobal("fetch", fetch);
    try {
      const req = get(path);
      req.headers.set("x-real-ip", "192.0.2.10");
      await GET(req);
      const headers = new Headers(fetch.mock.calls[0][1].headers);
      expect(headers.get("x-auth-visitor-ip")).toBe("192.0.2.10");
      expect(headers.get("x-auth-relay-secret")).toBe(process.env.AUTH_RELAY_SECRET);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("lets a preview use its development API without asserting a visitor identity", async () => {
    vi.stubEnv("VERCEL", "1");
    vi.stubEnv("VERCEL_ENV", "preview");
    vi.stubEnv("AUTH_RELAY_SECRET", undefined);
    vi.stubEnv("TARGET_API_URL", "https://api.example.test");
    const { GET } = await import("../app/auth/google/route");
    const upstream = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, {
      status: 302, headers: { Location: "/login" },
    }));
    expect((await GET(get("/auth/google"))).headers.get("location")).toBe("/login");
    const sent = new Headers(upstream.mock.calls[0][1]?.headers);
    expect(sent.has("x-auth-relay-secret")).toBe(false);
    expect(sent.has("x-auth-visitor-ip")).toBe(false);
  });

  it("gives rate-limited visitors the right return path for each flow", async () => {
    const { resolveContent, resolveFlow } = await import("../app/auth/error/content");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    upstream("", [], 429);
    for (const [route, path, expectedFlow] of [
      [await import("../app/auth/google/route"), "/auth/google", "signin"],
      [await import("../app/auth/google-drive/callback/route"), "/auth/google-drive/callback", "drive"],
      [await import("../app/auth/instagram-login/callback/route"), "/auth/instagram-login/callback", "instagram"],
    ] as const) {
      const response = await route.GET(get(path));
      const params = new URL(response.headers.get("location")!, origin).searchParams;
      const flow = resolveFlow(params.get("flow") ?? undefined);
      expect(flow).toBe(expectedFlow);
      const content = resolveContent(flow, params.get("reason") ?? undefined);
      expect(content.body).toMatch(/wait/i);
      expect(content.href).toBe(flow === "signin" ? "/login" : `/dashboard/settings?task=${flow}`);
    }
  });

  it.each([
    ["/auth/google-drive/callback", "drive", "Google Drive"],
    ["/auth/instagram-login/callback", "instagram", "Instagram"],
  ] as const)("keeps a lost %s callback reply neutral and sends the reader to saved status", async (path, flow, label) => {
    const { resolveContent, resolveFlow } = await import("../app/auth/error/content");
    const route = flow === "drive"
      ? await import("../app/auth/google-drive/callback/route")
      : await import("../app/auth/instagram-login/callback/route");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    respond = res => res.destroy();
    const reply = await route.GET(get(path + "?code=synthetic&state=synthetic"));
    expect(incoming).toHaveLength(1);
    const redirect = new URL(reply.headers.get("location")!, origin);
    expect(redirect.pathname).toBe("/auth/error");
    expect(redirect.searchParams.get("reason")).toBe("unavailable");
    expect(redirect.searchParams.get("flow")).toBe(flow);
    const content = resolveContent(resolveFlow(redirect.searchParams.get("flow")!),
      redirect.searchParams.get("reason")!);
    expect(content.heading).toBe(`We couldn’t confirm the ${label} connection result.`);
    expect(content.body).toContain(`Check the saved ${label} status`);
    expect(content.href).toBe(`/dashboard/settings?task=${flow}`);
    expect(content).not.toBe(resolveContent(flow, "denied"));
  });

  it("sends a sign-in whose answer went missing to the page that says so, at each of its steps", async () => {
    const start = await import("../app/auth/google/route");
    const claimStart = await import("../app/auth/google/claim/route");
    const callback = await import("../app/auth/google/callback/route");
    const code = await import("../app/auth/google/mailbox/route");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    respond = res => res.destroy();
    const replies = [
      await start.GET(get("/auth/google")),
      await claimStart.POST(post("/auth/google/claim", "claim=hello")),
      await callback.GET(get("/auth/google/callback?code=c&state=s")),
      await code.POST(post("/auth/google/mailbox", "code=12345678")),
    ];
    expect(incoming).toHaveLength(replies.length);
    for (const reply of replies) {
      expect(reply.headers.get("location")).toBe("/auth/error?reason=unavailable");
    }
  });

  it("logs only the fixed route, category and status for upstream failures", async () => {
    const path = "/auth/google/callback";
    const { GET } = await import("../app/auth/google/callback/route");
    const log = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      for (const [status, location, reason] of [
        [429, origin + "/welcome", "upstream_status"],
        [302, "https://untrusted.example.test/?state=private", "redirect"],
        [302, origin + "/welcome", "required_cookie"],
      ] as const) {
        upstream(location, [], status);
        await GET(get(path + "?code=private&state=private"));
        expect(log.mock.lastCall).toEqual(["Browser auth relay unavailable", { path, reason, status }]);
      }
      respond = res => res.destroy();
      await GET(get(path));
      expect(log.mock.lastCall).toEqual(["Browser auth relay unavailable", { path, reason: "transport", status: undefined }]);
    } finally {
      log.mockRestore();
    }
  });

  it("keeps malformed, foreign, and legacy upstream responses on the web error page", async () => {
    const { GET } = await import("../app/auth/google/callback/route");
    for (const [location, set] of [
      ["https://api.example.test/welcome", []],
      [origin + "/login/mailbox?error=unavailable", []],
      [origin + "/welcome", [setCookie("sd_session", "old")]],
      [origin + "/welcome", [setCookie(session, "old") + "; Domain=example.test"]],
    ] as [string, string[]][]) {
      upstream(location, set);
      const response = await GET(get("/auth/google/callback?code=c&state=s"));
      expect(response.headers.get("location")).toBe("/auth/error?reason=unavailable");
      expect(response.headers.getSetCookie()).toEqual([]);
    }
  });
});

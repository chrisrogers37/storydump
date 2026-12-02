import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { readFileSync } from "node:fs";
import { NextRequest } from "next/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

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
  vi.stubEnv("TARGET_API_URL", `http://127.0.0.1:${(api.address() as AddressInfo).port}`);
  vi.resetModules();
});
beforeEach(() => { incoming.length = 0; });
afterAll(async () => {
  vi.unstubAllEnvs();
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

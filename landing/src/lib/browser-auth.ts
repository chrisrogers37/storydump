import type { NextRequest } from "next/server";
import { targetApiUrl, targetFetchPolicy } from "./target-api-url";

export const SESSION_COOKIE = "__Host-sd_session";
export const INVITE_COOKIE = "__Host-storydump_invite";
const NONCE = "__Host-sd_oauth_nonce";
const CLAIM = "__Host-sd_claim";
const MAILBOX = "__Host-sd_mailbox";

export const privateHeaders = {
  "Cache-Control": "private, no-store",
  "Referrer-Policy": "no-referrer",
};

export const expiredCookie = {
  path: "/",
  secure: true,
  httpOnly: true,
  sameSite: "lax" as const,
  maxAge: 0,
};

const routes = {
  "/auth/google": { read: [], write: [NONCE, CLAIM, MAILBOX] },
  "/auth/google/claim": { read: [], write: [NONCE, CLAIM, MAILBOX] },
  "/auth/google/callback": { read: [NONCE, CLAIM, INVITE_COOKIE], write: [SESSION_COOKIE, NONCE, CLAIM, MAILBOX] },
  "/auth/google/mailbox": { read: [MAILBOX], write: [MAILBOX, SESSION_COOKIE] },
  "/auth/google-drive/callback": { read: [SESSION_COOKIE], write: [] },
  "/auth/instagram-login/callback": { read: [SESSION_COOKIE], write: [] },
} as const;

type Route = keyof typeof routes;

function redirect(location: string, status = 303): Response {
  return new Response(null, { status, headers: { ...privateHeaders, Location: location } });
}

function unavailable(path: Route): Response {
  const flow = path === "/auth/google-drive/callback" ? "&flow=drive"
    : path === "/auth/instagram-login/callback" ? "&flow=instagram" : "";
  return redirect(`/auth/error?reason=unavailable${flow}`);
}

/** The single form field used by each HTML form. Bound the streamed bytes, including chunked requests. */
async function formBody(request: NextRequest, field: string): Promise<URLSearchParams | null> {
  const maxBytes = 4096;
  if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/x-www-form-urlencoded"
    || Number(request.headers.get("content-length")) > maxBytes || !request.body) return null;
  const reader = request.body.getReader();
  let received = 0;
  const bytes = new Uint8Array(maxBytes);
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
      if (received > maxBytes) {
        await reader.cancel();
        return null;
      }
      bytes.set(value, received - value.byteLength);
    }
  } finally {
    reader.releaseLock();
  }
  const form = new URLSearchParams(new TextDecoder().decode(bytes.subarray(0, received)));
  const values = form.getAll(field);
  return values.length === 1 ? new URLSearchParams({ [field]: values[0] }) : null;
}

/** A relative web destination or the one Google sign-in endpoint. The API generates both. */
function browserLocation(header: string | null, path: Route, origin: string): string | null {
  if (!header) return null;
  const dest = new URL(header, origin);
  if (dest.username || dest.password || dest.hash) return null;
  if (dest.origin === origin
    && ["/auth/error", "/login", "/login/mailbox", "/welcome", "/dashboard/settings"].includes(dest.pathname)) {
    return dest.pathname + dest.search;
  }
  if ((path === "/auth/google" || path === "/auth/google/claim")
    && dest.origin === "https://accounts.google.com" && dest.pathname === "/o/oauth2/v2/auth"
    && dest.searchParams.get("redirect_uri") === origin + "/auth/google/callback") return dest.href;
  return null;
}

/** Copy only the value and lifetime of an expected cookie, imposing this site's scope. */
function hostCookie(line: string, allowed: readonly string[]): string | null {
  const [pair, ...attributes] = line.split(";").map(part => part.trim());
  const split = pair.indexOf("=");
  if (split < 0 || !allowed.includes(pair.slice(0, split))) return null;
  // Starlette quotes a padded base64 value. Cookie headers allow padding without quotes.
  const value = pair.slice(split + 1).replace(/^"(.*)"$/, "$1");
  if (!/^[A-Za-z0-9_-]*={0,2}$/.test(value)) return null;
  const age = attributes.find(attr => /^max-age=\d+$/i.test(attr));
  if (!age || attributes.some(attr => /^domain=/i.test(attr))) return null;
  return `${pair.slice(0, split)}=${value}; ${age}; Path=/; Secure; HttpOnly; SameSite=Lax`;
}

/** Each route handler supplies its own literal path. Browser headers, query parameters and bodies
 * never select an upstream host, path or method. Only a browser follows the provider redirect. */
export async function relayBrowserAuth(request: NextRequest, path: Route): Promise<Response> {
  const contract = routes[path];
  const isForm = path === "/auth/google/claim" || path === "/auth/google/mailbox";
  const method = isForm ? "POST" : "GET";
  // Next implements HEAD via GET unless the route handles it. A probe must never spend OAuth state.
  if (request.method !== method) {
    return new Response(null, { status: 405, headers: { ...privateHeaders, Allow: method } });
  }
  const target = targetApiUrl(path);
  if (!target) return unavailable(path);
  const headers = new Headers();
  const pairs = [];
  for (const name of contract.read) {
    const value = request.cookies.get(name)?.value;
    if (!value || !/^[A-Za-z0-9_-]+={0,2}$/.test(value)) continue;
    pairs.push(`${name}=${name === INVITE_COOKIE ? "1" : value}`);
  }
  if (pairs.length) headers.set("Cookie", pairs.join("; "));
  const secret = process.env.AUTH_RELAY_SECRET?.trim();
  if (secret && process.env.VERCEL === "1") {
    // Vercel supplies x-real-ip. Self-hosted ingress retains the API peer's limit.
    const address = request.headers.get("x-real-ip");
    if (address) {
      headers.set("X-Auth-Relay-Secret", secret);
      headers.set("X-Auth-Visitor-IP", address);
    }
  }
  try {
    const incoming = request.nextUrl.searchParams;
    if (path.endsWith("/callback")) {
      for (const key of ["code", "state", "error"]) {
        const value = incoming.get(key);
        if (value !== null) target.searchParams.set(key, value);
      }
    } else if (path === "/auth/google" && incoming.get("verify") === "mailbox") {
      target.searchParams.set("verify", "mailbox");
    }
    let body: URLSearchParams | undefined;
    if (isForm) {
      // Stricter than the route handler's cross-site guard: a request that
      // shows no provenance at all is refused before its form is read.
      if (request.headers.get("origin") !== request.nextUrl.origin
        && request.headers.get("sec-fetch-site") !== "same-origin") {
        return new Response(null, { status: 403, headers: privateHeaders });
      }
      const field = path === "/auth/google/claim" ? "claim" : "code";
      const form = await formBody(request, field);
      if (!form) return redirect(field === "claim" ? "/login?error=claim_refused" : "/login/mailbox?error=code");
      // Provenance is established above, so the API is told this origin.
      headers.set("Origin", request.nextUrl.origin);
      body = form;
    }
    const upstream = await fetch(target, {
      method, headers, body,
      ...targetFetchPolicy, signal: AbortSignal.timeout(30_000),
    });
    const location = browserLocation(upstream.headers.get("location"), path, request.nextUrl.origin);
    if (!location || ![302, 303].includes(upstream.status)) return unavailable(path);
    const response = redirect(location, upstream.status);
    const delivered = new Set<string>();
    for (const line of upstream.headers.getSetCookie()) {
      const cookie = hostCookie(line, contract.write);
      if (cookie) {
        response.headers.append("Set-Cookie", cookie);
        if (!/; Max-Age=0;/i.test(cookie)) delivered.add(cookie.slice(0, cookie.indexOf("=")));
      }
    }
    if (location.startsWith("https://accounts.google.com/") && (
      !delivered.has(NONCE) || (path === "/auth/google/claim" && !delivered.has(CLAIM))
    )) return unavailable(path);
    if ((location === "/welcome" || location === "/login/mailbox?error=unavailable")
      && !delivered.has(SESSION_COOKIE)) return unavailable(path);
    if (location === "/login/mailbox" && !delivered.has(MAILBOX)) return unavailable(path);
    return response;
  } catch {
    return unavailable(path);
  }
}

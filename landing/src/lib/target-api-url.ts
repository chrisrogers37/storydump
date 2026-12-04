/** Upstream chosen by the web server, with an HTTP loopback fallback for local development. */
export const TARGET_API_URL =
  process.env.TARGET_API_URL || process.env.BACKEND_URL || "http://localhost:8000";

export const targetFetchPolicy = {
  cache: "no-store",
  redirect: "manual",
  credentials: "omit",
} as const;

/** Resolve a route inside the configured API origin and its optional deployment path.
 * Invalid configuration or a path outside its plane stops the request before credentials are attached. */
export function targetApiUrl(path: string, plane = ""): URL | null {
  if (!path.startsWith("/") || path.startsWith("//") || /[\\#\r\n]/.test(path)) return null;
  try {
    const base = new URL(TARGET_API_URL);
    if (base.username || base.password || /[\\?#\s]/.test(TARGET_API_URL)) return null;
    const localHttp = base.protocol === "http:" && process.env.VERCEL !== "1"
      && ["127.0.0.1", "localhost", "[::1]"].includes(base.hostname);
    if (base.protocol !== "https:" && !localHttp) return null;
    const prefix = base.pathname.replace(/\/+$/, "") + plane;
    const url = new URL(prefix + path, base.origin);
    if (url.origin !== base.origin || !url.pathname.startsWith(prefix + "/")) return null;
    return url;
  } catch {
    return null;
  }
}

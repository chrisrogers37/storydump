import { callBff, postJson } from "@/lib/bff";
import { isOwnerRequest, type OwnerRequest } from "@/lib/owner-connections";

export function atReview() {
  return location.pathname === "/dashboard/settings" && location.search === "?tab=connections";
}

/** Consume once, including after an authentication redirect. Preserve ordinary landmarks. */
export function clearHandoff() {
  const fragment = location.hash.slice(1);
  if (!fragment.includes("=")) return null;
  if (!atReview() && !/(?:^|&)(?:client_id|redirect_uri|response_type|code_challenge)=/.test(fragment)) return null;
  history.replaceState(history.state, "", location.pathname + location.search);
  return fragment;
}

export function takeRequest(): OwnerRequest | false | null {
  if (!atReview()) return null;
  const fragment = clearHandoff();
  if (fragment === null) return null;
  if (fragment.length > 16384 || fragment.split("&").length !== 8 ||
      /%(?![\da-fA-F]{2})/.test(fragment)) return false;
  const fields = new URLSearchParams(fragment);
  const request = Object.fromEntries(fields);
  return Object.keys(request).length === fields.size && isOwnerRequest(request) ? request : false;
}

export function callOwner(actor: string, path: string, body?: Record<string, unknown>, workspace?: string) {
  const init = body ? postJson(body) : {};
  return callBff("/api/me/owner-connections" + path, {
    ...init, headers: { ...init.headers, "X-Owner-Actor": actor, ...(workspace && { "X-Owner-Workspace": workspace }) },
    redirect: "error", cache: "no-store", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(10000),
  });
}

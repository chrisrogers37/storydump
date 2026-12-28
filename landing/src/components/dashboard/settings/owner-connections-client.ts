import { callBff, postJson } from "@/lib/bff";
import {
  isOwnerClientId, isOwnerIssuer, isOwnerRequest, ownerDestination, type OwnerRequest,
} from "@/lib/owner-connections";

export type OwnerProfile = {
  issuer: string;
  clients: readonly {
    label: "Claude" | "Codex" | "CLI";
    audience: "cli" | "mcp";
    client_id: string;
    redirect_uri: string;
  }[];
};

export function synthetic(profile?: OwnerProfile): profile is OwnerProfile {
  return !!profile && isOwnerIssuer(profile.issuer) &&
    profile.clients.length > 0 && new Set(profile.clients.map(c => c.client_id)).size === profile.clients.length &&
    profile.clients.every(c => isOwnerClientId(c.client_id) &&
      (c.label === "CLI" ? c.audience === "cli" && c.redirect_uri === "http://127.0.0.1/callback"
        : c.audience === "mcp" && ownerDestination(c.redirect_uri) === "mcp"));
}

export function atReview() {
  return location.pathname === "/dashboard/settings" && location.search === "?tab=connections";
}

/** Consume once. Leave ordinary Settings landmarks alone, even with no profile. */
export function takeRequest(profile?: OwnerProfile): OwnerRequest | false | null {
  const fragment = location.hash.slice(1);
  if (!atReview() || !fragment.includes("=")) return null;
  history.replaceState(history.state, "", location.pathname + location.search);
  if (!profile || fragment.length > 16384 || fragment.split("&").length !== 8 ||
      /%(?![\da-fA-F]{2})/.test(fragment)) return false;
  const fields = new URLSearchParams(fragment);
  const request = Object.fromEntries(fields);
  if (Object.keys(request).length !== fields.size || !isOwnerRequest(request)) return false;
  const client = profile.clients.find(c => c.client_id === request.client_id);
  if (!client || request.resource !== profile.issuer + (client.audience === "cli" ? "/owner" : "/mcp") ||
      (client.audience === "mcp" && client.redirect_uri !== request.redirect_uri)) return false;
  return request;
}

export function callOwner(actor: string, path: string, body?: Record<string, unknown>) {
  const init = body ? postJson(body) : {};
  return callBff("/api/me/owner-connections" + path, {
    ...init, headers: { ...init.headers, "X-Owner-Actor": actor },
    redirect: "error", cache: "no-store", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(10000),
  });
}

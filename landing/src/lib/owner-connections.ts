/** Shared wire checks for the owner issuer. The API owns registration
 * and consent. The panel must also pin the client profile before review. */
// The nine summary reads form the management base. Media is always optional.
export const SUMMARY_SCOPES = [
  "workspace:status", "stories:planned", "workspace:readiness", "workspace:settings", "stories:history",
] as const;
const CHANGE_SCOPES = [
  "changes:review", "settings:change", "stories:reschedule", "publishing:control", "changes:confirm",
  "mix:change", "workspace:rename", "destinations:create", "team:manage", "stories:publish", "stories:review-media", "stories:plan", "stories:moderate", "library:change", "sources:change",
] as const;
const OWNER_SCOPES = [...SUMMARY_SCOPES, "workspace:insights", "workspace:controls", "stories:media", ...CHANGE_SCOPES] as const;
export type OwnerScope = (typeof OWNER_SCOPES)[number];
export type OwnerDecision = "allow" | "deny";
export type OwnerRequest = {
  client_id: string;
  resource: string;
  redirect_uri: string;
  state: string;
  scope: string;
  response_type: "code";
  code_challenge_method: "S256";
  code_challenge: string;
};

// The original two-read contract has no marker on the wire.
type OwnerContract = { contract?: "sd3" | "sd4" | "sd5" | "sd6" };
type Selection = OwnerContract & {
  connection_ref: string;
  workspace_ref: string;
  client_id: string;
  audience: "mcp" | "cli";
  resource: string;
  scopes: OwnerScope[];
};
export type OwnerReview = Selection & { redirect_uri: string; pending_until: string };
export type OwnerConnection = Selection & {
  state: "pending" | "unverified" | "verified" | "blocked" | "expired" | "revoked";
  first_read_at: string | null;
  last_read_at: string | null;
  expires_at: string;
  access_until: string | null;
};
export type OwnerPage = { connections: OwnerConnection[]; next_cursor: string | null };
export type OwnerReceipt = { operation_id: string; stopped: true; retired_at: string };

type Client = {
  label: "Claude" | "Codex" | "CLI";
  audience: "cli" | "mcp";
  client_id: string;
  redirect_uri: string;
};
export type OwnerProfile = { issuer: string; clients: readonly Client[] } & (
  | { contract?: "sd3" | "sd4" }
  | { contract: "sd5"; contracts: readonly ["sd3", "sd4", "sd5"] | readonly ["sd3", "sd5"] }
  | { contract: "sd6"; contracts: readonly ["sd3", "sd6"] | readonly ["sd3", "sd4", "sd6"]
      | readonly ["sd3", "sd5", "sd6"] | readonly ["sd3", "sd4", "sd5", "sd6"] }
);

export const OWNER_WEB = "https://storydump.app";
export const OWNER_ISSUER = "https://api.storydump.app";
const LOOPBACK = "http://127.0.0.1/callback";
const CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback";
// These pins constrain the server's public projection. They never select a participant.
const planningClients: readonly Client[] = [
  { label: "CLI", client_id: "storydump-workspace-cli", audience: "cli", redirect_uri: LOOPBACK },
  { label: "Codex", client_id: "storydump-codex", audience: "mcp", redirect_uri: LOOPBACK },
];
const registrations: readonly Client[] = [
  ...planningClients,
  { label: "Claude", client_id: "storydump-claude", audience: "mcp", redirect_uri: CLAUDE_CALLBACK },
];

function clientPins(contract: OwnerContract["contract"]) {
  return contract ? planningClients : registrations;
}

function profileFields(value: unknown): value is Record<string, unknown> & OwnerContract {
  if (contractFields(value, "issuer", "clients")) return value.contract !== "sd5" && value.contract !== "sd6";
  if (!exactFields(value, "issuer", "clients", "contract", "contracts")) return false;
  const { contracts, contract } = value;
  if (!Array.isArray(contracts) || contracts[0] !== "sd3" || contracts.at(-1) !== contract
    || (contract !== "sd5" && contract !== "sd6")) return false;
  // Only the optional, separately enrolled extensions may be missing.
  const ordered = ["sd3", "sd4", "sd5", "sd6"].filter(name => contracts.includes(name));
  return contracts.length === ordered.length && contracts.every((name, i) => name === ordered[i]);
}

/** An empty projection preserves withdrawal during an enrollment pause. */
export function isHostedProfile(value: unknown): value is OwnerProfile {
  if (!profileFields(value) || value.issuer !== OWNER_ISSUER) return false;
  const { clients } = value;
  const pins = clientPins(value.contract);
  return Array.isArray(clients) && clients.length <= pins.length
    && (!value.contract || clients.length > 0)
    && clients.every(c => exactFields(c, "label", "client_id", "audience", "redirect_uri")
      && pins.some(pin => c.client_id === pin.client_id && c.label === pin.label
        && c.audience === pin.audience && c.redirect_uri === pin.redirect_uri))
    && new Set(clients.map(c => c.client_id)).size === clients.length;
}

export function exactFields(value: unknown, ...keys: string[]): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

function contractFields(value: unknown, ...keys: string[]): value is Record<string, unknown> & OwnerContract {
  return (exactFields(value, ...keys) && !("contract" in value))
    || (exactFields(value, ...keys, "contract")
      && (value.contract === "sd3" || value.contract === "sd4" || value.contract === "sd5" || value.contract === "sd6"));
}

export function isOwnerId(value: unknown): value is string {
  return typeof value === "string"
    && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
}

export function isOwnerOperationId(value: unknown): value is string {
  return typeof value === "string"
    && /^\d{13}\.[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
}

export function timestamp(value: unknown): value is string {
  return typeof value === "string"
    && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)
    && Number.isFinite(Date.parse(value))
    && new Date(value).toISOString().startsWith(value.slice(0, 19));
}

export function isOwnerReceipt(value: unknown, operationId: string): value is OwnerReceipt {
  return exactFields(value, "operation_id", "stopped", "retired_at")
    && isOwnerOperationId(operationId) && value.operation_id === operationId
    && value.stopped === true && timestamp(value.retired_at);
}

export function isOwnerRevoke(value: unknown): value is { revoked: true } {
  return exactFields(value, "revoked") && value.revoked === true;
}

function scopes(value: unknown): value is OwnerScope[] {
  return Array.isArray(value) && value.length > 0 && value.length <= OWNER_SCOPES.length
    && new Set(value).size === value.length
    && value.every(scope => OWNER_SCOPES.some(known => known === scope));
}

export function isOwnerClientId(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9._-]{1,128}$/.test(value);
}

export function isSyntheticIssuer(value: unknown): value is string {
  return typeof value === "string" && value.length <= 8192 && /^https:\/\/(?:[a-z0-9-]+\.)+invalid$/.test(value)
    && URL.canParse(value) && new URL(value).origin === value;
}

function audience(resource: unknown, clientId: string, contract?: OwnerContract["contract"]): Selection["audience"] | null {
  if (typeof resource !== "string") return null;
  const issuer = resource.slice(0, resource.lastIndexOf("/"));
  if (issuer === OWNER_ISSUER) {
    const client = clientPins(contract).find(c => c.client_id === clientId);
    return client && resource === issuer + (client.audience === "cli" ? "/owner" : "/mcp") ? client.audience : null;
  }
  if (contract || !isSyntheticIssuer(issuer)) return null;
  return resource.endsWith("/owner") ? "cli" : resource.endsWith("/mcp") ? "mcp" : null;
}

function loopback(value: string): boolean {
  const local = /^http:\/\/127\.0\.0\.1:([1-9]\d{3,4})\/callback$/.exec(value);
  return !!local && Number(local[1]) >= 1024 && Number(local[1]) <= 65535;
}

function syntheticCallback(value: string): boolean {
  return value.length <= 8192 && /^https:\/\/(?:[a-z0-9-]+\.)+invalid\/[a-zA-Z0-9_./~-]+$/.test(value)
    && URL.canParse(value) && new URL(value).href === value;
}

export function synthetic(profile?: OwnerProfile): profile is OwnerProfile {
  return !!profile && !("contract" in profile) && !("contracts" in profile) && isSyntheticIssuer(profile.issuer) &&
    profile.clients.length > 0 && new Set(profile.clients.map(c => c.client_id)).size === profile.clients.length &&
    profile.clients.every(c => isOwnerClientId(c.client_id) &&
      (c.label === "CLI" ? c.audience === "cli" && c.redirect_uri === LOOPBACK
        : c.audience === "mcp" && syntheticCallback(c.redirect_uri)));
}

function accepts(client: Client, uri: string) {
  return client.redirect_uri === LOOPBACK ? loopback(uri) : uri === client.redirect_uri;
}

// Consent requires the complete base. A later rotation may drop any
// permission, but the remaining bits alone cannot keep change tools active.
export function canManage(requested: readonly OwnerScope[]) {
  return SUMMARY_SCOPES.every(scope => requested.includes(scope)) && requested.includes("changes:review")
    && (requested.includes("settings:change") || requested.includes("stories:reschedule") || requested.includes("stories:publish")
      || requested.includes("stories:plan") || requested.includes("stories:moderate")
      || requested.includes("library:change") || requested.includes("sources:change")
      || requested.includes("mix:change") || requested.includes("workspace:rename") || requested.includes("destinations:create") || requested.includes("team:manage"));
}

// A rotation may retain individual scopes after dropping their prerequisites.
export function usableScope(scope: OwnerScope, granted: readonly OwnerScope[]) {
  if (!granted.includes(scope)) return false;
  if (scope === "workspace:insights" || scope === "workspace:controls") return true;
  if (scope === "stories:media") return granted.includes("stories:history");
  if (scope === "stories:review-media") return canManage(granted) && granted.includes("stories:publish");
  return SUMMARY_SCOPES.some(summary => summary === scope) || canManage(granted);
}

function requestScopes(value: unknown): value is OwnerScope[] {
  return scopes(value) && value.every(scope => usableScope(scope, value));
}

// Even a narrowed media scope belongs to the inspection registration or later.
function extension(requested: readonly string[]) {
  if (CHANGE_SCOPES.some(scope => requested.includes(scope))) return "sd6";
  if (requested.includes("workspace:insights") || requested.includes("workspace:controls")) return "sd5";
  if (requested.includes("workspace:settings") || requested.includes("stories:history") || requested.includes("stories:media")) return "sd5";
  if (requested.includes("workspace:readiness")) return "sd4";
}

export function offers(profile: OwnerProfile, contract: OwnerContract["contract"]) {
  if ("contracts" in profile) return profile.contracts.some(available => available === contract);
  return profile.contract === contract || (profile.contract === "sd4" && contract === "sd3");
}

export function enrolled(profile: OwnerProfile, request: OwnerRequest) {
  const requested = request.scope.split(" ");
  if (!requestScopes(requested) || !offers(profile, extension(requested) ?? (profile.contract && "sd3"))) return false;
  return profile.clients.some(client => client.client_id === request.client_id
    && request.resource === profile.issuer + (client.audience === "cli" ? "/owner" : "/mcp")
    && accepts(client, request.redirect_uri));
}

function destination(clientId: string, resource: string, uri: string, contract?: OwnerContract["contract"]) {
  const kind = audience(resource, clientId, contract);
  if (!kind) return false;
  if (resource.startsWith(OWNER_ISSUER + "/")) {
    return registrations.some(c => c.client_id === clientId && accepts(c, uri));
  }
  return kind === "cli" ? loopback(uri) : syntheticCallback(uri);
}

export function isOwnerState(value: unknown): value is string {
  return typeof value === "string" && /^[ -~]{1,8192}$/.test(value);
}

export function isOwnerRequest(value: unknown): value is OwnerRequest {
  return exactFields(value, "client_id", "resource", "redirect_uri", "state", "scope",
    "response_type", "code_challenge_method", "code_challenge")
    && value.response_type === "code" && value.code_challenge_method === "S256"
    && typeof value.code_challenge === "string" && /^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/.test(value.code_challenge)
    && isOwnerClientId(value.client_id) && isOwnerState(value.state)
    && typeof value.scope === "string" && requestScopes(value.scope.split(" "))
    && typeof value.resource === "string" && typeof value.redirect_uri === "string"
    && destination(value.client_id, value.resource, value.redirect_uri, extension(value.scope.split(" ")));
}

const selectionFields = ["connection_ref", "workspace_ref", "client_id", "audience", "resource", "scopes"];
function selection(value: Record<string, unknown> & OwnerContract): value is Record<string, unknown> & Selection {
  if (!scopes(value.scopes)) return false;
  const required = extension(value.scopes);
  return isOwnerId(value.connection_ref)
    && typeof value.workspace_ref === "string" && /^ws_[0-9a-f]{32}$/.test(value.workspace_ref)
    && isOwnerClientId(value.client_id)
    && (!required || value.contract === required || value.contract === "sd6"
      || (required === "sd4" && value.contract === "sd5"))
    && value.audience !== null && value.audience === audience(value.resource, value.client_id, value.contract);
}

// Only pending connections and reviews must match their initial scope set.
// Later rotations can narrow a grant without changing its registration.
function freshScopes(value: Selection) {
  return requestScopes(value.scopes) && extension(value.scopes) === (value.contract === "sd3" ? undefined : value.contract);
}

export function isOwnerReview(value: unknown, request: OwnerRequest, profile?: OwnerProfile): value is OwnerReview {
  return contractFields(value, ...selectionFields, "redirect_uri", "pending_until")
    && selection(value) && freshScopes(value) && timestamp(value.pending_until)
    && (!profile || (offers(profile, value.contract) && enrolled(profile, request)))
    && value.client_id === request.client_id && value.resource === request.resource
    && value.redirect_uri === request.redirect_uri
    && value.scopes.join(" ") === request.scope.split(" ").sort().join(" ");
}

/** The relay verifies the decision shape. Only the panel has the original
 * review in memory, so it also verifies the exact destination and issuer. */
export function isOwnerCallback(
  value: unknown, state: string, decision: OwnerDecision, review?: OwnerReview, hosted?: boolean,
): value is { redirect_uri: string } {
  if (!exactFields(value, "redirect_uri") || typeof value.redirect_uri !== "string"
    || value.redirect_uri.length > 16384) return false;
  const [uri, query, ...extra] = value.redirect_uri.split("?");
  if (!query || extra.length || /[^A-Za-z0-9_.~%+&=-]/.test(query)
    || /%(?![0-9a-fA-F]{2})/.test(query) || query.split("&").length !== 3) return false;
  const params = new URLSearchParams(query);
  const iss = params.get("iss");
  if (hosted !== undefined && hosted !== (iss === OWNER_ISSUER)) return false;
  if (params.get("state") !== state) return false;
  if (iss === OWNER_ISSUER) {
    if (!registrations.some(c => accepts(c, uri))) return false;
  } else if (!isSyntheticIssuer(iss) || (!loopback(uri) && !syntheticCallback(uri))) return false;
  if (review && (uri !== review.redirect_uri
    || !destination(review.client_id, review.resource, uri, review.contract)
    || review.resource !== iss + (review.audience === "cli" ? "/owner" : "/mcp"))) return false;
  return decision === "allow"
    ? /^[A-Za-z0-9_-]{43}$/.test(params.get("code") ?? "")
    : params.get("error") === "access_denied";
}

function connection(value: unknown): value is OwnerConnection {
  if (!contractFields(value, ...selectionFields, "state", "first_read_at", "last_read_at", "expires_at", "access_until")
    || !selection(value) || !timestamp(value.expires_at)) return false;
  const { first_read_at: first, last_read_at: last, access_until: until } = value;
  if (until !== null && !timestamp(until)) return false;
  const unread = first === null && last === null;
  if (!unread && (!timestamp(first) || !timestamp(last) || until === null)) return false;
  switch (value.state) {
    case "pending": return until === null && freshScopes(value);
    case "unverified": return until !== null && unread;
    case "verified": return !unread;
    case "blocked":
    case "expired":
    case "revoked": return true;
    default: return false;
  }
}

export function isOwnerPage(value: unknown): value is OwnerPage {
  if (!exactFields(value, "connections", "next_cursor")) return false;
  const { connections, next_cursor: cursor } = value;
  return Array.isArray(connections) && connections.length <= 20 && connections.every(connection)
    && new Set(connections.map(row => row.connection_ref)).size === connections.length
    && (cursor === null || (connections.length === 20 && cursor === connections[19].connection_ref));
}

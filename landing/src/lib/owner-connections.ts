/** Shared wire checks for the injected owner issuer. The API owns registration
 * and consent. The panel must also pin the client profile before review. */
const OWNER_SCOPES = ["workspace:status", "stories:planned"] as const;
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

type Selection = {
  connection_ref: string;
  workspace_ref: string;
  client_id: string;
  audience: "mcp" | "cli";
  resource: string;
  scopes: OwnerScope[];
};
export type OwnerReview = Selection & { redirect_uri: string; pending_until: string };
export type OwnerConnection = Selection & {
  state: "pending" | "unverified" | "verified" | "expired" | "revoked";
  first_read_at: string | null;
  last_read_at: string | null;
  expires_at: string;
  access_until: string | null;
};
export type OwnerPage = { connections: OwnerConnection[]; next_cursor: string | null };
export type OwnerReceipt = { operation_id: string; stopped: true; retired_at: string };

export function exactFields(value: unknown, ...keys: string[]): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

export function isOwnerId(value: unknown): value is string {
  return typeof value === "string"
    && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
}

export function isOwnerOperationId(value: unknown): value is string {
  return typeof value === "string"
    && /^\d{13}\.[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
}

function timestamp(value: unknown): value is string {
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

export function isOwnerIssuer(value: unknown): value is string {
  return typeof value === "string" && value.length <= 8192 && /^https:\/\/(?:[a-z0-9-]+\.)+invalid$/.test(value)
    && URL.canParse(value) && new URL(value).origin === value;
}

function audience(resource: unknown): Selection["audience"] | null {
  if (typeof resource !== "string" || !isOwnerIssuer(resource.slice(0, resource.lastIndexOf("/")))) return null;
  return resource.endsWith("/owner") ? "cli" : resource.endsWith("/mcp") ? "mcp" : null;
}

export function ownerDestination(value: unknown): Selection["audience"] | null {
  if (typeof value !== "string" || value.length > 8192) return null;
  const local = /^http:\/\/127\.0\.0\.1:([1-9]\d{3,4})\/callback$/.exec(value);
  if (local && Number(local[1]) >= 1024 && Number(local[1]) <= 65535) return "cli";
  if (!/^https:\/\/(?:[a-z0-9-]+\.)+invalid\/[a-zA-Z0-9_./~-]+$/.test(value)) return null;
  return URL.canParse(value) && new URL(value).href === value ? "mcp" : null;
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
    && typeof value.scope === "string" && scopes(value.scope.split(" "))
    && audience(value.resource) !== null && ownerDestination(value.redirect_uri) === audience(value.resource);
}

const selectionFields = ["connection_ref", "workspace_ref", "client_id", "audience", "resource", "scopes"];
function selection(value: Record<string, unknown>): value is Record<string, unknown> & Selection {
  return isOwnerId(value.connection_ref)
    && typeof value.workspace_ref === "string" && /^ws_[0-9a-f]{32}$/.test(value.workspace_ref)
    && isOwnerClientId(value.client_id) && scopes(value.scopes)
    && value.audience !== null && value.audience === audience(value.resource);
}

export function isOwnerReview(value: unknown, request: OwnerRequest): value is OwnerReview {
  return exactFields(value, ...selectionFields, "redirect_uri", "pending_until")
    && selection(value) && timestamp(value.pending_until)
    && value.client_id === request.client_id && value.resource === request.resource
    && value.redirect_uri === request.redirect_uri
    && value.scopes.join(" ") === request.scope.split(" ").sort().join(" ");
}

/** The relay verifies the decision shape. Only the panel has the original
 * review in memory, so it also verifies the exact destination and issuer. */
export function isOwnerCallback(
  value: unknown, state: string, decision: OwnerDecision, review?: OwnerReview,
): value is { redirect_uri: string } {
  if (!exactFields(value, "redirect_uri") || typeof value.redirect_uri !== "string"
    || value.redirect_uri.length > 16384) return false;
  const [uri, query, ...extra] = value.redirect_uri.split("?");
  if (!query || extra.length || !ownerDestination(uri) || /[^A-Za-z0-9_.~%+&=-]/.test(query)
    || /%(?![0-9a-fA-F]{2})/.test(query) || query.split("&").length !== 3) return false;
  const params = new URLSearchParams(query);
  const iss = params.get("iss");
  if (!iss || !isOwnerIssuer(iss) || params.get("state") !== state) return false;
  if (review && (uri !== review.redirect_uri
    || review.resource !== iss + (review.audience === "cli" ? "/owner" : "/mcp"))) return false;
  return decision === "allow"
    ? /^[A-Za-z0-9_-]{43}$/.test(params.get("code") ?? "")
    : params.get("error") === "access_denied";
}

function connection(value: unknown): value is OwnerConnection {
  if (!exactFields(value, ...selectionFields, "state", "first_read_at", "last_read_at", "expires_at", "access_until")
    || !selection(value) || !timestamp(value.expires_at)) return false;
  const { first_read_at: first, last_read_at: last, access_until: until } = value;
  if (until !== null && !timestamp(until)) return false;
  const unread = first === null && last === null;
  if (!unread && (!timestamp(first) || !timestamp(last) || until === null)) return false;
  switch (value.state) {
    case "pending": return until === null;
    case "unverified": return until !== null && unread;
    case "verified": return !unread;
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

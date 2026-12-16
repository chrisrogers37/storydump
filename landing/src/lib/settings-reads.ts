import type { CategoryMixResponse } from "./category-mix";
import type { DriveStatus, SourceRow, StatsResponse, WorkspaceConfig } from "./dashboard-payloads";
import type { ChannelBinding, Destination, WorkspaceMember } from "./types";

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function list<T>(data: unknown, field: string, key: keyof T, valid: (row: Record<string, unknown>) => boolean): T[] | null {
  const rows = record(data)?.[field];
  if (!Array.isArray(rows)) return null;
  const ids = new Set<unknown>();
  for (const item of rows) {
    const row = record(item);
    const id = row?.[String(key)];
    if (!row || !hasText(id) || ids.has(id) || !valid(row)) return null;
    ids.add(id);
  }
  return rows;
}

const hasText = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const nullableText = (value: unknown) => value === null || typeof value === "string";
const includes = (value: unknown, options: string[]) => typeof value === "string" && options.includes(value);
const count = (value: unknown) => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;

function restoreDeadline(value: unknown): string | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T/.test(value) || !Number.isFinite(Date.parse(value))) return null;
  // Date.parse rolls some impossible days into the next month. Check the
  // calendar day the card shows, preserving the server's time zone.
  const day = value.slice(0, 10);
  return new Date(day).toISOString().startsWith(day) ? value : null;
}

export function settingsWorkspace(data: unknown, workspaceId: string, workspaceState: string): WorkspaceConfig | null {
  const config = record(data);
  // Validate scope here. Field-specific readers still check what they use,
  // so an incomplete schedule does not turn a known boolean into unknown.
  if (config?.id !== workspaceId || config.state !== workspaceState) return null;
  return { ...config, restorable_until: restoreDeadline(config.restorable_until) } as WorkspaceConfig;
}

export function settingsAccounts(data: unknown) {
  return list<Destination>(data, "accounts", "id", (row) =>
    nullableText(row.handle) && nullableText(row.display_name) &&
    includes(row.state, ["active", "reauth_required", "disabled", "moved"]) &&
    includes(row.credential_status, ["none", "active", "expired", "revoked"]),
  );
}

export function settingsSources(data: unknown) {
  return list<SourceRow>(data, "sources", "id", (row) =>
    hasText(row.provider) && includes(row.state, ["active", "paused", "error"]) &&
    nullableText(row.folder_name) && nullableText(row.folder_ref) &&
    nullableText(row.last_sync_success_at) &&
    (row.removed === undefined || typeof row.removed === "boolean"),
  );
}

export function settingsBindings(data: unknown) {
  return list<ChannelBinding>(data, "bindings", "id", (row) =>
    includes(row.state, ["active", "revoked"]) &&
    includes(row.channel, ["telegram_group", "telegram_dm"]) && hasText(row.external_ref),
  );
}

export function settingsMembers(data: unknown) {
  return list<WorkspaceMember>(data, "members", "user_id", (row) =>
    includes(row.role, ["owner", "admin", "member"]) &&
    nullableText(row.primary_email) && hasText(row.user_state),
  );
}

export function settingsStats(data: unknown): Pick<StatsResponse, "media_by_state"> | null {
  const counts = record(record(data)?.media_by_state);
  return counts && Object.values(counts).every(count)
    ? { media_by_state: counts as Record<string, number> }
    : null;
}

export function settingsDrive(data: unknown): DriveStatus | null {
  const drive = record(record(data)?.drive);
  return drive && includes(drive.status, ["none", "active", "expired", "revoked"]) &&
    nullableText(drive.connected_at) ? drive as DriveStatus : null;
}

export function settingsLegacyMix(data: unknown): CategoryMixResponse | null {
  const mix = record(data);
  if (!mix || (mix.protocol_version !== undefined && mix.protocol_version !== 1)) return null;
  const rows = list<CategoryMixResponse["rows"][number]>(mix, "rows", "source_id", (row) =>
    hasText(row.name) && hasText(row.provider) && hasText(row.state) && count(row.media_count) &&
    (row.ratio === null || (typeof row.ratio === "number" && row.ratio >= 0 && row.ratio <= 1)) &&
    typeof row.effective === "number" && Number.isFinite(row.effective) && row.effective >= 0,
  );
  return rows ? data as CategoryMixResponse : null;
}

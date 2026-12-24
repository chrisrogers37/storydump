import { isDestinationState } from "./destination";
import type { Destination } from "./types";

export type ScheduleAccount = Pick<Destination, "id" | "state" | "display_name" | "handle" | "tz">;
export type ScheduleTargets = { accounts: ScheduleAccount[]; workspaceTz: string | null } | null;

function zone(value: unknown): value is string | null {
  if (value === null) return true;
  if (typeof value !== "string" || !value) return false;
  try {
    new Intl.DateTimeFormat("en", { timeZone: value });
    return true;
  } catch {
    return false;
  }
}

/** Validate the fields the dialog uses at both ends of the deferred read.
 * An unread account list must never become an invitation to connect one. */
export function readScheduleTargets(value: unknown): ScheduleTargets {
  if (!value || typeof value !== "object") return null;
  const { accounts, workspaceTz } = value as Record<string, unknown>;
  if (!Array.isArray(accounts) || !zone(workspaceTz)) return null;
  const rows: ScheduleAccount[] = [];
  for (const row of accounts) {
    if (!row || typeof row !== "object") return null;
    const { id, state, display_name, handle, tz } = row;
    if (typeof id !== "string" || !id.trim() || !isDestinationState(state) ||
        !(display_name === null || typeof display_name === "string") ||
        !(handle === null || typeof handle === "string") || !zone(tz)) return null;
    rows.push({ id, state, display_name, handle, tz });
  }
  return { accounts: rows, workspaceTz };
}

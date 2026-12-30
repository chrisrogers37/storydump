import type { WorkspaceConfig } from "./dashboard-payloads";
import type { Intent } from "./intents";
import { formatScheduleTime, scheduleInstant } from "./zoned-dates";

/**
 * How long a Story waits for a decision, and until when. The server keeps the
 * limit and expires the Story (`fn_reaper_sweep`), so both are read from it and
 * no number stands here. An API that sends neither leaves the sentence out.
 */

const amount = (value: number, unit: "day" | "hour" | "minute") =>
  new Intl.NumberFormat("en-US", { style: "unit", unit, unitDisplay: "long" }).format(value);

/** "24 hours": the workspace's own limit, else the deployment's. */
export function waitsFor(
  config: Pick<WorkspaceConfig, "approval_ttl_minutes"> & Partial<Pick<WorkspaceConfig, "defaults">>,
): string | null {
  const minutes = config.approval_ttl_minutes ?? config.defaults?.approval_ttl_minutes;
  if (!minutes || !Number.isInteger(minutes)) return null;
  if (minutes % 60 !== 0) return amount(minutes, "minute");
  const hours = minutes / 60;
  return hours > 24 && hours % 24 === 0 ? amount(hours / 24, "day") : amount(hours, "hour");
}

/** "Sat, Dec 26 at 10:01 AM EST (UTC-05:00)", on the clock of `zone`. */
export function waitsUntil(value: unknown, zone: string | null): string | null {
  const at = scheduleInstant(value);
  return at && zone ? formatScheduleTime(at, zone, { weekday: "short", month: "short", day: "numeric" }) : null;
}

/** Until when a Queue row waits, and what comes after it. An expired Story locks nothing, and a series makes its next one. */
export function waitingLine(
  intent: Pick<Intent, "waits_until" | "origin" | "repeat" | "cancel_requested">, zone: string | null,
): string | null {
  const until = intent.cancel_requested ? null : waitsUntil(intent.waits_until, zone);
  if (!until) return null;
  const after = intent.repeat ? "After that it expires, and the series continues."
    : intent.origin === "planned" ? "After that it expires. The item stays in your Library."
    : "After that it expires, and Storydump may pick the item again.";
  return `Waits until ${until}. ${after}`;
}

/** The same for Overview, which knows how many wait and when the first one expires, not what each is. */
export function overviewWaitingLine(waiting: number, firstWaitsUntil: unknown, zone: string | null): string | null {
  const until = waitsUntil(firstWaitsUntil, zone);
  if (!until || !(waiting > 0)) return null;
  return waiting === 1
    ? `A Story waits for your decision in the Queue until ${until}. After that it expires. Its photo or video stays in your Library.`
    : `${waiting} Stories wait for your decision in the Queue. The first one expires on ${until}. Its photo or video stays in your Library.`;
}

import { callBff, postJson } from "./bff";

export const ENROLLMENT_ACTIONS = ["pause", "open", "resume"] as const;
export type EnrollmentAction = typeof ENROLLMENT_ACTIONS[number];

export type EnrollmentPolicy = {
  mode: "compatibility" | "paused" | "managed";
  revision: number;
  wave: string | null;
  limit: number | null;
  used: number;
  remaining: number | null;
  closes_at: string | null;
  effective_at: string;
  reason: string | null;
  admission_state: "open" | "paused" | "full";
  can_admit: boolean;
  actions: EnrollmentAction[];
};

function isInstant(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

export function enrollmentPolicy(value: unknown): EnrollmentPolicy | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const p = value as Record<string, unknown>;
  if (
    !["compatibility", "managed", "paused"].includes(String(p.mode))
    || !["open", "paused", "full"].includes(String(p.admission_state))
    || !Number.isSafeInteger(p.revision) || !Number.isSafeInteger(p.used)
    || (p.limit !== null && !Number.isSafeInteger(p.limit))
    || (p.remaining !== null && !Number.isSafeInteger(p.remaining))
    || (p.wave !== null && typeof p.wave !== "string")
    || (p.reason !== null && typeof p.reason !== "string")
    || (p.closes_at !== null && !isInstant(p.closes_at))
    || !isInstant(p.effective_at)
    || typeof p.can_admit !== "boolean"
    || !Array.isArray(p.actions)
    || !p.actions.every((a: unknown) => (ENROLLMENT_ACTIONS as readonly unknown[]).includes(a))
  ) return null;
  return p as EnrollmentPolicy;
}

export function postEnrollment(request: Record<string, unknown>) {
  return callBff("/api/ops/enrollment", postJson(request));
}

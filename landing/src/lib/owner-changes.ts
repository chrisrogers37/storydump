import { exactFields, isOwnerId, timestamp } from "./owner-connections";

export type OwnerChange = {
  change_ref: string;
  operation: "preview_settings" | "preview_reschedule";
  state: "pending" | "verified" | "declined" | "expired" | "stale" | "refused";
  target: string;
  before: string;
  after: string;
  effects: string;
  publishing: boolean;
  confirmation: "browser" | "chat";
  expires_at: string;
};

// The issuer sends single-line display values, never a command or provider payload.
function display(value: unknown, limit: number) {
  return typeof value === "string" && value.trim().length > 0 && [...value].length <= limit
    && !/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(value);
}

export function isChange(value: unknown): value is OwnerChange {
  return exactFields(value, "change_ref", "operation", "state", "target", "before", "after", "effects",
    "publishing", "confirmation", "expires_at")
    && isOwnerId(value.change_ref)
    && (value.operation === "preview_settings" || value.operation === "preview_reschedule")
    && typeof value.state === "string"
    && ["pending", "verified", "declined", "expired", "stale", "refused"].includes(value.state)
    && display(value.target, 112) && display(value.before, 200) && display(value.after, 200)
    && display(value.effects, 500) && typeof value.publishing === "boolean"
    && (value.confirmation === "browser" || value.confirmation === "chat")
    && timestamp(value.expires_at) && value.expires_at.endsWith("Z");
}

export function isChangeList(value: unknown, reference: string | null = null): value is { changes: OwnerChange[] } {
  return exactFields(value, "changes") && Array.isArray(value.changes)
    && value.changes.length <= (reference === null ? 20 : 1) && value.changes.every(isChange)
    && value.changes.every(row => reference === null || row.change_ref === reference)
    && new Set(value.changes.map(row => row.change_ref)).size === value.changes.length;
}

// A competing decision can win. Only the state may differ from the review.
type ChangeReceipt = OwnerChange & { state: Exclude<OwnerChange["state"], "pending"> };
export function isChangeReceipt(value: unknown, review: OwnerChange): value is ChangeReceipt {
  return isChange(value) && value.state !== "pending" && Object.entries(review).every(
    ([key, field]) => key === "state" || value[key as keyof OwnerChange] === field,
  );
}

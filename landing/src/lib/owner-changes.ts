import { exactFields, isOwnerId, timestamp } from "./owner-connections";
import { isStoryReference, STORY_REVIEW_URL } from "./story-review";

export type OwnerChange = {
  change_ref: string;
  operation: "preview_settings" | "preview_reschedule" | "preview_publish" | "preview_plan" | "preview_story" | "preview_item" | "preview_source" | "preview_mix" | "preview_workspace" | "preview_destination" | "preview_team";
  review_url?: string;
  state: "pending" | "queued" | "requested" | "verified" | "declined" | "expired" | "stale" | "refused";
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
  const queued = !!value && typeof value === "object" && "state" in value && value.state === "queued";
  return exactFields(value, "change_ref", "operation", "state", "target", "before", "after", "effects",
    "publishing", "confirmation", "expires_at", ...(queued ? ["review_url"] : []))
    && isOwnerId(value.change_ref)
    && (value.operation === "preview_publish" ? value.publishing === true && value.state !== "verified"
      : value.operation === "preview_settings" || value.operation === "preview_reschedule"
        || value.operation === "preview_plan" || value.operation === "preview_story"
        || value.operation === "preview_item" || value.operation === "preview_source"
        || (value.operation === "preview_team" && value.publishing === false)
        || (value.operation === "preview_destination" && typeof value.target === "string"
          && /^@[A-Za-z0-9_][A-Za-z0-9_.]{0,29}$/.test(value.target))
        || value.operation === "preview_workspace" || (value.operation === "preview_mix" && value.publishing === true))
    && typeof value.state === "string"
    && (queued ? value.operation === "preview_publish" && typeof value.review_url === "string"
      && value.review_url.startsWith(STORY_REVIEW_URL) && isStoryReference(value.review_url.slice(STORY_REVIEW_URL.length))
      : value.state === "requested" ? value.operation === "preview_story" || value.operation === "preview_source"
      : ["pending", "verified", "declined", "expired", "stale", "refused"].includes(value.state))
    && (value.operation === "preview_team"
      ? typeof value.target === "string" && display(value.target, 254) && /^[^\s@]+@[^\s@]+\.[^\s@]+$/u.test(value.target)
      : display(value.target, 112))
    && display(value.before, value.operation === "preview_mix" ? 2560 : 200)
    && display(value.after, value.operation === "preview_mix" ? 2560 : 200)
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

// Only the state can change. A queued Story also receives its private outcome link.
type ChangeReceipt = OwnerChange & { state: Exclude<OwnerChange["state"], "pending"> };
export function isChangeReceipt(value: unknown, review: OwnerChange): value is ChangeReceipt {
  return isChange(value) && value.state !== "pending" && Object.entries(review).every(
    ([key, field]) => key === "state" || value[key as keyof OwnerChange] === field,
  );
}

// A request can only return its own bounded JPEG. Never let a provider URL,
// source metadata or another request's approval hash cross the relay.
const imageBytes = 2 * 1024 * 1024;
export const imageWireBytes = Math.ceil(imageBytes / 3) * 4 + 4096;
export type ProposedImage = {
  change_ref: string;
  review_code: string;
  image: { type: "image"; mimeType: "image/jpeg"; data: string };
};

export function isProposedImage(value: unknown, change: string): value is ProposedImage {
  if (!exactFields(value, "change_ref", "review_code", "image") || value.change_ref !== change
    || !isStoryReference(value.review_code) || !exactFields(value.image, "type", "mimeType", "data")
    || value.image.type !== "image" || value.image.mimeType !== "image/jpeg") return false;
  const data = value.image.data;
  if (typeof data !== "string" || data.length > Math.ceil(imageBytes / 3) * 4 || !data.startsWith("/9j/")) return false;
  try {
    const decoded = atob(data);
    return decoded.length <= imageBytes && decoded.endsWith("\xff\xd9") && btoa(decoded) === data;
  } catch {
    return false;
  }
}

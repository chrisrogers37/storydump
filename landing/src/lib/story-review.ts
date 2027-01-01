import { INTENT_STATES, isLive, type IntentState } from "./intents";
import { exactFields, OWNER_WEB, timestamp } from "./owner-connections";

export const STORY_REVIEW_URL = OWNER_WEB + "/dashboard/story-review#";

export function isStoryReference(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

const postedEvidence = [
  "Instagram confirmation recorded",
  "API post reported by a member",
  "Posted by hand according to a member",
  "Dry run only",
  "No confirmed outcome",
] as const;

export type StoryReview = {
  state: IntentState;
  origin: "planned" | "cadence";
  scheduled_at: string;
  state_since: string;
  evidence: (typeof postedEvidence)[number] | "Needs review" | "Publishing outcome uncertain" | "Pending";
  review_url: string;
};

// Match owner_inspection's closed evidence vocabulary. Never present a
// provider confirmation on a Story outside the posted state.
function matchesEvidence(state: unknown, evidence: unknown) {
  if (typeof state !== "string" || !INTENT_STATES.some(name => name === state)) return false;
  if (state === "posted") return postedEvidence.some(text => text === evidence);
  if (state === "review_required") return evidence === "Needs review";
  if (evidence === "Publishing outcome uncertain") return true;
  return state !== "publishing_ambiguous" && evidence === (isLive(state) ? "Pending" : "No confirmed outcome");
}

export function isStoryReview(value: unknown, reference: string): value is StoryReview {
  return isStoryReference(reference)
    && exactFields(value, "state", "origin", "scheduled_at", "state_since", "evidence", "review_url")
    && value.review_url === STORY_REVIEW_URL + reference
    && (value.origin === "planned" || value.origin === "cadence")
    && timestamp(value.scheduled_at) && value.scheduled_at.endsWith("Z")
    && timestamp(value.state_since) && value.state_since.endsWith("Z")
    && matchesEvidence(value.state, value.evidence);
}

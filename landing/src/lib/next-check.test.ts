import { describe, expect, it } from "vitest";
import { describeNextCheck } from "./next-check";
import { parseReadiness } from "./readiness";
import { parseSourceMix } from "./source-mix";

const history = { source_id: "past", provider: "instagram_past_posts", enabled: true, ratio: "1", target_share: "1" };
const drive = { ...history, source_id: "folder", provider: "gdrive" };
const off = { ...history, enabled: false, ratio: "0", target_share: "0" };

function next(state: string, remedy: string | null, rows: typeof history[], counts: number[], available = true) {
  const candidates = counts.reduce((sum, n) => sum + n, 0);
  const data = {
    protocol_version: 2, mode: "equal", revision: 4, past_posts_available: available, rows,
    destinations: [{
      account_id: "account", state, remedy, candidates, eligible: 0,
      sources: rows.map((row, i) => ({ source_id: row.source_id, assignable: true, candidates: counts[i] })),
    }],
    guidance: { active: 1, ready: state === "ready" ? 1 : 0,
      intentional: state === "sources_off" ? "all_sources_off" : null, incomplete: [] },
  };
  return describeNextCheck({
    workspaceId: "workspace",
    config: {
      id: "workspace", name: "Example", state: "active", is_paused: false, paused_at: null, tz: "UTC",
      posts_per_day: 1, posting_hours_start: 12, posting_hours_end: 14, api_publishing_enabled: false,
      approval_mode: "manual", approval_ttl_minutes: null, dry_run_mode: false, repost_ttl_days: null,
      skip_ttl_days: null, caption_style: null, enable_ai_captions: null, offboarding_at: null, restorable_until: null,
      defaults: { repost_ttl_days: 1, skip_ttl_days: 1 }, created_at: "2027-01-01T12:00:00Z", updated_at: null,
    },
    account: { id: "account", state: "active", credential_status: "active", tz: null, handle: null, display_name: null,
      provider_account_ref: "example", last_posted_at: null, credential_connected_at: "2027-01-01T12:00:00Z",
      next_slot_at: "2027-01-02T12:00:00Z" },
    runway: { id: "account", handle: null, display_name: null, state: "active", posting: true, candidates, eligible: 0, verified_ready: 0,
      days_left: 0, posts_per_day: 1, low: true },
    sourceRows: [],
    mix: parseSourceMix(data), readiness: parseReadiness(data), conditions: [], intentsByState: {},
    now: new Date("2027-01-01T12:00:00Z"),
  });
}

describe("where a first Story can come from", () => {
  it("keeps an intentional Off and offers Drive without requiring a change to history", () => {
    const view = next("sources_off", null, [off], [0]);
    expect(view.details.join(" ")).toMatch(/Every source is Off.+Google Drive folder/);
    expect(view.actions.map(({ href }) => href)).toEqual([
      "/dashboard/settings?tab=general#posting-mix", "/dashboard/settings?tab=integrations",
      "/dashboard/queue", "/dashboard/settings?tab=general",
    ]);
    expect(view.checkClock?.instant).toBe("2027-01-02T12:00:00.000Z");
  });

  it("uses the existing folder remedy when there is no source and history is unavailable", () => {
    const view = next("no_assignable_source", "add_source", [], [], false);
    expect(view.actions[0]).toMatchObject({ href: "/dashboard/settings?tab=integrations" });
    expect(view.details.join(" ")).not.toMatch(/past posts|possible match/);
  });

  it("names Drive even with an Off history row, without attributing a mixed pool to it", () => {
    expect(next("ready", null, [off, drive], [0, 2]).details).toContain("2 possible matches from Google Drive.");
    expect(next("ready", null, [history, drive], [1, 1]).details).toContain("2 possible matches.");
  });

  it("allows an Instagram-only path while indexing and after a match", () => {
    for (const view of [next("indexing", null, [history], [0]), next("ready", null, [history], [1])]) {
      expect(view.actions.map(({ label }) => label)).toEqual(["Open Queue", "Check schedule"]);
      expect(view.details.join(" ")).not.toMatch(/Google Drive|Telegram/);
    }
  });
});

import { describe, expect, it } from "vitest";
import { describeNextCheck } from "./next-check";
import { parseReadiness } from "./readiness";
import { parseSourceMix } from "./source-mix";

const history: { source_id: string; provider: string; enabled: boolean; ratio: string; target_share: string; media_count?: number } = {
  source_id: "past", provider: "instagram_past_posts", enabled: true, ratio: "1", target_share: "1",
};
const drive = { ...history, source_id: "folder", provider: "gdrive" };
const off = { ...history, enabled: false, ratio: "0", target_share: "0" };

type Read = Parameters<typeof describeNextCheck>[0];
type Over = Partial<Omit<Read, "config" | "account">> & { config?: Partial<Read["config"]>; account?: Partial<Read["account"]> };

function next(
  state: string, remedy: string | null, rows: typeof history[], counts: number[], available = true,
  { config, account, ...over }: Over = {},
) {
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
      defaults: { repost_ttl_days: 1, skip_ttl_days: 1 }, created_at: "2027-01-01T12:00:00Z", updated_at: null, ...config,
    },
    account: { id: "account", state: "active", credential_status: "active", tz: null, handle: null, display_name: null,
      provider_account_ref: "example", last_posted_at: null, credential_connected_at: "2027-01-01T12:00:00Z",
      next_slot_at: "2027-01-02T12:00:00Z", ...account },
    runway: { id: "account", handle: null, display_name: null, state: "active", posting: true, candidates, eligible: 0, verified_ready: 0,
      days_left: 0, posts_per_day: 1, low: true },
    sourceRows: [],
    mix: parseSourceMix(data), readiness: parseReadiness(data), conditions: [], bindings: [{ state: "active" }], intentsByState: {},
    now: new Date("2027-01-01T12:00:00Z"), ...over,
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
    for (const [view, main] of [
      [next("indexing", null, [history], [0]), "Refresh status"],
      [next("ready", null, [history], [1]), "Choose one yourself"],
    ] as const) {
      expect(view.actions.map(({ label }) => label)).toEqual([main, "Open Queue", "Check schedule"]);
      expect(view.details.join(" ")).not.toMatch(/Google Drive|Telegram/);
    }
  });
});

describe("without past posts to use", () => {
  const FOLDER = { href: "/dashboard/settings?tab=integrations", label: "Add a Drive folder" };
  const nothing = { ...history, media_count: 0 };
  const none = (...rows: typeof history[]) => next("zero_eligible", "add_source", rows, rows.map(() => 0));

  it("says that there are none, and asks for a folder first", () => {
    const { details, actions } = none(nothing);
    expect(details[0]).toBe("This account has no past posts to reuse. To get Stories, add a Google Drive folder with photos or videos.");
    expect(details.join(" ")).not.toMatch(/so far|in the Library yet/);
    expect(actions[0]).toEqual({ ...FOLDER, label: "Add a Drive folder for This account" });
  });

  it("doesn't ask for a folder where there is one, nor say none while the Library has some", () => {
    const folderOff = { ...drive, enabled: false, ratio: "0", target_share: "0" };
    for (const view of [none(nothing, folderOff), none(nothing, drive), none({ ...nothing, media_count: 3 })]) {
      expect(view.details[0]).toBe("No matches found so far.");
    }
  });
});

describe("while nothing waits", () => {
  const LEAD = "Nothing is waiting. The next check is Saturday, Jan 2, 2027 at 12:00 PM UTC.";
  const ready = (over?: Over) => next("ready", null, [history], [3], true, over);

  it("says when to come back, and offers the Library with what this account can use", () => {
    const view = ready();
    expect(view.details.slice(0, 3)).toEqual([
      LEAD,
      "If the check finds something, your Story waits in the Queue. Storydump sends no email when a Story arrives, so come back then.",
      "3 possible matches from past posts.",
    ]);
    expect(view.actions[0]).toEqual({ href: "/dashboard/media?account=account&show=usable", label: "Choose one yourself" });
    // The time stands in the first line, once.
    expect(view.details.join(" ").match(/Jan 2, 2027/g)).toHaveLength(1);
    expect(view.checkClock?.instant).toBe("2027-01-02T12:00:00.000Z");
  });

  it("says how long the Story will wait, from the server's limit", () => {
    const defaults = { repost_ttl_days: 1, skip_ttl_days: 1, approval_ttl_minutes: 1440 };
    expect(ready({ config: { defaults } }).details[1]).toBe(
      "If the check finds something, your Story waits in the Queue for 24 hours, then it expires. Storydump sends no email when a Story arrives, so come back within that time.",
    );
    expect(ready({ config: { defaults, approval_ttl_minutes: 120, api_publishing_enabled: true } }).details[1]).toBe(
      "If a Story needs your decision, it waits in the Queue for 2 hours, then it expires. Storydump sends no email when a Story arrives.",
    );
  });

  it("says until when the first waiting Story waits", () => {
    const { details, actions } = ready({
      intentsByState: { awaiting_approval: 2, scheduled: 1 }, firstWaitsUntil: "2027-01-02T09:30:00+00:00",
    });
    expect(details[0]).toMatch(/^2 Stories wait for your decision in the Queue\. The first one expires on Sat, Jan 2 at 9:30 AM UTC\./);
    expect(actions[0].label).toBe("Open Queue");
    // Planned ones alone wait for nobody.
    expect(ready({ intentsByState: { scheduled: 1 }, firstWaitsUntil: null }).details[0]).toBe("Check current Story activity in Queue.");
  });

  it.each([
    ["none was ever linked", []],
    ["the only one is gone", [{ state: "revoked" }]],
  ])("offers a Telegram group once while no chat is linked: %s", (_case, bindings) => {
    const { details, actions } = ready({ bindings });
    expect(details[2]).toBe("To get a message when a Story waits, add a Telegram group.");
    expect(actions.map(({ label }) => label)).toEqual(["Choose one yourself", "Open Telegram settings", "Open Queue", "Check schedule"]);
    // Only while the next check is what is waited for.
    expect(JSON.stringify(ready({ bindings, intentsByState: { awaiting_approval: 1 } }))).not.toContain("Telegram");
    expect(JSON.stringify(ready({ bindings: [...bindings, { state: "active" }] }))).not.toContain("Telegram");
  });

  it.each([true, null])("doesn't call back someone whose rule may approve: direct publishing %j", (api_publishing_enabled) => {
    const { details } = ready({ config: { api_publishing_enabled } });
    expect(details.slice(0, 2)).toEqual([
      LEAD,
      "If a Story needs your decision, it waits in the Queue. Storydump sends no email when a Story arrives.",
    ]);
  });

  it.each<[string, () => ReturnType<typeof next>, string]>([
    ["a Story waits", () => ready({ intentsByState: { awaiting_approval: 1 } }), "Open Queue"],
    ["something needs attention", () => ready({ conditions: [{ key: "c", text: "Broken.", href: "/fix", action: "Fix it" }] }), "Fix it"],
    ["the workspace is paused", () => ready({ config: { is_paused: true } }), "Check schedule"],
    ["the time is not known", () => ready({ account: { next_slot_at: null } }), "Refresh status"],
    ["nothing matches", () => next("zero_eligible", "review_policy", [history], [0]), "Review This account's past-posts settings"],
  ])("leaves the first words to the rest when %s", (_case, view, main) => {
    const { details, actions } = view();
    expect(details.join(" ")).not.toMatch(/Nothing is waiting|Storydump sends no email/);
    expect(actions[0].label).toBe(main);
  });

  // The Queue is empty then.
  it.each([
    "ready", "indexing", "stalled", "zero_eligible", "sources_off", "no_assignable_source", "needs_connection",
    "needs_reconnect", "inactive", "error",
  ])("never leads to the Queue from %s", (state) => {
    const { actions } = next(state, null, [history], [state === "ready" ? 1 : 0]);
    expect(actions[0].href).not.toBe("/dashboard/queue");
    expect(actions.map(({ href }) => href)).toContain("/dashboard/queue");
  });
});

/**
 * Where the overview puts its condition panel, and that a failed read renders
 * the unavailable state instead of it (the rule is stated on
 * `ConditionsPanel`). The page, an async server component, is called directly
 * with its two doors mocked — the session guard and the target fetch — and the
 * returned element tree is read without rendering it (`environment: "node"`).
 *
 * Every test of the overview page alone uses this one harness: `answer()` is the
 * single table of the reads the page makes, so a read the page adds is answered
 * in one place rather than in copies that drift apart. `being-deleted.test.tsx`
 * draws the page in the real layout, beside Settings, from a table of its own.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps, ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const { workspaceFetch, viewer, resolveEntrySession } = vi.hoisted(() => ({
  workspaceFetch: vi.fn(),
  viewer: { role: "admin" },
  resolveEntrySession: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/page-guards", () => ({
  requireWorkspacePage: async () => ({
    workspaceId: "ws-1",
    context: { userId: "person", workspaceId: "ws-1", name: "WS", role: viewer.role, state: "active" },
    session: { workspaces: [{ id: "ws-1", name: "WS", role: viewer.role, state: "active" }] },
  }),
}));
vi.mock("@/lib/entry-session", () => ({ resolveEntrySession }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));

import DashboardPage from "./page";
import { WorkspaceContextBoundary, WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { AnalyticsCards } from "@/components/dashboard/analytics-cards";
import { ConditionsPanel } from "@/components/dashboard/conditions-panel";
import { LiveOverview } from "@/components/dashboard/live-overview";
import { PostingMixCard, SourcePostingMixCard } from "@/components/dashboard/posting-mix-card";
import { RecentActivity } from "@/components/dashboard/recent-activity";
import { RunwayCard } from "@/components/dashboard/runway-card";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import type { Condition, SetupStep } from "@/lib/conditions";
import type { FolderMix, SourceShares } from "@/lib/dashboard-payloads";
import type { RunwayRow } from "@/lib/runway";

/** Depth-first walk of a returned tree, children flattened. */
function* walk(node: ReactNode): Generator<ReactElement> {
  if (node === null || node === undefined || typeof node !== "object") return;
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  const el = node as ReactElement<{ children?: ReactNode }>;
  yield el;
  yield* walk(el.props?.children);
}

const ok = (data: unknown) => ({ ok: true, data });
const DOWN = { ok: false, status: 503, error: "http_503" };

/**
 * Every read the page makes, by its name (`readOf`). `answer()`'s table must
 * answer each (a `Record` over them) and the failed-read cases run over all of
 * them, so a read listed here is both answered and failed.
 */
const READS = [
  "stats",
  "intents",
  "expired",
  "accounts",
  "sources",
  "bindings",
  "category-mix",
  "runway",
  "config",
] as const;
type Read = (typeof READS)[number];

/**
 * A read's name: the first segment of its path, `config` for the workspace's
 * own empty path, and `expired` for the newest Stories that expired.
 */
const readOf = (path: string) =>
  (path.startsWith("intents?state=expired&") ? "expired" : path.split(/[?/]/)[0] || "config") as Read;

const STATS = {
  intents_by_state: { review_required: 2, scheduled: 3 },
  recent: { days: 14, posted: 6, failed: 0, skipped: 0, rejected: 0 },
  media_by_state: {},
  media_never_posted: 0,
  media_by_category: {},
  posted_by_source: {},
  posts_by_day: [],
  accounts: 1,
  sources: 1,
};

const RUNWAY = {
  // Not the server's default, so a level hardcoded in the page cannot pass.
  below_days: 5,
  accounts: [
    {
      id: "a1",
      handle: "storyco",
      display_name: null,
      state: "active",
      posting: true,
      posts_per_day: 3,
      eligible: 14,
      // Whole days of 14 files at 3 a day, counted down on the server.
      days_left: 4,
      low: true,
    },
  ],
};

/** Answer each read by its name (`readOf`); `overrides` replaces one. */
function answer(overrides: Partial<Record<Read, unknown>> = {}) {
  const table: Record<Read, unknown> = {
    stats: ok(STATS),
    "category-mix": ok({ rows: [] }),
    intents: ok({ intents: [], limit: 10 }),
    expired: ok({ intents: [], limit: 1 }),
    accounts: ok({
      accounts: [
        {
          id: "a1",
          provider_account_ref: "manual:storyco",
          handle: "storyco",
          display_name: null,
          state: "reauth_required",
          next_slot_at: null,
          last_posted_at: null,
          credential_status: "active",
          credential_connected_at: null,
        },
      ],
    }),
    sources: ok({ sources: [] }),
    bindings: ok({ bindings: [] }),
    runway: ok({ below_days: 5, accounts: [] }),
    config: ok({ tz: "America/New_York" }),
    ...overrides,
  };
  workspaceFetch.mockImplementation(async (path: string) => {
    const read = readOf(path);
    if (!(read in table)) throw new Error(`unexpected read: ${path}`);
    return table[read];
  });
}

/** What the page hands its condition panel. */
async function panelOf() {
  const panel = [...walk(await DashboardPage())].find((el) => el.type === ConditionsPanel);
  return panel!.props as ComponentProps<typeof ConditionsPanel>;
}

beforeEach(() => {
  workspaceFetch.mockReset();
  viewer.role = "admin";
});

describe("the overview's condition panel", () => {
  it("renders first, above the analytics, from what the reads describe", async () => {
    answer();
    const tree = await DashboardPage();
    const elements = [...walk(tree)];

    const panel = elements.find((el) => el.type === ConditionsPanel);
    expect(panel, "the overview renders no condition panel").toBeDefined();
    const { conditions } = panel!.props as { conditions: Condition[] };
    expect(conditions.map((c) => c.key)).toEqual(["account:a1", "review_required"]);

    const cards = elements.findIndex((el) => el.type === AnalyticsCards);
    expect(cards).toBeGreaterThan(-1);
    expect(elements.indexOf(panel!)).toBeLessThan(cards);
  });

  it("reads the accounts and sources lists for it", async () => {
    answer();
    await DashboardPage();
    const paths = workspaceFetch.mock.calls.map(([path]) => path);
    expect(paths).toContain("accounts");
    expect(paths).toContain("sources");
  });

  it("hands the panel the first missing setup step from the same reads", async () => {
    answer({ accounts: ok({ accounts: [] }), stats: ok({ ...STATS, intents_by_state: {} }) });
    const panel = [...walk(await DashboardPage())].find(
      (el) => el.type === ConditionsPanel,
    );
    const { conditions, setupStep } = panel!.props as {
      conditions: Condition[];
      setupStep: SetupStep | null;
    };
    expect(conditions).toEqual([]);
    expect(setupStep?.number).toBe(1);
    expect(setupStep?.href).toBeDefined();
  });

  it("a member's setup step waits on an admin, with no button", async () => {
    viewer.role = "member";
    try {
      answer({ accounts: ok({ accounts: [] }), stats: ok({ ...STATS, intents_by_state: {} }) });
      const panel = [...walk(await DashboardPage())].find(
        (el) => el.type === ConditionsPanel,
      );
      const { setupStep } = panel!.props as { setupStep: SetupStep | null };
      expect(setupStep?.title).toBe("Waiting on an admin to connect Instagram");
      expect(setupStep?.href).toBeUndefined();
    } finally {
      viewer.role = "admin";
    }
  });

  it("a set-up workspace hands it no setup step", async () => {
    answer({
      sources: ok({
        sources: [{ id: "s1", provider: "gdrive", state: "active", folder_ref: "f1", folder_name: "events", removed: false }],
      }),
    });
    const panel = [...walk(await DashboardPage())].find(
      (el) => el.type === ConditionsPanel,
    );
    expect((panel!.props as { setupStep: SetupStep | null }).setupStep).toBeNull();
  });

  it.each(READS)(
    "a failed %s read is the unavailable state — never an all-clear",
    async (read) => {
      answer({ [read]: DOWN });
      const elements = [...walk(await DashboardPage())];
      expect(elements.some((el) => el.type === RouterUnavailable)).toBe(true);
      expect(elements.some((el) => el.type === ConditionsPanel)).toBe(false);
      expect(elements.some((el) => el.type === RunwayCard)).toBe(false);
    },
  );
});

describe("a workspace whose Stories no longer go out", () => {
  const FOLDER = { id: "s1", provider: "gdrive", state: "active", folder_name: "Event photos", removed: false };

  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-23T14:00:00Z") }); });
  afterEach(() => { vi.useRealTimers(); });

  const MISSED = { count: 4, since: "2026-12-19T14:00:00Z" };

  /** Posted on December 18, expired since, the group gone and the folder late. Nothing it holds is broken. */
  function stopped(overrides: Parameters<typeof answer>[0] = {}) {
    answer({
      stats: ok({ ...STATS, intents_by_state: { posted: 9, expired: 4, awaiting_approval: 1 }, expired_unanswered: MISSED }),
      runway: ok(RUNWAY),
      accounts: ok({ accounts: [{ id: "a1", handle: "storyco", display_name: null, state: "active", credential_status: "active" }] }),
      intents: ok({ intents: [{ id: "i1", state: "posted", published_via: "api", file_name: "Example photo", entered_state_at: "2026-12-18T14:00:00Z" }] }),
      expired: ok({ intents: [{ id: "i2", state: "expired", published_via: "api", entered_state_at: "2026-12-22T14:00:00Z" }] }),
      bindings: ok({ bindings: [{ id: "b1", channel: "telegram_group", state: "revoked" }] }),
      sources: ok({ sources: [{ ...FOLDER, last_sync_success_at: "2026-12-20T14:00:00Z", next_sync_at: "2026-12-24T02:00:00Z" }] }),
      config: ok({ tz: "America/New_York", is_paused: false, dry_run_mode: false, api_publishing_enabled: true }),
      ...overrides,
    });
  }
  const drawn = async () => renderToStaticMarkup((await DashboardPage()).props.children).replaceAll("&#x27;", "'");

  it.each<[string, boolean]>([["owner", true], ["admin", true], ["member", false]])(
    "says so to its %s in the all-clear's place, and leads each to what they can do",
    async (role, mayAddGroup) => {
      viewer.role = role;
      stopped();
      const html = await drawn();
      expect(html).not.toContain("Nothing needs your attention");
      expect(html).toMatch(/4 Stories expired since Saturday, none was posted\..+href="\/dashboard\/queue"/);
      expect(html).toMatch(/Event photos hasn't synced since Sunday, Dec 20, 2026\..+href="\/dashboard\/settings\?tab=integrations"/);
      expect(html.includes("No Telegram group any more.")).toBe(mayAddGroup);
      expect(html.includes('href="/dashboard/settings?tab=connections#telegram"')).toBe(mayAddGroup);
    },
  );

  it("says it before what is broken", async () => {
    stopped({ stats: ok({ ...STATS, expired_unanswered: MISSED }) });
    expect((await panelOf()).conditions.map(({ key }) => key))
      .toEqual(["posting_stopped", "telegram_group", "source:s1", "review_required"]);
  });

  it("keeps the all-clear while no Story expires and the folder syncs", async () => {
    stopped({
      expired: ok({ intents: [] }),
      sources: ok({ sources: [{ ...FOLDER, last_sync_success_at: "2026-12-23T10:00:00Z", next_sync_at: "2026-12-23T16:00:00Z" }] }),
    });
    expect(await drawn()).toContain("Nothing needs your attention");
  });
});

describe("the overview's mix card", () => {
  it("plans from the category-mix read and shares from stats", async () => {
    answer({
      stats: ok({ ...STATS, posted_by_source: { s1: 3, s2: 1 } }),
      "category-mix": ok({
        rows: [
          { source_id: "s1", provider: "gdrive", name: "events", state: "active", media_count: 8, ratio: 0.5, effective: 50 },
          { source_id: "s2", provider: "gdrive", name: "tips", state: "active", media_count: 2, ratio: 0.5, effective: 50 },
        ],
      }),
    });
    const card = [...walk(await DashboardPage())].find(
      (el) => el.type === PostingMixCard,
    );
    expect(card, "the overview renders no mix card").toBeDefined();
    const { mix } = card!.props as { mix: FolderMix };
    expect(mix.folders.map((f) => [f.name, f.planned, f.posted])).toEqual([
      ["events", 50, 75],
      ["tips", 50, 25],
    ]);
    expect(workspaceFetch.mock.calls.map(([path]) => path)).toContain(
      "category-mix",
    );
  });
});

describe("the overview's recent activity", () => {
  const zoneOf = async () => {
    const list = [...walk(await DashboardPage())].find((el) => el.type === RecentActivity);
    expect(list, "the overview renders no recent activity").toBeDefined();
    return (list!.props as { tz: string }).tz;
  };

  it("reads its times in the workspace's zone (#1511)", async () => {
    answer();
    expect(await zoneOf()).toBe("America/New_York");
  });

  it("reads them in UTC for a workspace with no zone set", async () => {
    answer({ config: ok({ tz: null }) });
    expect(await zoneOf()).toBe("UTC");
  });

  it.each<[string, Read]>([
    ["outcomes", "intents"],
    ["expired Stories", "expired"],
  ])("asks for the newest %s first (#1633)", async (_, read) => {
    // The API sorts soonest first unless asked, and would send the ten oldest.
    answer();
    await DashboardPage();
    const paths = workspaceFetch.mock.calls.map(([path]) => path as string).filter((path) => readOf(path) === read);
    expect(paths).toHaveLength(1);
    expect(new URLSearchParams(paths[0].split("?")[1]).get("order")).toBe("desc");
  });

  it("lists what expired among the other outcomes, the ten newest of both", async () => {
    const story = (id: string, state: string, hour: number) =>
      ({ id, state, entered_state_at: `2026-12-22T${String(hour).padStart(2, "0")}:00:00.123456Z` });
    answer({
      intents: ok({ intents: [story("p1", "posted", 20), ...Array.from({ length: 9 }, (_, i) => story(`s${i}`, "skipped", 9 - i))] }),
      expired: ok({ intents: [story("e1", "expired", 21), story("e2", "expired", 12)] }),
    });
    const list = [...walk(await DashboardPage())].find((el) => el.type === RecentActivity);
    const items = (list!.props as ComponentProps<typeof RecentActivity>).items;
    expect(items.map(({ id }) => id)).toEqual(["e1", "p1", "e2", "s0", "s1", "s2", "s3", "s4", "s5", "s6"]);
  });

  it.each([
    [{ awaiting_approval: 1 }, true],
    [{ review_required: 1 }, true],
    [{ awaiting_approval: 0, scheduled: 3, publishing: 1 }, false],
    [{}, false],
  ])("knows whether a Story waits for somebody, from %j", async (intents_by_state, waiting) => {
    answer({ stats: ok({ ...STATS, intents_by_state }) });
    const list = [...walk(await DashboardPage())].find((el) => el.type === RecentActivity);
    expect((list!.props as { waiting: boolean }).waiting).toBe(waiting);
  });
});

describe("the overview's runway card", () => {
  it("renders each account's days left, below the analytics", async () => {
    answer({ runway: ok(RUNWAY) });
    const elements = [...walk(await DashboardPage())];

    const card = elements.find((el) => el.type === RunwayCard);
    expect(card, "the overview renders no runway card").toBeDefined();
    const { rows, belowDays } = card!.props as {
      rows: RunwayRow[];
      belowDays: number;
    };
    expect(belowDays).toBe(5);
    expect(rows).toEqual([
      {
        key: "a1",
        name: "storyco",
        headline: "About 4 days",
        detail: "14 files at 3 a day",
        low: true,
      },
    ]);

    const cards = elements.findIndex((el) => el.type === AnalyticsCards);
    expect(cards).toBeGreaterThan(-1);
    expect(elements.indexOf(card!)).toBeGreaterThan(cards);
  });

  it("reads the runway once, by its own path", async () => {
    answer({ runway: ok(RUNWAY) });
    await DashboardPage();
    const paths = workspaceFetch.mock.calls.map(([path]) => path);
    expect(paths.filter((path) => path === "runway")).toHaveLength(1);
  });
});

/**
 * A converted workspace (#1644): the category-mix read is protocol 2,
 * which carries each account's readiness and target shares as decimal
 * strings. The overview guides setup by the readiness and draws sources, not
 * folders.
 */
describe("a converted workspace's overview (protocol 2)", () => {
  const IG = "22222222-2222-4222-8222-222222222222";
  const DRIVE = "33333333-3333-4333-8333-333333333333";
  const CONVERTED = {
    protocol_version: 2,
    revision: 8,
    mode: "custom",
    supported_actions: ["reset_equal", "set_enabled", "save_custom"],
    conversion: { state: "complete", kind: "explicit_preserved" },
    past_posts_available: true,
    rows: [
      {
        source_id: IG,
        provider: "instagram_past_posts",
        state: "active",
        origin_account_id: "a1",
        origin_handle: "example_handle",
        name: "example_handle",
        enabled: true,
        ratio: "1",
        target_share: "1",
        media_count: 700,
        indexed: 680,
      },
      {
        source_id: DRIVE,
        provider: "gdrive",
        state: "active",
        origin_account_id: null,
        origin_handle: null,
        name: "Event photos",
        enabled: false,
        ratio: "0",
        target_share: "0",
        media_count: 40,
        indexed: null,
      },
    ],
    destinations: [
      {
        account_id: "a1",
        handle: "example_handle",
        display_name: null,
        state: "indexing",
        tone: "progress",
        partial_coverage: false,
        candidates: 0,
        eligible: 0,
        leading_exclusion: null,
        remedy: null,
        sources: [],
      },
    ],
    guidance: {
      active: 1,
      ready: 0,
      intentional: null,
      incomplete: [{ account_id: "a1", state: "indexing", remedy: null }],
    },
    reset_explanation: null,
  };

  it("guides setup by the server's readiness, with no Drive step", async () => {
    answer({ "category-mix": ok(CONVERTED), stats: ok({ ...STATS, intents_by_state: {} }) });
    const { setupStep, readiness } = await panelOf();
    expect(setupStep).toBeNull();
    expect(readiness?.title).toBe("0 of 1 account ready");
    expect(readiness?.lines.map((l) => [l.name, l.badges[0]])).toEqual([
      ["@example_handle", { label: "Indexing", tone: "progress" }],
    ]);
  });

  it("keeps row existence, and no readiness, for protocol 1", async () => {
    answer({ stats: ok({ ...STATS, intents_by_state: {} }) });
    const { setupStep, readiness } = await panelOf();
    expect(readiness).toBeNull();
    expect(setupStep?.title).toBe("Connect Google Drive and pick a folder");
  });

  it("draws sources with their target shares, never NaN, and an Off source as Off", async () => {
    answer({ "category-mix": ok(CONVERTED), stats: ok({ ...STATS, posted_by_source: { [IG]: 3, [DRIVE]: 1 } }) });
    const elements = [...walk(await DashboardPage())];
    expect(elements.some((el) => el.type === PostingMixCard)).toBe(false);
    const card = elements.find((el) => el.type === SourcePostingMixCard);
    const { mix } = card!.props as { mix: SourceShares };
    expect(mix.sources.map((s) => [s.title, s.subtitle, s.target, s.posted])).toEqual([
      ["Instagram past posts", "@example_handle · Instagram", "100%", 75],
      ["Event photos", "Google Drive", "Off", 25],
    ]);
    expect(JSON.stringify(mix)).not.toContain("NaN");
  });

  it.each([[[], "Connect your Instagram account to get started"], [undefined, null]])(
    "hands the mix card the way to an account only while there is none",
    async (accounts, title) => {
      answer({
        "category-mix": ok({ ...CONVERTED, rows: [], destinations: [] }),
        ...(accounts && { accounts: ok({ accounts }) }),
      });
      const card = [...walk(await DashboardPage())].find((el) => el.type === SourcePostingMixCard);
      expect((card!.props as { connect: SetupStep | null }).connect?.title ?? null).toBe(title);
    },
  );

  it("says it cannot read a mix of a protocol it does not know, rather than drawing it as folders", async () => {
    answer({ "category-mix": ok({ protocol_version: 3, rows: [] }) });
    const elements = [...walk(await DashboardPage())];
    expect(elements.some((el) => el.type === PostingMixCard)).toBe(false);
    const card = elements.find((el) => el.type === SourcePostingMixCard);
    expect((card!.props as { mix: SourceShares | null }).mix).toBeNull();
  });

  it("explains a runway row the readiness says is not ready", async () => {
    answer({ "category-mix": ok(CONVERTED), runway: ok(RUNWAY) });
    const card = [...walk(await DashboardPage())].find((el) => el.type === RunwayCard);
    const { rows } = card!.props as { rows: RunwayRow[] };
    expect(rows[0].note).toBe(
      "Indexing @example_handle's past posts. Matching posts appear as indexing continues.",
    );
  });

  /** The post the server names among those that match, as the mix read sends it. */
  const MATCH = {
    media_item_id: "m1",
    file_name: "Instagram post",
    media_kind: "image",
    has_thumbnail: true,
    thumbnail_version: "g1.3",
    provenance: {
      provider: "instagram_past_posts",
      origin_handle: "example_handle",
      original_at: "2020-10-01T01:00:00+00:00",
      slide: null,
    },
  };

  function scheduledOwner({
    config = {},
    destinations = {},
    account = {},
    runway = {},
    stats = {},
    mix = {},
    sources = [],
    reads = {},
  }: {
    config?: Record<string, unknown>;
    destinations?: Record<string, unknown>;
    account?: Record<string, unknown>;
    runway?: Record<string, unknown>;
    stats?: Record<string, number>;
    mix?: Record<string, unknown>;
    sources?: Record<string, unknown>[];
    reads?: Parameters<typeof answer>[0];
  } = {}) {
    viewer.role = "owner";
    answer({
      stats: ok({ ...STATS, intents_by_state: stats }),
      config: ok({
        id: "ws-1", name: "Example studio", state: "active", tz: "America/New_York",
        is_paused: false, api_publishing_enabled: false, dry_run_mode: false, ...config,
      }),
      accounts: ok({
        accounts: [{
          id: "a1", handle: "example_handle", state: "active", credential_status: "active", tz: null,
          next_slot_at: "2026-12-16T14:00:00+00:00", ...account,
        }],
      }),
      runway: ok({
        ...RUNWAY,
        accounts: [{ ...RUNWAY.accounts[0], eligible: 0, candidates: 1, verified_ready: 0, ...runway }],
      }),
      "category-mix": ok({
        ...CONVERTED,
        destinations: [{
          ...CONVERTED.destinations[0], state: "ready", tone: "active", partial_coverage: true,
          candidates: 1,
          possible_match: MATCH,
          sources: [{ source_id: IG, assignable: true, candidates: 1, oldest_observed_at: "2020-10-01T00:00:00Z" }],
          ...destinations,
        }],
        guidance: { active: 1, ready: 1, intentional: null, incomplete: [] },
        ...mix,
      }),
      sources: ok({ sources }),
      ...reads,
    });
  }

  async function rendered() {
    // Set Date only. The clock for this snapshot is entirely synthetic.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-15T14:00:00Z"));
    try {
      const page = await DashboardPage();
      expect(page.type).toBe(WorkspacePageScope);
      expect(page.props.scope.workspaceId).toBe("ws-1");
      return renderToStaticMarkup(
        <WorkspaceContextBoundary scope={page.props.scope}>{page}</WorkspaceContextBoundary>,
      ).replaceAll("&#x27;", "'");
    } finally {
      vi.useRealTimers();
    }
  }

  const TIME = "Wednesday, Dec 16, 2026 at 9:00 AM EST (UTC-05:00)";
  const CHECK = `Next scheduled check is ${TIME}. A check may find nothing to review.`;
  /** The same time in the first line, while nothing waits and something matches. */
  const LEAD = `Nothing is waiting. The next check is ${TIME}.`;

  it("routes the owner to the matching workspace controls", async () => {
    scheduledOwner({ destinations: { state: "needs_connection", remedy: "connect", candidates: 0 } });
    const { nextCheck } = await panelOf();
    expect(nextCheck?.workspaceId).toBe("ws-1");
    expect(nextCheck?.actions).toEqual(expect.arrayContaining([
      { label: "Open Queue", href: "/dashboard/queue" },
      { label: "Check schedule", href: "/dashboard/settings?tab=general" },
      { label: "Connect @example_handle", href: "/dashboard/settings?tab=accounts" },
    ]));
  });

  it("shows possible and verified supply once, with a conditional local check", async () => {
    scheduledOwner();
    const html = await rendered();
    expect(html).toContain("Next step for Example studio");
    expect(html).toContain("0.4/day avg over 14 days");
    expect(html).not.toContain("No posting window yet");
    expect(html).toContain("1 possible match from past posts.");
    expect(html).toContain("No files verified yet.");
    expect(html).toContain("Past-post coverage is partial.");
    expect(html).toContain("Oldest post indexed so far: October 1, 2020.");
    expect(html).toContain(LEAD);
    expect(html).toContain("Storydump sends no email when a Story arrives, so come back then.");
    expect(html).toContain("Direct publishing is off for new approvals.");
    // The main button stands right under the first line. The empty Queue is no way on.
    expect([...html.matchAll(/<button[^>]*>([^<]+)</g)].map(([, label]) => label).slice(0, 4))
      .toEqual(["Choose one yourself", "Open Telegram settings", "Open Queue", "Check schedule"]);
    // No chat is linked to this workspace.
    expect(html).toContain("To get a message when a Story waits, add a Telegram group.");
    expect(html).not.toMatch(/No content left|matching post|accounts? ready/);
    // The days that is good for, with the same count. No chat is there to be told.
    expect(html).toContain("Content left");
    expect(html).toContain("1 file at 3 a day");
    expect(html).not.toContain("are told once");
    expect(workspaceFetch.mock.calls.map(([path, workspace]) =>
      [readOf(path), workspace],
    ).sort()).toEqual(READS.map((path) => [path, "ws-1"]).sort());
  });

  it("tells the owner in the next step that posting has stopped, with the ways on", async () => {
    scheduledOwner({ reads: {
      intents: ok({ intents: [{ id: "i1", state: "posted", published_via: "manual", file_name: "Example photo", entered_state_at: "2026-12-10T14:00:00Z" }] }),
      expired: ok({ intents: [{ id: "i2", state: "expired", published_via: "api", entered_state_at: "2026-12-14T14:00:00Z" }] }),
      stats: ok({ ...STATS, intents_by_state: {}, expired_unanswered: { count: 9, since: "2026-12-11T20:00:00Z" } }),
      bindings: ok({ bindings: [{ id: "b1", channel: "telegram_group", state: "revoked" }] }),
    } });
    const html = await rendered();
    // Direct publishing is off here, so what is known is what was marked.
    expect(html).toContain("9 Stories expired since Friday, none was marked as posted. Stories wait in the Queue for an answer, then expire.");
    expect(html).toContain("No Telegram group any more. Nobody is told when a Story waits.");
    expect(html).toContain(">Open Queue</button>");
    expect(html).toContain(">Open Telegram settings</button>");
  });

  it("shows one possible match, whose it is and its day, and says it is not chosen", async () => {
    scheduledOwner({ destinations: { candidates: 42 }, runway: { candidates: 42 } });
    const html = await rendered();
    expect(html).toContain("42 possible matches.");
    expect(html).toContain(">One possible match<");
    // 1 AM UTC on October 1 is still September 30 on the workspace's clock.
    expect(html).toContain(">From @example_handle · Instagram, posted Sep 30, 2020<");
    expect(html).toContain("Not a chosen Story. The schedule picks a post when a check is due, and checks its media then.");
    // Nothing is asked of Instagram until the picture is near the screen.
    expect(html).toContain('data-preview-phase="idle"');
    expect(html).not.toContain("<img");
    // With no zone on file the day is UTC's.
    scheduledOwner({ config: { tz: null } });
    expect(await rendered()).toContain("posted Oct 1, 2020</p>");
  });

  it.each([undefined, null, { ...MATCH, thumbnail_version: null }])(
    "shows the count alone when no post is named: %j",
    async (possible_match) => {
      scheduledOwner({ destinations: { possible_match } });
      const html = await rendered();
      expect(html).toContain("1 possible match from past posts.");
      expect(html).not.toContain("One possible match");
    },
  );

  it("shows a verified file without promising selection or days", async () => {
    scheduledOwner({ destinations: { eligible: 1 }, runway: { eligible: 1, verified_ready: 1 } });
    const html = await rendered();
    expect(html).toContain("1 file verified for selection.");
    expect(html).toContain(LEAD);
    expect(html).not.toContain("No files verified yet");
  });

  it.each([["no Drive folder", 1], ["a Drive folder", 0]])("shows timing and the remedy while zero candidates qualify, with %s", async (_, offered) => {
    scheduledOwner({
      destinations: { state: "zero_eligible", candidates: 0, remedy: "review_policy",
        leading_exclusion: { reason: "too_recent", count: 2 },
        sources: [{ source_id: IG, assignable: true, candidates: 0, first_old_enough_on: "2027-03-04" }] },
      runway: { candidates: 0 },
      mix: { rows: CONVERTED.rows.filter((row) => !offered || row.source_id !== DRIVE) },
    });
    const html = await rendered();
    expect(html).toContain("No matches found so far.");
    expect(html).toContain("2 items are left out because");
    expect(html).toContain("The first one is old enough to match on March 4, 2027.");
    expect(html).not.toContain("possible match");
    expect(html).toContain(">Review @example_handle's past-posts settings</button>");
    expect(html.split("To get a Story sooner, lower the minimum age or add a Google Drive folder.")).toHaveLength(offered + 1);
    expect(html.split(">Add a Drive folder</button>")).toHaveLength(offered + 1);
    expect(html).toContain(CHECK);
  });

  it.each<[string, { folder?: object; row?: object; posts?: object }, string | null]>([
    ["a folder is in its first sync", { folder: { last_sync_success_at: null } }, "Event photos: No sync has completed yet."],
    ["a folder is paused", { folder: { state: "paused" } }, "Event photos: Paused."],
    ["its sources are empty", {}, "Nothing from the sources that are on is in the Library yet."],
    ["only a folder that is Off was never synced", { folder: { last_sync_success_at: null }, row: { enabled: false } }, "Nothing from the sources that are on is in the Library yet."],
    ["only a source that is Off holds items", { row: { enabled: false, media_count: 40 } }, "Nothing from the sources that are on is in the Library yet."],
    ["a source holds items", { row: { media_count: 40 } }, null],
    ["the past posts were not all read", { posts: { partial_coverage: true } }, null],
  ])("says why nothing matches when %s", async (_, { folder, row, posts }, reason) => {
    scheduledOwner({
      destinations: {
        state: "zero_eligible", candidates: 0, partial_coverage: false,
        sources: [{ source_id: IG, assignable: true, ...posts }, { source_id: DRIVE, assignable: true }],
      },
      runway: { candidates: 0 },
      mix: { rows: CONVERTED.rows.map((r) => ({ ...r, enabled: true, media_count: 0, ...(r.source_id === DRIVE && row) })) },
      sources: [
        // A past-posts source has no last sync, whatever has been read of it.
        { id: IG, provider: "instagram_past_posts", state: "active", folder_name: null, last_sync_success_at: null },
        {
          id: DRIVE, provider: "gdrive", state: "active", folder_name: "Event photos",
          last_sync_success_at: "2026-12-01T00:00:00Z", ...folder,
        },
      ],
    });
    const { nextCheck } = await panelOf();
    const said = nextCheck!.details.filter((line) => /^Event photos|in the Library yet/.test(line));
    expect(said).toEqual(reason ? [reason] : []);
    expect(nextCheck!.details[0]).toBe("No matches found so far.");
  });

  it.each([["no Drive folder", 1], ["a Drive folder", 0]])("says the day it goes on once everything was used, with %s", async (_, offered) => {
    scheduledOwner({
      destinations: { state: "zero_eligible", candidates: 0, partial_coverage: false, possible_match: null, remedy: null,
        leading_exclusion: { reason: "locked", count: 22 }, next_free_on: "2027-01-25",
        sources: [{ source_id: IG, assignable: true, candidates: 0 }] },
      runway: { candidates: 0, days_left: 0 },
      mix: { rows: CONVERTED.rows.filter((row) => !offered || row.source_id !== DRIVE) },
    });
    const html = await rendered();
    expect(html).toContain("Nothing is free to post right now. The next one is free on January 25, 2027.");
    expect(html).toContain("22 items are left out because they were posted recently");
    expect(html).not.toContain("No matches found so far.");
    expect(html.split("To go on sooner, add a Google Drive folder.")).toHaveLength(offered + 1);
    expect(html.split(">Add a Drive folder</button>")).toHaveLength(offered + 1);
    expect(html).toContain("No content left · 3 a day");
    // Once, in the next step: the card beside it has the figure alone.
    expect(html.split("January 25, 2027")).toHaveLength(2);
  });

  it("opens the Library while nothing qualifies because it is locked", async () => {
    scheduledOwner({
      destinations: { state: "zero_eligible", candidates: 0, leading_exclusion: { reason: "locked", count: 3 } },
      runway: { candidates: 0 },
    });
    expect(await rendered()).toContain(">Open the Library</button>");
  });

  it.each([
    ["a larger Runway count", { runway: { candidates: 2 } }],
    ["an absent Runway count", { runway: { candidates: undefined } }],
    ["a missing count on a Ready row", { destinations: { candidates: undefined } }],
    ["a different destination", { destinations: { account_id: "a2" } }],
    ["an unreadable v2 mix", { mix: { guidance: undefined } }],
    ["an invalid extra destination", { mix: { destinations: [CONVERTED.destinations[0], null] } }],
  ] as const)("doesn't guess from %s, or hide an independently confirmed check", async (_case, opts) => {
    scheduledOwner(opts);
    const html = await rendered();
    expect(html).toContain("We can’t confirm your matches right now.");
    expect(html).toContain(">Refresh status</button>");
    expect(html).toContain(CHECK);
    expect(html).not.toMatch(/possible match|files verified|account ready|matching post|Content left|No content left|Connect Google Drive/);
  });

  it.each([
    { eligible: 1, verified_ready: 1 },
    { eligible: 1, verified_ready: 0 },
    { eligible: 0, verified_ready: undefined },
  ])("keeps a matching candidate count but qualifies conflicting strict data %j", async (runway) => {
    scheduledOwner({ runway });
    const html = await rendered();
    expect(html).toContain("1 possible match from past posts.");
    expect(html).toContain("We can’t confirm how many files are verified.");
    expect(html).toContain(LEAD);
    expect(html).not.toMatch(/No files verified yet|file verified for selection|No content left/);
    expect(html).toContain("1 file at 3 a day");
  });

  it.each([
    { account: { next_slot_at: null } },
    { account: { next_slot_at: "2026-12-15T14:00:00Z" } },
    { account: { next_slot_at: "2026-12-16T14:00:00" } },
    { account: { next_slot_at: "2028-02-30T14:00:00Z" } },
    { account: { tz: undefined } },
    { account: { tz: "Not/Azone" } },
    { account: { tz: "+03:00" } },
    { account: { credential_status: "expired" } },
    { config: { is_paused: null } },
    { runway: { posting: false } },
    { runway: { id: "another" } },
  ])("omits a date when timing or connection cannot support it %j", async (opts) => {
    scheduledOwner(opts);
    const html = await rendered();
    expect(html).toContain("We can’t confirm the next scheduled check.");
    expect(html).toContain("Direct publishing is off for new approvals.");
    expect(html).not.toContain("Wednesday, Dec 16");
  });

  it("shows only supported schedule fields alongside the same off-grid cursor after a schedule edit", async () => {
    const account = {
      posts_per_day: 2, posting_hours_start: null, posting_hours_end: null,
      next_slot_at: "2026-12-16T14:37:00Z",
    };
    scheduledOwner({ account, config: { posts_per_day: 5, posting_hours_start: 20, posting_hours_end: 2 } });
    const first = await rendered();
    expect(first).toContain("2 checks per day · 8:00 PM–2:00 AM next day · America/New_York");
    expect(first).toContain("Wednesday, Dec 16, 2026 at 9:37 AM EST (UTC-05:00)");
    scheduledOwner({ account: { ...account, posting_hours_end: undefined }, config: { posting_hours_start: 19, posting_hours_end: 1 } });
    const changed = await rendered();
    expect(changed).toContain("2 checks per day · window starts at 7:00 PM · America/New_York");
    expect(changed).not.toContain("1:00 AM");
    expect(changed).toContain("Wednesday, Dec 16, 2026 at 9:37 AM EST (UTC-05:00)");
  });

  it("uses account-local date and time even when it is the preceding day", async () => {
    scheduledOwner({ account: { tz: "America/Los_Angeles", next_slot_at: "2026-12-16T01:00:00Z" } });
    expect(await rendered()).toContain("Tuesday, Dec 15, 2026 at 5:00 PM PST");
  });

  it.each([
    ["2027-11-07T05:30:00Z", "EDT (UTC-04:00)"],
    ["2027-11-07T06:30:00Z", "EST (UTC-05:00)"],
  ])("distinguishes the repeated fall-back hour for %s", async (next_slot_at, zone) => {
    scheduledOwner({ account: { next_slot_at } });
    expect(await rendered()).toContain(`Sunday, Nov 7, 2027 at 1:30 AM ${zone}`);
  });

  it("keeps Queue prominent while paused with work, without promising a new slot", async () => {
    scheduledOwner({ config: { is_paused: true }, stats: { review_required: 1, approved: 1 } });
    const html = await rendered();
    expect(html).toContain("Check current Story activity in Queue.");
    expect(html).toContain("1 post needs attention");
    expect(html).toContain("New scheduled checks are on hold.");
    expect(html).not.toContain("Wednesday, Dec 16");
    expect(html).not.toContain("you post it yourself");
    expect(html).toContain(">Open Queue</button>");
  });

  it("keeps a confirmed date secondary to current Queue activity", async () => {
    scheduledOwner({ stats: { scheduled: 1, failed: 1 }, destinations: { candidates: 0, state: "zero_eligible" }, runway: { candidates: 0 } });
    const html = await rendered();
    expect(html.indexOf("Check current Story activity in Queue.")).toBeLessThan(html.indexOf(CHECK));
    expect(html).toContain(CHECK);
    expect(html).not.toMatch(/starts publishing|was posted|you post it yourself/);
  });

  const everySourceOff = () => scheduledOwner({
    destinations: { state: "sources_off", tone: "inert", candidates: 0, partial_coverage: false, sources: [] },
    runway: { candidates: 0 },
    mix: {
      rows: CONVERTED.rows.map((row) => ({ ...row, enabled: false, target_share: "0", ratio: "0" })),
      guidance: { active: 1, ready: 0, intentional: "all_sources_off", incomplete: [] },
    },
  });

  it("offers an optional route back to Posting mix when every source is Off", async () => {
    everySourceOff();
    const html = await rendered();
    expect(html).toContain("Every source is Off");
    expect(html.match(/>Open Posting mix<\/button>/g)).toHaveLength(1);
    expect(html).toContain(CHECK);
  });

  it("tells a member who can turn a source on, with no button", async () => {
    everySourceOff();
    viewer.role = "member";
    const html = await rendered();
    expect(html).toContain("Nothing is drawn while every source is Off. An admin can turn one on in Posting mix.");
    expect(html).not.toContain(">Open Posting mix</button>");
  });

  it.each([
    ["inactive", null, "disabled or moved"],
    ["needs_connection", "connect", "not connected to Instagram"],
    ["needs_reconnect", "reconnect", "needs reconnecting"],
  ])("withholds the date when readiness reports %s despite the active account read", async (state, remedy, detail) => {
    scheduledOwner({
      destinations: { state, remedy, candidates: 0 },
      runway: { candidates: 0 },
    });
    const html = await rendered();
    expect(html).toContain(detail);
    expect(html).not.toContain("Next scheduled check is");
    expect(html).toContain("We can’t confirm the next scheduled check.");
  });

  it("preserves a source remedy even if the next clock check can be confirmed", async () => {
    scheduledOwner({ destinations: { state: "error", candidates: 0, remedy: "retry" }, runway: { candidates: 0 } });
    const html = await rendered();
    expect(html).toContain("A source @example_handle posts from has stopped working.");
    expect(html).toContain(">Check @example_handle's past posts</button>");
    expect(html).toContain(CHECK);
  });

  it("says when a stalled scan runs again, with no button for it", async () => {
    scheduledOwner({ destinations: { state: "stalled", candidates: 0, remedy: "retry" }, runway: { candidates: 0 } });
    const html = await rendered();
    expect(html).toContain("Indexing @example_handle's past posts has stalled. Storydump tries again within a day.");
    expect(html).not.toContain("past posts</button>");
    expect(html).toContain(CHECK);
  });

  it.each([
    [{ api_publishing_enabled: true, dry_run_mode: false }, "rules can approve and publish eligible new Stories without another tap."],
    [{ api_publishing_enabled: true, dry_run_mode: true }, "New API approvals simulate publishing."],
    [{ api_publishing_enabled: true, dry_run_mode: null }, "We can’t confirm the publishing settings."],
    [{ api_publishing_enabled: null }, "We can’t confirm the publishing settings."],
  ] as const)("discloses current mode independently of timing %j", async (config, copy) => {
    scheduledOwner({ config, account: { next_slot_at: null }, stats: { approved: 1 } });
    const html = await rendered();
    expect(html).toContain(copy);
    expect(html).toContain("Check current Story activity in Queue.");
    expect(html).toContain("We can’t confirm the next scheduled check.");
    expect(html).not.toMatch(/you post it yourself|was cancelled|has stopped publishing/);
  });

  it("keeps a corroborated schedule with unreadable mode and earlier failed work", async () => {
    scheduledOwner({ config: { api_publishing_enabled: null }, stats: { failed: 1 } });
    const html = await rendered();
    expect(html).toContain(LEAD);
    expect(html).toContain("If a Story needs your decision, it waits in the Queue.");
    expect(html).toContain("We can’t confirm the publishing settings.");
    expect(html).not.toContain("Check current Story activity");
  });

  it.each(["member", "admin", "unknown"])("preserves existing %s rendering", async (role) => {
    scheduledOwner();
    viewer.role = role;
    expect(await rendered()).not.toContain("Next step for Example studio");
  });

  it("drops scoped status for a config from a different workspace", async () => {
    scheduledOwner({ config: { id: "ws-b", name: "Another workspace" } });
    const html = await rendered();
    expect(html).toContain("We can’t confirm this workspace’s status.");
    expect(html).not.toMatch(/Another workspace|possible match|Wednesday, Dec 16|Direct publishing is off/);
  });

  it("leaves a multi-account owner's existing panel alone", async () => {
    scheduledOwner();
    // Synthetic rows suffice here: the next-action gate is exact cardinality.
    const mocked = workspaceFetch.getMockImplementation()!;
    workspaceFetch.mockImplementation(async (path: string) => path === "accounts"
      ? ok({ accounts: [{ id: "a1", state: "active" }, { id: "a2", state: "active" }] })
      : mocked(path));
    expect(await rendered()).not.toContain("Next step for Example studio");
  });

  describe("while past posts are being indexed", () => {
    const UPDATES = "This page updates itself while past posts are being indexed.";
    const being = (view: Record<string, unknown> = {}, more: Parameters<typeof scheduledOwner>[0] = {}) => scheduledOwner({
      destinations: {
        state: "indexing", candidates: 0, possible_match: null,
        sources: [{ source_id: IG, assignable: true, candidates: 0, indexing: true, ...view }],
      },
      runway: { candidates: 0 },
      sources: [{ id: IG, provider: "instagram_past_posts", policy: { effective: { minimum_age_days: 90 } } }],
      ...more,
    });
    const live = async () => {
      const element = [...walk(await DashboardPage())].find((el) => el.type === LiveOverview)!;
      return element.props as ComponentProps<typeof LiveOverview>;
    };
    const person = (activeWorkspaceId = "ws-1") => ({ kind: "session", session: {
      userId: "person", activeWorkspaceId,
      workspaces: [
        { id: "ws-1", name: "WS", role: "owner", state: "active" }, { id: "ws-2", name: "Other", role: "owner", state: "active" },
      ],
    } });

    it("says that the page updates itself, and has the line for the oldest post from the start", async () => {
      being();
      const html = await rendered();
      expect(html).toContain("Indexing @example_handle's past posts.");
      expect(html).toContain("Oldest post indexed so far: none yet.");
      expect(html).toContain(UPDATES);
      expect((await live()).reading).toMatchObject([{ sourceId: IG, accountId: "a1", oldest: null }]);
    });

    it.each(["admin", "member"])("does so in the %s's list of accounts too", async (role) => {
      being({ oldest_observed_at: "2026-11-01T00:00:00Z" });
      viewer.role = role;
      const html = await rendered();
      expect(html).toContain("Oldest post indexed so far: November 1, 2026.");
      expect(html).toContain(UPDATES);
    });

    it("says nothing of it once indexing has ended", async () => {
      being({ indexing: false });
      expect(await rendered()).not.toContain(UPDATES);
    });

    it("reads the same page again for the workspace that is selected", async () => {
      being();
      const { refresh } = await live();
      resolveEntrySession.mockResolvedValue(person());
      scheduledOwner();
      const again = await refresh("ws-1");
      expect(renderToStaticMarkup(<>{again!.content}</>)).toContain("1 possible match from past posts.");
      expect(again!.reading).toEqual([]);
      expect(again!.heard.a1.text).toContain("1 matching post.");
    });

    it.each([
      ["another workspace is selected by now", person("ws-2")],
      ["nobody is signed in", { kind: "signed_out" }],
      ["the session can't be read", { kind: "unavailable", status: 503 }],
    ])("reads nothing when %s", async (_, entry) => {
      being();
      const { refresh } = await live();
      resolveEntrySession.mockResolvedValue(entry);
      workspaceFetch.mockClear();
      expect(await refresh("ws-1")).toBeNull();
      expect(workspaceFetch).not.toHaveBeenCalled();
    });

    it("reads nothing for a page that an older build drew", async () => {
      vi.stubEnv("VERCEL_DEPLOYMENT_ID", "older");
      being();
      const { refresh } = await live();
      resolveEntrySession.mockResolvedValue(person());
      expect(await refresh("ws-1")).not.toBeNull();
      vi.stubEnv("VERCEL_DEPLOYMENT_ID", "newer");
      workspaceFetch.mockClear();
      expect(await refresh("ws-1")).toBeNull();
      expect(workspaceFetch).not.toHaveBeenCalled();
      vi.unstubAllEnvs();
    });

    it.each(READS)("has no page to give when its %s read fails", async (read) => {
      being();
      const { refresh } = await live();
      resolveEntrySession.mockResolvedValue(person());
      being({}, { reads: { [read]: DOWN } });
      expect(await refresh("ws-1")).toBeNull();
    });
  });
});

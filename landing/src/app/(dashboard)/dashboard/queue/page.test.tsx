import { renderToStaticMarkup } from "react-dom/server";
import { prerender } from "react-dom/static";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NON_TERMINAL_STATES, LIST_LIMIT_MAX } from "@/lib/intents";
import { QueueList } from "@/components/dashboard/queue/queue-list";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import QueuePage from "./page";

const { read } = vi.hoisted(() => ({ read: vi.fn() }));
const context = {
  workspaceId: "ws-example", userId: "user-example", name: "Example studio",
  role: "member" as const, state: "active" as const,
};
vi.mock("@/lib/page-guards", () => ({
  requireWorkspacePage: async () => ({ workspaceId: context.workspaceId, context }),
}));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch: read }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

const queuePath = `intents?state=${NON_TERMINAL_STATES.join(",")}&limit=${LIST_LIMIT_MAX}`;
const ok = (data: unknown) => ({ ok: true, data });
const unavailable = { ok: false, status: 503 };

async function render(origin?: string) {
  const page = await QueuePage({ searchParams: Promise.resolve({ origin }) });
  expect(page.type).toBe(WorkspacePageScope);
  expect(page.props.scope).toEqual(context);
  return renderToStaticMarkup(page.props.children).replaceAll("&#x27;", "'");
}

function reply(over: { config?: unknown; intents?: unknown } = {}) {
  read.mockImplementation(async (resource) => {
    if (resource === "") return over.config ?? ok({ id: context.workspaceId, tz: "America/New_York", api_publishing_enabled: false, dry_run_mode: false });
    return over.intents ?? ok({ intents: [], limit: LIST_LIMIT_MAX });
  });
}

beforeEach(() => { read.mockReset(); reply(); });

/** Every read so far, in order, with the workspace it named. */
const readsMade = () => read.mock.calls.map(([path, workspace]) => [path, workspace]);
const checkReads = ["accounts", "runway", "category-mix"].map((path) => [path, context.workspaceId]);

it("asks for the next check in the selected workspace and gives the empty All view a conditional next step", async () => {
  const html = await render();
  expect(readsMade()).toEqual([["", context.workspaceId], [queuePath, context.workspaceId], ...checkReads]);
  expect(html).toContain("Nothing to review is visible here");
  expect(html).toContain("A scheduled check may find no match, and a review can close before you return.");
  expect(html).toContain('href="/dashboard"');
  expect(html).toContain("Open Overview");
  expect(html).toContain("Refresh Queue");
  expect(html).not.toContain("Each Story shows up here");
});

it("keeps a Planned view of no scheduled extras independent of regular Queue activity", async () => {
  read.mockImplementation(async (path) => {
    if (path === "") return ok({ id: context.workspaceId, tz: "UTC" });
    if (path.endsWith("&origin=planned")) return ok({ intents: [], limit: LIST_LIMIT_MAX });
    return ok({ intents: [{ id: "regular", origin: "cadence", state: "scheduled",
      media_item_id: "item", ig_account_id: "account", schedule_slot_at: "2026-12-16T14:00:00Z",
      tz: "UTC", file_name: "Example photo",
    }], limit: LIST_LIMIT_MAX });
  });
  const planned = await render("planned");
  expect(read.mock.calls).toEqual([["", context.workspaceId], [queuePath + "&origin=planned", context.workspaceId]]);
  expect(planned).toContain("Nothing is planned");
  expect(planned).not.toMatch(/Nothing to review is visible here|Example photo|Open Overview|next scheduled check/i);
  const all = await render();
  expect(all).toContain("Example photo");
  expect(all).not.toMatch(/Nothing to review is visible here|Review this Story/);
});

it("holds new regular checks without hiding current rows while paused", async () => {
  reply({
    config: ok({ id: context.workspaceId, tz: null, is_paused: true, api_publishing_enabled: true, dry_run_mode: true }),
    intents: ok({ intents: [{
      id: "awaiting", origin: "cadence", state: "awaiting_approval", media_item_id: "item",
      ig_account_id: "account", schedule_slot_at: "2026-12-16T14:00:00Z",
      tz: "America/New_York", file_name: "Example photo",
    }], limit: LIST_LIMIT_MAX }),
  });
  const html = await render();
  expect(html).toContain("New scheduled checks are on hold.");
  expect(html).toContain("Review this Story");
  expect(html).toContain("With the current settings, Approve would simulate publishing.");
  expect(html).toContain("If dry run is off at approval, Storydump can publish to Instagram.");
  expect(html).toContain("account time (America/New_York)");
  expect(html).toContain("The workspace time zone could not be confirmed.");
});

it("shows a fresh empty Queue after a row disappears without guessing which outcome closed it", async () => {
  reply({ intents: ok({ intents: [{
    id: "first-review", origin: "cadence", state: "awaiting_approval",
    media_item_id: "item", ig_account_id: "account", schedule_slot_at: "2026-12-16T14:00:00Z",
    tz: "America/New_York", file_name: "Example photo",
  }], limit: LIST_LIMIT_MAX }) });
  expect(await render()).toContain("Review this Story");

  reply();
  const refreshed = await render();
  expect(readsMade()).toEqual([
    ["", context.workspaceId], [queuePath, context.workspaceId],
    ["", context.workspaceId], [queuePath, context.workspaceId], ...checkReads,
  ]);
  expect(refreshed).toContain("Nothing to review is visible here");
  expect(refreshed).toContain("a review can close before you return");
  expect(refreshed).not.toMatch(/first-review|Example photo|expired|Review this Story/);
});

it.each(["config", "intents"])("shows the unavailable view when the %s read fails", async (missing) => {
  reply({ [missing]: unavailable });
  const html = await render();
  expect(read).toHaveBeenCalledTimes(2);
  expect(html).not.toMatch(/Nothing to review is visible here|Review this Story|Refresh Queue/);
  expect(html).toMatch(/The queue/);
});

it("rejects configuration returned for a different workspace", async () => {
  reply({ config: ok({ id: "other", tz: "UTC", api_publishing_enabled: true }) });
  const html = await render();
  expect(html).toMatch(/The queue/);
  expect(html).not.toContain("Refresh Queue");
});

it("continues to draw nonempty rows through QueueList", async () => {
  reply({ intents: ok({ intents: [{ id: "intent" }], limit: LIST_LIMIT_MAX }) });
  const page = await QueuePage({ searchParams: Promise.resolve({}) });
  expect(page.props.children.props.children.at(-1).type).toBe(QueueList);
});

describe("an empty Queue's next check", () => {
  // Overview's own sentence for the same reads (overview-conditions.test.tsx).
  const CHECK = "Next scheduled check is Wednesday, Dec 16, 2026 at 9:00 AM EST (UTC-05:00). A check may find nothing to review.";
  const POINTER = "Check Overview to see if your account or sources need attention.";
  const config = { id: context.workspaceId, state: "active", tz: "America/New_York", is_paused: false };
  const account = {
    id: "account", state: "active", credential_status: "active", tz: null, next_slot_at: "2026-12-16T14:00:00Z",
  };
  const readiness = (state: string, details = {}) => ok({
    protocol_version: 2, rows: [], destinations: [{ account_id: account.id, state, ...details }],
    guidance: { active: 1, ready: 0, intentional: null, incomplete: [] },
  });

  function answer(over: Record<string, unknown> = {}) {
    const answers: Record<string, unknown> = {
      "": ok(config),
      [queuePath]: ok({ intents: [], limit: LIST_LIMIT_MAX }),
      accounts: ok({ accounts: [account] }),
      runway: ok({ accounts: [{ id: account.id, state: "active", posting: true }] }),
      "category-mix": readiness("zero_eligible"),
      ...over,
    };
    read.mockImplementation(async (path) => answers[path]);
  }

  /** The page once every read has answered. `render` draws it before the check's reads do. */
  async function settled() {
    const page = await QueuePage({ searchParams: Promise.resolve({}) });
    const onError = vi.fn();
    const { prelude } = await prerender(page.props.children, { onError });
    // The fallback hides an error here. In the app it would replace the Queue.
    expect(onError).not.toHaveBeenCalled();
    return (await new Response(prelude).text()).replaceAll("&#x27;", "'");
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-15T14:00:00Z"));
  });
  afterEach(() => { vi.useRealTimers(); });

  function expectSourceGuidance(html: string) {
    expect(html).toContain(POINTER);
    expect(html).toContain('href="/dashboard"');
    expect(html).toContain("Open Overview");
    expect(html).not.toMatch(/next scheduled check/i);
  }

  it("shows confirmed timing in place of the source guidance", async () => {
    answer();
    const html = await settled();
    expect(html).toContain(CHECK);
    expect(html).not.toContain(POINTER);
    expect(html).toContain("Open Overview");
  });

  const matching = {
    runway: ok({ accounts: [{ id: account.id, state: "active", posting: true, candidates: 3 }] }),
    "category-mix": readiness("ready", { candidates: 3 }),
  };

  it("says when to come back while something matches, and leads to the Library instead of back to Overview", async () => {
    answer({ ...matching, "": ok({ ...config, api_publishing_enabled: false }) });
    const html = await settled();
    expect(html).toContain("Nothing is waiting");
    expect(html).toContain("The next check is Wednesday, Dec 16, 2026 at 9:00 AM EST (UTC-05:00).");
    expect(html).toContain("If it finds something, your Story waits here. Storydump sends no email when a Story arrives.");
    expect(html).toMatch(/href="\/dashboard\/media\?account=account&amp;show=usable"[^>]*>Choose one yourself</);
    // What the page shows until its reads answer is drawn first, and hidden then.
    expect(html.slice(html.indexOf("Nothing is waiting"))).not.toMatch(/Open Overview|Nothing to review is visible here/);
  });

  it("speaks of a decision where a rule may approve", async () => {
    answer({ ...matching, "": ok({ ...config, api_publishing_enabled: true }) });
    const html = await settled();
    expect(html).toContain("If a Story needs your decision, it waits here. Storydump sends no email when a Story arrives.");
    expect(html).not.toContain("your Story waits here");
  });

  it("keeps the way to Overview while its two counts disagree", async () => {
    answer({ ...matching, runway: ok({ accounts: [{ id: account.id, state: "active", posting: true, candidates: 0 }] }) });
    const html = await settled();
    expect(html).toContain(CHECK);
    expect(html).toContain("Open Overview");
    expect(html).not.toContain("Choose one yourself");
  });

  it("shows a confirmed zero and its reason beside the check, then clears them on a fresh read", async () => {
    const empty = readiness("zero_eligible", { candidates: 0, leading_exclusion: { reason: "too_recent", count: 2 } });
    answer({
      runway: ok({ accounts: [{ id: account.id, state: "active", posting: true, candidates: 0 }] }),
      "category-mix": empty,
    });
    const html = await settled();
    expect(html).toContain("No posts match");
    expect(html).toContain("2 items are left out because they are newer than the minimum age.");
    expect(html).toContain(CHECK);
    expect(html).toContain("Open Overview");
    answer({
      runway: ok({ accounts: [{ id: account.id, state: "active", posting: true, candidates: 1 }] }),
      "category-mix": empty,
    });
    const refreshed = await settled();
    expect(refreshed).not.toMatch(/No posts match|minimum age/);
    expect(refreshed).toContain(CHECK);
  });

  it.each([
    ["zero_eligible", "has no past posts to reuse"],
    ["indexing", "Matching posts appear as indexing continues"],
    ["sources_off", "Every source is Off"],
    ["no_assignable_source", "has nothing to post from yet"],
  ])("can explain %s before the next slot is known", async (state, detail) => {
    answer({
      accounts: ok({ accounts: [{ ...account, next_slot_at: null }] }),
      runway: ok({ accounts: [{ id: account.id, state: "active", posting: true, candidates: 0 }] }),
      "category-mix": readiness(state, { candidates: 0 }),
    });
    const html = await settled();
    expect(html).toContain(detail);
    expectSourceGuidance(html);
  });

  it.each([
    ["the accounts read fails", { accounts: unavailable }],
    ["the runway read fails", { runway: unavailable }],
    ["the readiness read fails", { "category-mix": unavailable }],
    ["nothing says how ready the account is", { "category-mix": ok({ protocol_version: 1, rows: [] }) }],
    ["an answer can't be read", { accounts: ok({}) }],
    ["the workspace is paused", { "": ok({ ...config, is_paused: true }) }],
    ["the account's Instagram access expired", { accounts: ok({ accounts: [{ ...account, credential_status: "expired" }] }) }],
    ["Overview says the account needs reconnecting", { "category-mix": readiness("needs_reconnect") }],
    ["two accounts each have their own", { accounts: ok({ accounts: [account, { ...account, id: "another" }] }) }],
  ])("isn't promised when %s", async (_case, over) => {
    answer(over);
    const html = await settled();
    expectSourceGuidance(html);
  });

  it("doesn't keep the Queue waiting while its reads are slow", async () => {
    answer();
    const quick = read.getMockImplementation()!;
    read.mockImplementation((path) => path === "" || path === queuePath ? quick(path) : new Promise(() => {}));
    const html = await render();
    expect(html).toContain("Nothing to review is visible here");
    expectSourceGuidance(html);
    expect(html).toContain("Refresh Queue");
    // A refresh stays pending until these answer, so each one has a limit.
    for (const [, , options] of read.mock.calls.slice(2)) expect(options?.signal).toBeInstanceOf(AbortSignal);
  });
});

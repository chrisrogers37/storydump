import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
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

it("uses both existing resources in the selected workspace and gives the empty All view a conditional next step", async () => {
  const html = await render();
  expect(read.mock.calls).toEqual([["", context.workspaceId], [queuePath, context.workspaceId]]);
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
  expect(planned).not.toMatch(/Nothing to review is visible here|Example photo/);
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
  expect(read.mock.calls).toEqual([
    ["", context.workspaceId], [queuePath, context.workspaceId],
    ["", context.workspaceId], [queuePath, context.workspaceId],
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

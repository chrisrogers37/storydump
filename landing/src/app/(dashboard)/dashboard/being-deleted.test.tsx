/**
 * A workspace being deleted, by page and by role: the real layout around the
 * real Overview, Queue and Settings pages. Only the session guard, the API’s
 * answers and the address are stand-ins.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { WorkspaceContext } from "@/lib/workspace-context";

const { requirePage, workspaceFetch, address } = vi.hoisted(() => ({
  requirePage: vi.fn(), workspaceFetch: vi.fn(), address: { search: "" },
}));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: requirePage }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", async (actual) => ({
  ...(await actual<typeof import("@/lib/session")>()), getSessionToken: async () => null,
}));
vi.mock("@/lib/telegram-bot", () => ({ botName: "example_test_bot" }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(address.search),
}));

import DashboardLayout from "../layout";
import DashboardPage from "./page";
import QueuePage from "./queue/page";
import SettingsPage from "./settings/page";

const SENTENCE = "This workspace is being deleted. Nothing new is posted, except a Story that was already on its way.";
const DEADLINE = "until January 22 at 9:00 PM EST (UTC-05:00).";
const WAY_BACK = 'href="/dashboard/settings?tab=workspace"';

const RECEIPT = "77777777-7777-4777-8777-777777777777";
const ANSWERS: Record<string, unknown> = {
  [`connection-results/${RECEIPT}`]: {
    account_id: "account", outcome: "connected_history_off", history_enabled: false, mix_revision: 8, current_mix_revision: 8,
  },
  "": {
    id: "ws", tz: "America/New_York", restorable_until: "2027-01-23T02:00:00.123456+00:00",
    posts_per_day: 3, posting_hours_start: 9, posting_hours_end: 18, repost_ttl_days: 30, skip_ttl_days: 7,
    api_publishing_enabled: true, approval_mode: "manual",
  },
  stats: { intents_by_state: { posted: 4 }, media_by_state: {}, posted_by_source: {}, posts_by_day: [] },
  runway: { below_days: 7, accounts: [{
    id: "account", handle: "example_cafe", display_name: "Example Cafe", state: "active", posting: false,
    posts_per_day: 3, eligible: 14, days_left: null, low: false,
  }] },
  intents: { intents: [], limit: 10 },
  accounts: { accounts: [{
    id: "account", handle: "example_cafe", display_name: "Example Cafe", state: "active", credential_status: "revoked",
  }] },
  sources: { sources: [{
    id: "source", provider: "gdrive", state: "error", folder_ref: "folder", folder_name: "Event photos",
    last_sync_success_at: null, removed: false,
  }] },
  "category-mix": { protocol_version: 1, rows: [] },
  drive: { drive: { status: "revoked", connected_at: null } },
  bindings: { bindings: [] },
  members: { members: [] },
  tokens: { tokens: [] },
  invitations: { invitations: [] },
};

type View = "overview" | "queue" | "planned" | "connections" | "receipt" | "workspace";

async function draw(view: View, role: WorkspaceContext["role"], {
  state = "offboarding" as WorkspaceContext["state"], configRead = true,
} = {}) {
  const context: WorkspaceContext = { userId: "person", workspaceId: "ws", name: "Example Studio", role, state };
  requirePage.mockResolvedValue({
    context, workspaceId: "ws",
    session: {
      userId: "person", telegramLinked: false, telegramDisplayName: null,
      workspaces: [{ id: "ws", name: "Example Studio", role, state }],
    },
  });
  workspaceFetch.mockReset().mockImplementation(async (path: string) => {
    const read = path.split("?")[0];
    if (!(read in ANSWERS)) throw new Error(`unexpected read: ${path}`);
    if (view === "receipt" && read === "category-mix") return { ok: true, data: {
      protocol_version: 2, revision: 8, mode: "equal", past_posts_available: true,
      rows: [{ source_id: "past", provider: "instagram_past_posts", enabled: false, ratio: "0", target_share: "0" }],
    } };
    if (read !== "") return { ok: true, data: ANSWERS[read] };
    return configRead ? { ok: true, data: { ...(ANSWERS[""] as object), state } } : { ok: false, status: 503 };
  });
  const settings: Record<string, string> | null = view === "receipt" ? { tab: "accounts", connection: RECEIPT }
    : view === "connections" || view === "workspace" ? { tab: view } : null;
  address.search = new URLSearchParams(settings ?? {}).toString();
  const children = view === "overview" ? await DashboardPage()
    : settings ? await SettingsPage({ searchParams: Promise.resolve(settings) })
    : await QueuePage({ searchParams: Promise.resolve(view === "planned" ? { origin: view } : {}) });
  const html = renderToStaticMarkup(await DashboardLayout({ children }));
  return { html, text: html.split(/<[^>]+>/).join(" ").replace(/\s+/g, " ") };
}

describe.each(["owner", "admin", "member"] as const)("a workspace being deleted, for its %s", (role) => {
  it.each(["overview", "queue", "connections", "workspace"] as const)("says so once on %s, and until when it can be restored", async (view) => {
    const { html, text } = await draw(view, role);
    const said = `${SENTENCE} ${role === "owner" ? "You" : "Its owner"} can restore it ${DEADLINE}`;
    expect(text.split(said)).toHaveLength(2);
    // The Workspace tab has the owner’s card with Restore. It names the same moment, and nothing there leads to it.
    expect(text.split(DEADLINE)).toHaveLength(role === "owner" && view === "workspace" ? 3 : 2);
    expect(html.includes(WAY_BACK)).toBe(role === "owner" && view !== "workspace");
    expect(html.includes("Restore workspace</button>")).toBe(role === "owner" && view === "workspace");
  });

  it("keeps the numbers and the history on Overview and leaves out what to fix, set up or fill", async () => {
    const { text } = await draw("overview", role);
    expect(text).toContain("Recent activity");
    expect(text).not.toMatch(/reconnect|attention|setup|content left/i);
  });

  it("keeps the callback receipt as history without setup advice during deletion", async () => {
    const { text } = await draw("receipt", role);
    expect(text).toContain(SENTENCE);
    expect(text).toContain("Instagram connected. Past posts were left Off.");
    expect(text).not.toMatch(/can turn|Google Drive folder|scheduled check|Check schedule|Open Queue|Open Posting mix|Check sources on Overview/i);
    const active = await draw("receipt", role, { state: "active" });
    expect(active.text).toContain("Google Drive folder");
    expect(active.text).toContain("Open Queue");
    expect(active.text).toContain("Check sources on Overview");
  });

  it("names what is connected on Connections, with nothing to connect, sync or remove", async () => {
    const { text } = await draw("connections", role);
    for (const name of ["Example Cafe", "Event photos"]) {
      expect(text).toContain(`${name} The deletion disconnects this workspace. After a restore, it can be connected here again.`);
    }
    expect(text).not.toMatch(/\b(re)?connect\b|\bdisconnect\b|\bsync\b|\bremove\b/i);
  });
});

it.each([
  ["overview", ["No Stories out yet", "No folders connected yet", "Quiet so far"], /fills in|can connect|Go to Settings/],
  ["queue", ["Nothing to review is visible here"], /scheduled check|Open Overview/],
  ["planned", ["Nothing is planned"], /Plan a Story|Open the Library/],
] as const)("leaves out how to begin where %s is empty", async (view, titles, advice) => {
  const { text } = await draw(view, "admin");
  for (const title of titles) expect(text).toContain(title);
  expect(text).not.toMatch(advice);
  expect((await draw(view, "admin", { state: "active" })).text).toMatch(advice);
});

it("stands without a date above a page whose workspace could not be read", async () => {
  const { text } = await draw("overview", "admin", { configRead: false });
  expect(text).toContain(`${SENTENCE} Its owner can restore it until the grace period ends.`);
  expect(text).toContain("Your dashboard can’t be opened right now.");
});

it("says none of it in an active workspace, and reads nothing more for it", async () => {
  const overview = await draw("overview", "admin", { state: "active" });
  expect(overview.text).toContain("Instagram access needs reconnecting");
  expect(overview.text).toContain("Content left");
  expect(workspaceFetch.mock.calls.filter(([path]) => path === "")).toHaveLength(1);
  const connections = await draw("connections", "admin", { state: "active" });
  expect(connections.text).toContain("Reconnect Instagram");
  expect(connections.text).toContain("Reconnect Google Drive");
  for (const { text } of [overview, connections]) expect(text).not.toMatch(/being deleted|the deletion/i);
});

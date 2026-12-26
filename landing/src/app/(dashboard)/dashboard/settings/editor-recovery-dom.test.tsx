// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WorkspaceContextBoundary } from "@/components/dashboard/workspace-context-boundary";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import SettingsPage from "./page";

const { requirePage, workspaceFetch, refresh } = vi.hoisted(() => ({
  requirePage: vi.fn(), workspaceFetch: vi.fn(), refresh: vi.fn(),
}));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: requirePage }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));
vi.mock("@/lib/telegram-bot", () => ({ botName: "example_test_bot" }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", async (actual) => ({
  ...(await actual<typeof import("@/lib/session")>()), getSessionToken: async () => null,
}));
vi.mock("next/navigation", () => ({ useSearchParams: () => null, useRouter: () => ({ refresh }) }));

const SCOPE: WorkspaceContext = { userId: "person", workspaceId: "workspace", name: "Example", role: "admin", state: "active" };
const RESULT_ID = "77777777-7777-4777-8777-777777777777";
const RESULT_PATH = `connection-results/${RESULT_ID}`;
const ACCOUNT_ID = "55555555-5555-4555-8555-555555555555";
const AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth?state=synthetic";
const assign = vi.fn();
const command = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
let container: HTMLDivElement;
let root: Root;
let sessionLinked: boolean | null | undefined;
let sessionRole: WorkspaceContext["role"];
let sessionUnavailable: boolean;

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  document.cookie = `${WORKSPACE_COOKIE}=${SCOPE.workspaceId}; path=/`;
  sessionLinked = true;
  sessionRole = "admin";
  sessionUnavailable = false;
  command.mockImplementation(async () => Response.json({ outcome: "executed" }));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/session") {
      if (sessionUnavailable) return Response.json({ error: "session_unavailable" }, { status: 503 });
      return Response.json({ user: {
        userId: SCOPE.userId, activeWorkspaceId: SCOPE.workspaceId,
        workspaces: [{ ...SCOPE, id: SCOPE.workspaceId, role: sessionRole }], telegramLinked: sessionLinked,
      } });
    }
    return command(url, init);
  });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.unstubAllGlobals();
});

async function draw({
  name = SCOPE.name, ttl = 30, failed = false, tab, linked = true, role = SCOPE.role, drive = "none",
  bound = false, state = SCOPE.state, restorableUntil = null, receipt, mix = { protocol_version: 1, rows: [] },
}: {
  name?: string; ttl?: number; failed?: boolean; tab?: string; linked?: boolean | null; role?: WorkspaceContext["role"];
  drive?: "none" | "empty" | "connected";
  mix?: unknown;
  bound?: boolean; state?: WorkspaceContext["state"]; restorableUntil?: unknown;
  receipt?: "available" | 404 | 503;
} = {}) {
  const scope = { ...SCOPE, role, name, state };
  requirePage.mockResolvedValue({
    context: scope, workspaceId: scope.workspaceId,
    session: {
      userId: scope.userId, telegramLinked: linked, telegramDisplayName: null,
      workspaces: [{ id: scope.workspaceId, name, role, state: scope.state }],
    },
  });
  const responses: Record<string, unknown> = {
    "": { id: scope.workspaceId, state: scope.state, restorable_until: restorableUntil,
      posts_per_day: 3, posting_hours_start: 0, posting_hours_end: 6,
      tz: "UTC", repost_ttl_days: ttl, skip_ttl_days: 7, api_publishing_enabled: true, approval_mode: "manual" },
    accounts: { accounts: receipt ? [{
      id: ACCOUNT_ID, state: "active", credential_status: "active", handle: "example_creator", display_name: "Example creator",
    }] : [] },
    [RESULT_PATH]: {
      account_id: ACCOUNT_ID, outcome: "connected_history_off", history_enabled: false,
      mix_revision: 3, current_mix_revision: 3,
    },
    sources: { sources: drive === "connected" ? [{
      id: "source-fixture", provider: "gdrive", state: "active", folder_ref: "folder-fixture",
      folder_name: "Example folder", last_sync_success_at: null, removed: false,
    }] : [] },
    stats: { media_by_state: {} },
    drive: { drive: { status: drive === "none" ? "none" : "active", connected_at: null } },
    bindings: { bindings: bound ? [{
      id: "binding-fixture", channel: "telegram_group", state: "active", external_ref: "fixture",
    }] : [] },
    members: { members: [] },
    "category-mix": mix,
    tokens: { tokens: [] },
    invitations: { invitations: [] },
  };
  workspaceFetch.mockImplementation(async (path: string) => {
    if (typeof receipt === "number" && path === RESULT_PATH) return { ok: false, status: receipt };
    return failed && path === "stats" ? { ok: false, status: 503 } : { ok: true, data: responses[path] };
  });
  const query = receipt === undefined ? { tab } : { tab: "accounts", connection: RESULT_ID };
  const page = await SettingsPage({ searchParams: Promise.resolve(query) });
  await act(async () => root.render(<WorkspaceContextBoundary scope={scope}>{page}</WorkspaceContextBoundary>));
}

function field(id: string) {
  const input = container.querySelector<HTMLInputElement>(`#${id}`);
  if (!input) throw new Error(`No field ${id}`);
  return input;
}
function button(label: string, parent: ParentNode = container) {
  const found = Array.from(parent.querySelectorAll<HTMLButtonElement>("button"))
    .find((el) => el.textContent?.trim() === label && !el.closest("[hidden]"));
  if (!found) throw new Error(`No visible ${label} button`);
  return found;
}
function cadence() {
  return field("repost-ttl").parentElement!;
}
function visibleStatus() {
  return Array.from(container.querySelectorAll('[role="status"]'))
    .filter((node) => !node.closest("[hidden]"))
    .map((node) => node.textContent?.trim());
}
async function enter(id: string, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field(id), value);
    field(id).dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function click(el: HTMLElement) {
  await act(async () => el.click());
}
async function chooseTab(label: string) {
  const tab = Array.from(container.querySelectorAll<HTMLButtonElement>('[role="tab"]'))
    .find((node) => node.textContent === label)!;
  await act(async () => tab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
  expect(tab.getAttribute("aria-selected")).toBe("true");
}

describe("Settings editors on the real tabs", () => {
  it("restores a saved section URL when Back remounts a cached Settings page", async () => {
    window.history.replaceState(null, "", "/dashboard/settings?tab=team");
    try {
      await draw();
      expect(container.querySelector('[role="tab"][aria-selected=true]')?.textContent).toBe("Team");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it.each(["preview", "start"])("invalidates delayed Instagram %s on Back out of Connections", async (stage) => {
    const pending = Promise.withResolvers<Response>();
    const preview = () => Response.json({
      past_posts_available: false, account_id: null, entry: "add", history: {},
      connection_status: { workspace_id: SCOPE.workspaceId, api_publishing_enabled: true, dry_run_mode: false, accounts: [] },
    });
    const real = window;
    vi.stubGlobal("window", Object.create(real, { location: { value: {
      get hash() { return real.location.hash; }, get href() { return real.location.href; }, get pathname() { return real.location.pathname; }, assign,
    } } }));
    window.history.replaceState(null, "", "/dashboard/settings");
    try {
      command.mockResolvedValueOnce(preview());
      if (stage === "start") command.mockResolvedValueOnce(preview());
      command.mockReturnValueOnce(pending.promise);
      await draw();
      await chooseTab("Connections");
      await click(button("Connect Instagram"));
      await click(button("Continue to Instagram", document));
      const count = stage === "start" ? 3 : 2;
      expect(command).toHaveBeenCalledTimes(count);
      await act(async () => {
        window.history.replaceState(null, "", "/dashboard/settings");
        window.dispatchEvent(new PopStateEvent("popstate"));
      });
      expect(field("posts-per-day").closest("[hidden]")).toBeNull();
      await act(async () => pending.resolve(stage === "start"
        ? Response.json({ authorizationUrl: "https://api.instagram.com/oauth/authorize?state=synthetic" })
        : preview()));
      expect(command).toHaveBeenCalledTimes(count);
      expect(assign).not.toHaveBeenCalled();
      await chooseTab("Connections");
      expect(button(stage === "start" ? "Retry status" : "Retry choices").disabled).toBe(false);
    } finally {
      real.history.replaceState(null, "", "/");
    }
  });

  it.each([
    ["general", "Publishing", "Posting schedule"],
    ["accounts", "Connections", "Instagram accounts"],
    ["integrations", "Connections", "Google Drive"],
    ["connections", "Connections", "Telegram"],
    ["team", "Team", "Members"],
    ["workspace", "Workspace", "Workspace name"],
    ["tokens", "API tokens", "Your API tokens"],
  ])("opens %s in its single visible section", async (tab, label, content) => {
    await draw({ tab });
    const visible = container.querySelectorAll('[role="tabpanel"]:not([hidden])');
    expect(visible).toHaveLength(1);
    expect(visible[0].textContent).toContain(content);
    expect(container.querySelector('[role="tab"][aria-selected=true]')?.textContent).toBe(label);
    expect(command).not.toHaveBeenCalled();
  });

  it("gives each section a URL and restores a mounted draft on history navigation", async () => {
    window.history.replaceState(null, "", "/dashboard/settings");
    try {
      await draw();
      await enter("posts-per-day", "4");
      await chooseTab("Team");
      expect(window.location.search).toBe("?tab=team");
      expect(field("posts-per-day").closest("[hidden][inert]")).not.toBeNull();
      await act(async () => {
        window.history.replaceState(null, "", "/dashboard/settings?tab=general#posting-mix");
        window.dispatchEvent(new PopStateEvent("popstate"));
      });
      expect(field("posts-per-day").closest("[hidden]")).toBeNull();
      expect(field("posts-per-day").value).toBe("4");
      expect(command).not.toHaveBeenCalled();
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("shows the grace period fallback when an offboarding deadline is malformed", async () => {
    await draw({ role: "owner", state: "offboarding", restorableUntil: 42 });
    await chooseTab("Workspace");
    expect(container.textContent).toContain("You can restore this workspace until the grace period ends. Pending Stories");
    expect(container.textContent).toContain("can delay final removal. Reconnect");
    expect(button("Restore workspace")).toBeDefined();
    expect(command).not.toHaveBeenCalled();
  });

  it("keeps name, cadence and approvals drafts and a pending refusal across a keyboard tab round trip", async () => {
    const response = Promise.withResolvers<Response>();
    command.mockReturnValueOnce(response.promise);
    await draw();
    await chooseTab("Workspace");
    await enter("workspace-name", "Renamed by me");
    await chooseTab("Publishing");
    await enter("repost-ttl", "45");
    await click(field("approval-position-returning"));
    expect(field("approval-position-returning").checked).toBe(true);
    await chooseTab("Workspace");
    await click(button("Save Name"));
    await chooseTab("Connections");
    expect(field("workspace-name").closest('[role="tabpanel"]')?.hasAttribute("hidden")).toBe(true);
    expect(field("workspace-name").closest("[inert]")).not.toBeNull();
    await act(async () => response.resolve(Response.json({ error: "invalid_name" }, { status: 400 })));
    await chooseTab("Workspace");
    expect(field("workspace-name").value).toBe("Renamed by me");
    expect(button("Save Name").disabled).toBe(false);
    await chooseTab("Publishing");
    expect(field("repost-ttl").value).toBe("45");
    expect(field("approval-position-returning").checked).toBe(true);
    expect(container.textContent).toContain("Give the workspace a name.");
    expect(command).toHaveBeenCalledOnce();
    expect(refresh).not.toHaveBeenCalled();
  });

  it("keeps drafts while a failed read takes over the General fragment targets", async () => {
    function checkTargets() {
      for (const id of ["posting-mix", "approvals"]) {
        const targets = container.querySelectorAll("#" + id);
        expect(targets).toHaveLength(1);
        expect(targets[0].matches("h2[tabindex='-1']")).toBe(true);
        expect(targets[0].closest("[hidden], [inert]")).toBeNull();
      }
    }
    await draw();
    checkTargets();
    await chooseTab("Workspace");
    await enter("workspace-name", "Draft name");
    await chooseTab("Publishing");
    await click(field("approval-position-returning"));
    await draw({ failed: true });
    checkTargets();
    expect(field("approval-position-returning").closest("[hidden][inert]")).not.toBeNull();
    expect(container.textContent).toContain("Approval settings are temporarily unavailable.");
    await draw();
    checkTargets();
    expect(field("workspace-name").value).toBe("Draft name");
    expect(field("approval-position-returning").checked).toBe(true);
    expect(command).not.toHaveBeenCalled();
  });

  it("normalizes a confirmed name and removes its success as soon as another edit begins", async () => {
    await draw();
    await chooseTab("Workspace");
    await enter("workspace-name", "  New name  ");
    await click(button("Save Name"));
    expect(JSON.parse(String(command.mock.calls[0][1]?.body))).toMatchObject({ name: "New name" });
    await draw({ name: "New name" });
    expect(field("workspace-name").value).toBe("New name");
    expect(visibleStatus()).toContain("Saved.");
    await enter("workspace-name", "Another name");
    expect(visibleStatus()).not.toContain("Saved.");
    expect(field("workspace-name").value).toBe("Another name");
  });

  it("never revives a receipt after an observed saved name drifts and then returns", async () => {
    await draw();
    await chooseTab("Workspace");
    await enter("workspace-name", "First edit");
    await click(button("Save Name"));
    await draw({ name: "First edit" });
    expect(visibleStatus()).toContain("Saved.");
    await draw({ name: "Other editor" });
    expect(visibleStatus()).not.toContain("Saved.");
    await draw({ name: "First edit" });
    expect(visibleStatus()).not.toContain("Saved.");
  });

  it("normalizes a confirmed numeric draft and retires its success on a new edit", async () => {
    await draw();
    await enter("repost-ttl", "07");
    await click(button("Save", cadence()));
    expect(JSON.parse(String(command.mock.calls[0][1]?.body))).toMatchObject({ settings: { repost_ttl_days: 7 } });
    await draw({ ttl: 7 });
    expect(field("repost-ttl").value).toBe("7");
    expect(visibleStatus()).toContain("Saved.");
    await enter("repost-ttl", "8");
    expect(visibleStatus()).not.toContain("Saved.");
  });

  it.each(["acknowledged", "lost"])("keeps a %s result visible through failed reads and requires draft review on the old TTL", async (outcome) => {
    if (outcome === "lost") command.mockRejectedValueOnce(new Error("synthetic lost response"));
    await draw();
    await enter("repost-ttl", "07");
    await click(button("Save", cadence()));
    await draw({ failed: true });
    expect(visibleStatus()).toContain(outcome === "lost"
      ? "We couldn’t confirm whether the change went through."
      : "The change was accepted but the saved value isn’t confirmed yet.");
    expect(field("repost-ttl").closest("[inert]")).not.toBeNull();
    await draw();
    expect(field("repost-ttl").value).toBe("07");
    expect(visibleStatus()).toContain("Current saved value: 30. Review your draft before saving.");
    await click(button("Save", cadence()));
    expect(command).toHaveBeenCalledOnce();
    await click(button("Keep my edits"));
    expect(field("repost-ttl").value).toBe("07");
    expect(button("Save", cadence()).disabled).toBe(false);
    expect(command).toHaveBeenCalledOnce();
  });

  it("reviews an unchanged base after a lost TTL reply even when the page stayed available", async () => {
    command.mockRejectedValueOnce(new Error("synthetic lost response"));
    await draw();
    await enter("repost-ttl", "9");
    await click(button("Save", cadence()));
    await draw();
    expect(visibleStatus()).toContain("Current saved value: 30. Review your draft before saving.");
    expect(button("Save", cadence()).disabled).toBe(true);
    await click(button("Use saved value"));
    expect(field("repost-ttl").value).toBe("30");
    expect(command).toHaveBeenCalledOnce();
  });
});

describe("Settings retained during receipt or provider recovery", () => {
  it.each([404, 503] as const)("holds the mounted draft and save receipt through an Instagram result %s and Retry", async (status) => {
    await draw({ receipt: "available" });
    await click(button("Check schedule"));
    await enter("posts-per-day", "4");
    await enter("repost-ttl", "45");
    await click(button("Save", cadence()));
    expect(command).toHaveBeenCalledTimes(1);
    refresh.mockClear();
    workspaceFetch.mockClear();

    await draw({ receipt: status });
    expect(container.textContent).toContain("The earlier connection result is unavailable.");
    expect(container.textContent).not.toContain("Instagram connected. Past posts");
    expect(visibleStatus()).toContain("The change was accepted but the saved value isn’t confirmed yet.");
    expect(container.querySelector('[role="tabpanel"][data-state="active"]')?.closest("[hidden][inert]")).not.toBeNull();
    expect(workspaceFetch.mock.calls).toEqual([[RESULT_PATH, SCOPE.workspaceId]]);
    await click(button("Retry status"));
    expect(refresh).toHaveBeenCalledOnce();
    expect(command).toHaveBeenCalledTimes(1);
    await draw({ receipt: status });
    expect(container.querySelector('[role="tabpanel"][data-state="active"]')?.closest("[hidden][inert]")).not.toBeNull();

    await draw({ receipt: "available", ttl: 45 });
    expect(visibleStatus()).toContain("Saved.");
    expect(field("posts-per-day").value).toBe("4");
    expect(field("repost-ttl").value).toBe("45");
    expect(button("Save Schedule").disabled).toBe(true);
    await click(button("Keep my edits"));
    expect(field("posts-per-day").value).toBe("4");
    expect(button("Save Schedule").disabled).toBe(false);
    expect(command).toHaveBeenCalledTimes(1);
  });

  it("drops the hidden editor and historical text when focus revalidation reports lost role", async () => {
    await draw({ receipt: "available" });
    await click(button("Check schedule"));
    await enter("posts-per-day", "4");
    await draw({ receipt: 503 });
    expect(button("Retry status")).toBeDefined();

    sessionRole = "member";
    await act(async () => window.dispatchEvent(new Event("focus")));
    await vi.waitFor(() => expect(container.textContent).toContain("Your workspace or role changed"));
    expect(container.textContent).not.toMatch(/Instagram connected|earlier connection result|Retry status/);
    expect(container.querySelector("#posts-per-day")).toBeNull();
    expect(command).not.toHaveBeenCalled();
  });

  function stubDriveNavigation() {
    vi.stubGlobal("window", Object.create(window, { location: { value: { assign, hash: window.location.hash } } }));
  }

  it("holds Drive over Integrations tab switches while the start is deferred", async () => {
    stubDriveNavigation();
    const start = Promise.withResolvers<Response>();
    const currentRead = Promise.withResolvers<void>();
    command.mockReturnValueOnce(start.promise);
    refresh.mockReturnValueOnce(currentRead.promise);
    await draw({ tab: "integrations", drive: "empty" });
    await click(button("Reconnect Google Drive"));
    const opening = button("Opening Google...");
    await chooseTab("Publishing");
    expect(opening.closest("[hidden][inert]")).not.toBeNull();
    expect(document.activeElement?.closest("[hidden], [inert]")).toBeNull();
    await chooseTab("Connections");
    expect(button("Opening Google...")).toBe(opening);
    expect(opening.disabled).toBe(true);
    expect(button("Add folder").disabled).toBe(true);
    await click(opening);
    expect(command).toHaveBeenCalledTimes(1);

    await act(async () => start.resolve(Response.json({ authorizationUrl: AUTHORIZE })));
    expect(assign).not.toHaveBeenCalled();
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(button("Checking Google Drive…").disabled).toBe(true);
    await act(async () => currentRead.resolve());
    expect(button("Reconnect Google Drive").disabled).toBe(false);
    expect(command).toHaveBeenCalledTimes(1);
  });

  it("holds Drive controls during a slow return refresh even across a second tab visit", async () => {
    stubDriveNavigation();
    const currentRead = Promise.withResolvers<void>();
    command.mockResolvedValueOnce(Response.json({ authorizationUrl: AUTHORIZE }));
    refresh.mockReturnValueOnce(currentRead.promise);
    await draw({ tab: "integrations", drive: "connected" });
    await click(button("Reconnect Google Drive"));
    expect(assign).toHaveBeenCalledExactlyOnceWith(AUTHORIZE);
    await act(async () => {
      window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    const checking = button("Checking Google Drive…");
    await chooseTab("Publishing");
    expect(checking.closest("[hidden][inert]")).not.toBeNull();
    expect(document.activeElement?.closest("[hidden], [inert]")).toBeNull();
    await chooseTab("Connections");
    expect(button("Checking Google Drive…")).toBe(checking);
    for (const control of [checking, button("Disconnect"), button("Add folder"), button("Sync Now")]) {
      expect(control.disabled).toBe(true);
      await click(control);
    }
    await act(async () => currentRead.resolve());
    expect(button("Reconnect Google Drive").disabled).toBe(false);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(command).toHaveBeenCalledExactlyOnceWith(`/api/workspaces/${SCOPE.workspaceId}/drive/connect`, expect.objectContaining({ method: "POST" }));
    expect(assign).toHaveBeenCalledTimes(1);
  });
});

describe("Telegram identity and group actions", () => {
  it("copies the full group command and replaces it when a new link is issued", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const link = (payload: string) => Response.json({
      link: `https://t.me/example_test_bot?startgroup=bind-${payload}`, expiresInSeconds: 900,
    });
    command.mockResolvedValueOnce(link("first")).mockResolvedValueOnce(link("second"));
    await draw({ tab: "connections" });
    expect(container.textContent).toContain("Removing a group won’t transfer it");
    await click(button("Add a Telegram group"));
    expect(container.textContent).toContain("/start@example_test_bot bind-first");
    const picker = container.querySelector<HTMLAnchorElement>('a[href*="startgroup"]')!;
    picker.addEventListener("click", event => event.preventDefault());
    await click(picker);
    expect(container.textContent).toContain("No confirmation from Storydump?");
    expect(container.textContent).toContain("Get a new link before retrying");
    expect(container.textContent).toContain("use a different group");
    await click(button("Copy command"));
    expect(writeText).toHaveBeenCalledExactlyOnceWith("/start@example_test_bot bind-first");
    expect(command).toHaveBeenCalledOnce();
    await click(button("Get a new link"));
    expect(container.textContent).not.toContain("bind-first");
    expect(container.textContent).not.toContain("No confirmation from Storydump?");
    await click(button("Copy command"));
    expect(writeText).toHaveBeenLastCalledWith("/start@example_test_bot bind-second");
    expect(command).toHaveBeenCalledTimes(2);
  });

  it("keeps Copy command accessible when the browser denies clipboard access", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) } });
    command.mockResolvedValueOnce(Response.json({
      link: "https://t.me/example_test_bot?startgroup=bind-example", expiresInSeconds: 900,
    }));
    await draw({ tab: "connections" });
    await click(button("Add a Telegram group"));
    await click(button("Copy command"));
    expect(visibleStatus().join(" ")).toContain("select the text and copy it by hand");
    expect(button("Copy command").getAttribute("aria-label")).toBe("Copy command");
    expect(container.textContent).toContain("/start@example_test_bot bind-example");
  });

  it("keeps the group instructions in place and inert while checking access on return", async () => {
    command.mockResolvedValueOnce(Response.json({
      link: "https://t.me/example_test_bot?startgroup=bind-example", expiresInSeconds: 900,
    }));
    await draw({ tab: "connections" });
    await click(button("Add a Telegram group"));
    const link = container.querySelector('a[href*="startgroup"]')!;
    const pending = Promise.withResolvers<Response>();
    vi.stubGlobal("fetch", () => pending.promise);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(link.isConnected).toBe(true);
    expect(link.closest("[hidden]")).toBeNull();
    expect(link.closest("[inert]")).not.toBeNull();
    await act(async () => pending.resolve(Response.json({ user: null })));
    expect(container.textContent).not.toContain("bind-example");
  });

  it("withholds identity controls and group starts when the identity list is unreadable", async () => {
    await draw({ tab: "integrations", linked: null });
    expect(container.textContent).toContain("Telegram link status is unavailable.");
    expect(container.textContent).not.toMatch(/Link Telegram|Unlink|Add a Telegram group|Link your Telegram account/);
    expect(command).not.toHaveBeenCalled();
  });

  it("keeps an uncertain group removal on hold and never confirms it from a later empty list", async () => {
    command.mockResolvedValueOnce(Response.json({ bindingId: "binding-fixture", state: "active" }));
    await draw({ tab: "integrations", bound: true });
    await click(button("Remove"));
    await click(button("Remove group"));
    expect(visibleStatus()).toContain("We couldn’t confirm whether the change went through.");
    expect(button("Remove").disabled).toBe(true);
    expect(button("Add a Telegram group").disabled).toBe(true);
    await draw();
    expect(visibleStatus()).not.toContain("Saved.");
    expect(button("Add a Telegram group").disabled).toBe(false);
    expect(command).toHaveBeenCalledExactlyOnceWith(
      "/api/workspaces/workspace/bindings/binding-fixture", { method: "DELETE" },
    );
  });

  it("holds group mint while unlink is sending, while fresh session is unavailable, and after actual unlink", async () => {
    const response = Promise.withResolvers<Response>();
    command.mockReturnValueOnce(response.promise);
    await draw({ tab: "integrations" });
    expect(button("Add a Telegram group").disabled).toBe(false);
    await click(button("Unlink"));
    await click(button("Unlink Telegram"));
    expect(button("Add a Telegram group").disabled).toBe(true);
    await click(button("Add a Telegram group"));
    expect(command).toHaveBeenCalledOnce();

    sessionUnavailable = true;
    await act(async () => response.resolve(Response.json({ outcome: "unlinked" })));
    expect(button("Add a Telegram group").disabled).toBe(true);
    expect(visibleStatus()).toContain("The change was accepted but the saved value isn’t confirmed yet.");
    expect(refresh).not.toHaveBeenCalled();
    sessionUnavailable = false;
    sessionLinked = undefined;
    await click(button("Check saved value"));
    expect(refresh).not.toHaveBeenCalled();
    expect(button("Add a Telegram group").disabled).toBe(true);

    sessionLinked = null;
    await click(button("Check saved value"));
    expect(refresh).not.toHaveBeenCalled();
    await draw({ linked: null });
    expect(visibleStatus()).toContain("The change was accepted but the saved value isn’t confirmed yet.");
    expect(container.textContent).not.toContain("Link Telegram");

    sessionLinked = false;
    await click(button("Check saved value"));
    expect(refresh).toHaveBeenCalledOnce();
    await draw({ linked: null });
    expect(visibleStatus()).toContain("The change was accepted but the saved value isn’t confirmed yet.");
    await draw({ linked: true });
    expect(button("Add a Telegram group").disabled).toBe(true);
    expect(visibleStatus()).not.toContain("Telegram unlinked. Link it again here whenever you like.");
    await draw({ linked: false });
    expect(visibleStatus()).toContain("Telegram unlinked. Link it again here whenever you like.");
    expect(container.textContent).not.toContain("Add a Telegram group");
    expect(button("Link Telegram").disabled).toBe(false);
    expect(command).toHaveBeenCalledExactlyOnceWith("/api/me/telegram", { method: "DELETE" });
  });

  it("keeps a member's personal unlink available and verifies a malformed acknowledgment as uncertain", async () => {
    const role = "member";
    command.mockResolvedValueOnce(Response.json({}));
    sessionRole = role;
    await draw({ tab: "integrations", role });
    await click(button("Unlink"));
    await click(button("Unlink Telegram"));
    expect(visibleStatus()).toContain("We couldn’t confirm whether the change went through.");
    expect(refresh).toHaveBeenCalledOnce();
    await draw({ role });
    expect(button("Unlink").disabled).toBe(false);
    expect(visibleStatus()).not.toContain("Telegram unlinked. Link it again here whenever you like.");
    expect(container.textContent).not.toContain("Add a Telegram group");
    expect(command).toHaveBeenCalledExactlyOnceWith("/api/me/telegram", { method: "DELETE" });
  });
});

describe("Settings display during a focus check", () => {
  it("does not turn the temporary edit lock into a publishing warning", async () => {
    await draw({ tab: "general" });
    const warning = "Check the saved publishing setting before changing approvals.";
    const labels = () => ["posting_hours_start", "posting_hours_end", "schedule-zone"].map(
      id => container.querySelector(`#${id}`)?.textContent,
    );
    expect(labels()).toEqual(["12 AM", "6 AM", "UTC"]);
    expect(container.textContent).not.toContain(warning);
    const pending = Promise.withResolvers<Response>();
    vi.stubGlobal("fetch", () => pending.promise);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(field("approval-position-returning").closest("[inert]")).toBeTruthy();
    expect(labels()).toEqual(["12 AM", "6 AM", "UTC"]);
    expect(document.querySelector('[role="listbox"]')).toBeNull();
    expect(container.textContent).not.toContain(warning);
    await act(async () => pending.resolve(Response.json({ user: null })));
  });

  it("keeps a confirmed folder change and its saved shares visible", async () => {
    await draw({ tab: "connections", drive: "connected" });
    command.mockResolvedValueOnce(Response.json({ sourceId: "source-fixture", state: "paused" }));
    await click(button("Remove"));
    const mix = {
      protocol_version: 2, revision: 2, mode: "equal", supported_actions: ["set_enabled"],
      rows: [{ source_id: "remaining", name: "Remaining folder", provider: "gdrive",
        state: "active", enabled: true, ratio: "1", target_share: "1" }],
      destinations: [],
    };
    await draw({ tab: "connections", drive: "empty", mix });
    const summary = [...container.querySelectorAll("p")].find(p => p.textContent?.startsWith("Posting mix:"));
    expect(summary?.textContent).toContain("Remaining folder");
    const pending = Promise.withResolvers<Response>();
    vi.stubGlobal("fetch", () => pending.promise);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(summary?.isConnected).toBe(true);
    expect(summary?.closest("[inert]")).toBeTruthy();
    expect(button("Add folder").disabled).toBe(true);
    await act(async () => pending.resolve(Response.json({ user: null })));
  });

  it("keeps a pending folder removal confirmation in place but disabled on refocus", async () => {
    const mix = {
      protocol_version: 2, revision: 1, mode: "equal", supported_actions: ["set_enabled"],
      rows: [{ source_id: "source-fixture", name: "Example folder", provider: "gdrive",
        state: "active", enabled: true, ratio: "1", target_share: "1" }],
      destinations: [],
    };
    await draw({ tab: "connections", drive: "connected", mix });
    await click(button("Remove"));
    const confirm = button("Confirm remove");
    const pending = Promise.withResolvers<Response>();
    vi.stubGlobal("fetch", () => pending.promise);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(button("Confirm remove")).toBe(confirm);
    expect(confirm.disabled).toBe(true);
    expect(command).not.toHaveBeenCalled();
    await act(async () => pending.resolve(Response.json({ user: null })));
    expect(confirm.isConnected).toBe(false);
  });
});

describe("Drive writes with missing successful response bodies", () => {
  it("holds another add until actual source data returns", async () => {
    command.mockResolvedValueOnce(Response.json({
      parent: "root", truncated: false, folders: [{ id: "folder-fixture", name: "Example folder" }],
    })).mockResolvedValueOnce(new Response(null, { status: 204 }));
    await draw({ tab: "integrations", drive: "empty" });
    await click(button("Add folder"));
    await click(button("Use this folder", document.body));
    expect(visibleStatus()).toContain("We couldn’t confirm whether the change went through.");
    expect(container.textContent).not.toContain("Nothing was added");
    expect(button("Add folder").disabled).toBe(true);
    expect(command).toHaveBeenCalledTimes(2);
    await draw({ drive: "connected" });
    expect(button("Add folder").disabled).toBe(false);
    expect(visibleStatus()).not.toContain("Saved.");
    expect(command).toHaveBeenCalledTimes(2);
  });

  it("does not claim removal from a bare 2xx and holds until a source reread", async () => {
    command.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await draw({ tab: "integrations", drive: "connected" });
    await click(button("Remove"));
    expect(visibleStatus()).toContain("We couldn’t confirm whether the change went through.");
    expect(button("Remove").disabled).toBe(true);
    await draw({ drive: "empty" });
    expect(container.textContent).not.toContain("Example folder");
    expect(button("Add folder").disabled).toBe(false);
    expect(visibleStatus()).not.toContain("Saved.");
    expect(command).toHaveBeenCalledExactlyOnceWith(
      "/api/workspaces/workspace/sources/source-fixture", { method: "DELETE" },
    );
  });
});

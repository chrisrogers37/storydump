// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import Link from "next/link";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MobileNavigation } from "@/components/dashboard/sidebar";
import { NavDrawer } from "@/components/dashboard/nav-drawer";
import { ScopedDashboardHeader, WorkspaceContextBoundary } from "@/components/dashboard/workspace-context-boundary";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import type { SettingsSearch } from "@/lib/dashboard-links";
import SettingsPage from "./page";

const { guard, workspaceFetch, refresh, push, replace, watcher } = vi.hoisted(() => ({
  guard: vi.fn(), workspaceFetch: vi.fn(), refresh: vi.fn(), push: vi.fn(), replace: vi.fn(),
  watcher: { current: undefined as undefined | ((source: "selection" | "focus") => void) },
}));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: guard }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", async (actual) => ({
  ...(await actual<typeof import("@/lib/session")>()), getSessionToken: async () => null,
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ refresh, push, replace }),
  usePathname: () => "/dashboard/settings",
}));
vi.mock("@/lib/workspace-context-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/workspace-context-client")>()),
  watchWorkspaceSession: (callback: typeof watcher.current) => {
    watcher.current = callback;
    return { close: () => { watcher.current = undefined; } };
  },
}));

const A: WorkspaceContext = { userId: "person", workspaceId: "workspace-a", name: "Example A", role: "admin", state: "active" };
const B = { ...A, workspaceId: "workspace-b", name: "Example B" };
const RESULT = "77777777-7777-4777-8777-777777777777";
const RESULT_PATH = `connection-results/${RESULT}`;
const FINAL_SETTINGS = `/dashboard/settings?tab=accounts&connection=${RESULT}`;
const ACCOUNT = "55555555-5555-4555-8555-555555555555";
const v2Row = (id: string, name: string, ratio: string) => ({
  source_id: id, name, provider: "gdrive", state: "active", enabled: Number(ratio) > 0, ratio, target_share: ratio,
});
const v2 = (rev = 8, first = "0.5", second = "0.5", mode = "equal") => ({
  protocol_version: 2, revision: rev, mode, supported_actions: ["save_custom", "set_enabled", "reset_equal"],
  rows: [v2Row("one", "Event photos", first), v2Row("two", "Products", second)], destinations: [],
});
const withPolicy = (mix: ReturnType<typeof v2>) => ({
  ...mix, past_posts_available: true,
  rows: [{ ...mix.rows[0], provider: "instagram_past_posts", origin_handle: "synthetic" }, ...mix.rows.slice(1)],
});
const policy = (revision: number, age: number) => ({
  schema_version: 1, revision, policy: { minimum_age_days: age, include_credited: false, include_unknown: false },
  bounds: { minimum_age_days: { min: 0, max: 36500 } }, capabilities: { editable: ["minimum_age_days"] },
});
const v1Row = (id: string, name: string, ratio: number | null) =>
  ({ source_id: id, name, provider: "gdrive", state: "active", ratio, media_count: 8, effective: (ratio ?? 0) * 100 });
const v1 = (first: number | null = 0.5, second: number | null = 0.5) => ({
  rows: [v1Row("one", "Event photos", first), v1Row("two", "Products", second)],
});

const request = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
let session: WorkspaceContext | null;
let unreadSession: boolean;
let sessionOverride: (() => Promise<Response>) | null;

function currentSessionReply() {
  return Response.json({ user: session ? {
    userId: session.userId, activeWorkspaceId: session.workspaceId, workspaces: [{ ...session, id: session.workspaceId }],
  } : null });
}
let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  // Mounted protection has no dependency on browser storage.
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage denied"); });
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("Storage denied"); });
  session = A;
  document.cookie = `${WORKSPACE_COOKIE}=${A.workspaceId}; path=/`;
  unreadSession = false;
  sessionOverride = null;
  request.mockResolvedValue(Response.json({}, { status: 503 }));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url !== "/api/auth/session") return request(url, init);
    if (sessionOverride) return sessionOverride();
    if (unreadSession) return Response.json({ user: null, error: "session_unavailable" }, { status: 503 });
    return currentSessionReply();
  });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function draw(mix: unknown, { scope = A, failed, plain = false, fromAddress = false, resultStatus = 200, currentRevision = 8 }: {
  scope?: WorkspaceContext;
  failed?: string;
  plain?: boolean;
  fromAddress?: boolean;
  resultStatus?: 200 | 404 | 503;
  currentRevision?: number;
} = {}) {
  guard.mockResolvedValue({
    context: scope, workspaceId: scope.workspaceId,
    session: { userId: scope.userId, workspaces: [{ id: scope.workspaceId, name: scope.name, role: scope.role }] },
  });
  const reads: Record<string, unknown> = {
    "": { id: scope.workspaceId, state: "active", tz: "UTC", defaults: { repost_ttl_days: 30, skip_ttl_days: 7 },
      ...(fromAddress ? { posts_per_day: 1, posting_hours_start: 9, posting_hours_end: 18 } : {}) },
    stats: { media_by_state: {} },
    accounts: { accounts: fromAddress ? [{
      id: ACCOUNT, state: "active", credential_status: "active", handle: "fixture_creator", display_name: "Fixture creator",
    }] : [] },
    [RESULT_PATH]: {
      account_id: ACCOUNT, outcome: "connected_history_off", history_enabled: false, mix_revision: 8, current_mix_revision: currentRevision,
    },
    sources: { sources: [] }, bindings: { bindings: [] }, members: { members: [] },
    drive: { drive: null }, "category-mix": mix, tokens: { tokens: [] }, invitations: { invitations: [] },
  };
  workspaceFetch.mockImplementation(async (path: string) => {
    if (path === RESULT_PATH && resultStatus !== 200) return { ok: false, status: resultStatus };
    return failed === path ? { ok: false, status: 503 } : { ok: true, data: reads[path] };
  });
  const query: SettingsSearch = fromAddress ? Object.fromEntries(new URLSearchParams(window.location.search)) : {};
  const page = await SettingsPage({ searchParams: Promise.resolve(query) });
  await act(async () => root.render(
    <WorkspaceContextBoundary key={plain ? scope.workspaceId : "same shell"} scope={scope}>
      <Link id="sidebar" href="/dashboard/queue">Queue shortcut</Link>
      <a id="chooser" href="/workspaces">Switch workspace</a>
      {/* The connection result intentionally uses a document link. */}
      {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
      <a id="callback" href="/dashboard/settings?tab=general#posting-mix">Open current mix</a>
      <NavDrawer />
      <ScopedDashboardHeader user={{
        displayName: "Example", isOps: false, userId: scope.userId, activeWorkspaceId: scope.workspaceId,
        workspaces: [{ ...scope, id: scope.workspaceId }], telegramLinked: false, telegramDisplayName: null,
      }} />
      <MobileNavigation />
      {page}
    </WorkspaceContextBoundary>,
  ));
}

function visible(el: Element) { return !el.closest("[hidden], [aria-hidden='true']"); }
function button(text: string) {
  const found = Array.from(document.querySelectorAll<HTMLButtonElement>("button"))
    .find((el) => visible(el) && (el.textContent?.trim() === text || el.getAttribute("aria-label") === text));
  if (!found) throw new Error(`Missing button: ${text}`);
  return found;
}
function field(part: string) {
  return [...document.querySelectorAll<HTMLInputElement>("input[inputmode='decimal']")]
    .find((el) => visible(el) && el.getAttribute("aria-label")?.includes(part));
}
function visibleStatus() {
  return [...document.querySelectorAll("[role='status']")].filter(visible).map((el) => el.textContent).join(" ");
}
async function click(node: HTMLElement) { await act(async () => node.click()); }
async function enter(part: string, value: string) {
  const input = field(part)!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function chooseTab(label: string) {
  const tab = [...container.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((el) => el.textContent === label)!;
  await act(async () => {
    tab.focus();
    tab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  });
  return tab;
}
async function editV2() {
  await click(button("Edit percentages"));
  await enter("Event photos", "60.");
  await enter("Products", "40.00");
}
function policyAge() {
  return [...container.querySelectorAll<HTMLInputElement>('input[id$="-age"]')].find(visible);
}

async function changePolicyAge(value: string) {
  const input = policyAge()!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function setLegacyMode(name: string, value: string) {
  const select = container.querySelector<HTMLSelectElement>(`select[aria-label="${name} weighting"]`)!;
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

const writes = () => request.mock.calls.filter(([, init]) => init?.method === "PUT");

it.each([1, 2])("keeps the protocol %i mix mounted but inert while refocusing", async version => {
  await draw(version === 1 ? v1() : v2());
  if (version === 2) await click(button("Edit percentages"));
  await enter("Event photos", "60.");
  const input = field("Event photos")!;
  const pending = Promise.withResolvers<Response>();
  sessionOverride = () => pending.promise;
  await act(async () => watcher.current?.("focus"));
  expect(field("Event photos")).toBe(input);
  expect(input.closest("[inert]")).toBeTruthy();
  expect(visibleStatus()).not.toContain("unavailable");
  await act(async () => pending.resolve(currentSessionReply()));
  expect(field("Event photos")).toBe(input);
  expect(input.closest("[inert]")).toBeNull();
  expect(input.value).toBe("60.");
  expect(writes()).toHaveLength(0);
});

describe("provider receipt recovery with mounted drafts", () => {
  function openReceipt() {
    window.history.replaceState(null, "", FINAL_SETTINGS);
    // Simulate only the router's history commit. The next draw reads the
    // resulting URL and invokes the real Settings server component again.
    replace.mockImplementation((href: string) => window.history.replaceState(null, "", href));
  }

  function schedule() {
    return container.querySelector<HTMLInputElement>('#posts-per-day:not([hidden])');
  }

  async function draftSchedule() {
    const input = schedule()!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "4");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }

  const receipt = () => container.querySelector('[aria-labelledby="instagram-connection-result"]')!.textContent!;
  const off = withPolicy(v2(8, "0", "1"));
  const on = withPolicy(v2(9));

  async function previewPastPosts() {
    openReceipt();
    await draw(off, { fromAddress: true });
    await click(button("Check schedule"));
    request.mockResolvedValueOnce(Response.json({ ...on, revision: 8 }));
    await click(button("Instagram past posts @synthetic"));
    expect(receipt()).toContain("Google Drive folder");
    expect(receipt()).toContain("You can turn them on");
    expect(receipt()).toContain("Open Queue");
  }

  it.each(["preview", "save"])("stops offering past posts when activation is withdrawn during %s", async (step) => {
    if (step === "save") await previewPastPosts();
    else {
      openReceipt();
      await draw(off, { fromAddress: true });
      await click(button("Check schedule"));
    }
    request.mockResolvedValueOnce(Response.json({ error: "past_posts_not_activated" }, { status: 503 }));
    await click(button(step === "save" ? "Confirm" : "Instagram past posts @synthetic"));
    expect(receipt()).toContain("Past posts were left Off.");
    expect(receipt()).toContain("Google Drive folder");
    expect(receipt()).not.toContain("You can turn them on");
    expect(writes()).toHaveLength(step === "save" ? 1 : 0);
    await draw(off, { fromAddress: true });
    expect(receipt()).toContain("You can turn them on");
  });

  it.each(["mix", "receipt"])("remembers a member’s newer %s through a delayed read only in that workspace", async (read) => {
    openReceipt();
    session = { ...A, role: "member" };
    const options = { scope: session, fromAddress: true };
    await draw(off, options);
    expect(receipt()).toContain("Google Drive folder");
    if (read === "mix") await draw(on, options);
    else await draw(off, { ...options, currentRevision: 9, failed: "category-mix" });
    expect(receipt()).toContain("The posting mix has changed");
    await draw(off, options);
    expect(receipt()).toContain("The posting mix has changed");
    expect(receipt()).not.toMatch(/Google Drive|turn past posts on/);

    session = { ...B, role: "member" };
    document.cookie = `${WORKSPACE_COOKIE}=${B.workspaceId}; path=/`;
    await draw(off, { scope: session, fromAddress: true });
    expect(receipt()).toContain("Google Drive folder");
    expect(receipt()).toContain("A workspace owner or admin can turn past posts on");
    expect(writes()).toHaveLength(0);
  });

  it("retires Off guidance as soon as the editor saves, even if the mix read fails or lags", async () => {
    await previewPastPosts();
    request.mockResolvedValueOnce(Response.json(on));
    await click(button("Confirm"));
    expect(writes()).toHaveLength(1);
    expect(refresh).toHaveBeenCalledOnce();
    expect(receipt()).toContain("Past posts were left Off.");
    expect(receipt()).toContain("The posting mix has changed");
    expect(receipt()).not.toMatch(/Google Drive|turn them on/);
    await draw(off, { fromAddress: true, failed: "category-mix" });
    expect(receipt()).not.toMatch(/Google Drive|turn them on/);
    await draw(off, { fromAddress: true });
    expect(receipt()).not.toMatch(/Google Drive|turn them on/);
    expect(receipt()).toContain("Check schedule");
  });

  it.each([false, true])("waits for a saved read after a lost mix reply, even after discard=%s", async (discard) => {
    await previewPastPosts();
    const saved = Promise.withResolvers<Response>();
    request.mockReturnValueOnce(saved.promise);
    await click(button("Confirm"));
    expect(writes()).toHaveLength(1);
    expect(receipt()).not.toMatch(/Google Drive|turn them on|mix has changed/);
    await act(async () => saved.reject(new Error("lost reply")));
    expect(visibleStatus()).toContain("couldn’t confirm");
    expect(receipt()).toContain("Past posts were left Off.");
    expect(receipt()).not.toMatch(/Google Drive|turn them on|mix has changed/);
    if (discard) {
      const connections = await chooseTab("Connections");
      await click(button("Discard and continue"));
      expect(connections.getAttribute("aria-selected")).toBe("true");
      expect(receipt()).toContain("Past posts were left Off.");
      expect(receipt()).not.toMatch(/Google Drive|turn them on|mix has changed/);
    }
    await draw(off, { fromAddress: true });
    expect(receipt()).toContain("Google Drive folder");
    expect(receipt()).toContain("You can turn them on");
  });

  it("keeps exact percentages and schedule through 503, permanent 404 and a deliberate return without the receipt", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true });
    await click(button("Check schedule"));
    await editV2();
    await draftSchedule();

    await draw(v2(), { fromAddress: true, resultStatus: 503 });
    expect(visibleStatus()).toContain("Your work is held here");
    expect(field("Event photos")).toBeUndefined();
    expect(container.textContent).not.toContain("Fixture creator");
    expect(window.location.search).toContain(RESULT);
    await click(button("Retry status"));
    expect(refresh).toHaveBeenCalledOnce();
    await draw(v2(), { fromAddress: true });
    expect(field("Event photos")?.value).toBe("60.");
    expect(field("Products")?.value).toBe("40.00");
    expect(schedule()?.value).toBe("4");
    expect(button("Save Schedule").disabled).toBe(true);

    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    expect(field("Event photos")).toBeUndefined();
    expect(() => button("Open Connections")).toThrow();
    await click(button("Continue to Settings"));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(replace).toHaveBeenCalledExactlyOnceWith("/dashboard/settings", { scroll: false });
    expect(window.location.pathname).toBe("/dashboard/settings");
    expect(window.location.search).toBe("");
    expect(document.activeElement).not.toBe(container.querySelector('[role="tab"][aria-selected="true"]'));
    workspaceFetch.mockClear();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    expect(workspaceFetch.mock.calls).not.toContainEqual([RESULT_PATH, A.workspaceId]);
    expect(container.textContent).not.toContain("Instagram connection result");
    expect(field("Event photos")?.value).toBe("60.");
    expect(schedule()?.value).toBe("4");
    const general = container.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')!;
    expect(general.textContent).toBe("Publishing");
    expect(document.activeElement).toBe(general);

    const accounts = await chooseTab("Connections");
    expect(accounts.getAttribute("aria-selected")).toBe("false");
    await click(button("Keep and switch tab"));
    expect(accounts.getAttribute("aria-selected")).toBe("true");
    await chooseTab("Publishing");
    expect(field("Event photos")?.value).toBe("60.");
    expect(field("Products")?.value).toBe("40.00");
    expect(schedule()?.value).toBe("4");
    expect(schedule()?.closest("[hidden], [inert]")).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it("focuses the restored Accounts tab and leaves normal refresh focus alone afterward", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true });
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    await click(button("Continue to Settings"));
    await draw(v2(), { fromAddress: true });

    const accounts = container.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')!;
    expect(accounts.textContent).toBe("Connections");
    expect(document.activeElement).toBe(accounts);

    const queue = container.querySelector<HTMLAnchorElement>("#sidebar")!;
    queue.focus();
    await draw(v2(), { fromAddress: true });
    expect(document.activeElement).toBe(queue);
  });

  it("waits for a usable editor when entering from an expired receipt", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    await click(button("Continue to Settings"));
    await draw(v2(), { fromAddress: true, failed: "stats" });
    expect(container.querySelector('[role="tab"]')).toBeNull();
    expect(container.textContent).toContain("We couldn’t load all your settings");

    await draw(v2(), { fromAddress: true });
    expect(document.activeElement).toBe(container.querySelector('[role="tab"][aria-selected="true"]'));
    expect(document.activeElement?.textContent).toBe("Publishing");
  });

  it("leaves focus where the person moves it while continuing", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    const continuation = button("Continue to Settings");
    continuation.focus();
    await click(continuation);
    const queue = container.querySelector<HTMLAnchorElement>("#sidebar")!;
    queue.focus();

    await draw(v2(), { fromAddress: true });
    expect(container.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Publishing");
    expect(document.activeElement).toBe(queue);
  });

  it("does not carry a focus request past a competing Settings link", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    await click(button("Continue to Settings"));
    expect(replace).toHaveBeenCalledOnce();

    window.history.replaceState(null, "", "/dashboard/settings?tab=integrations");
    await draw(v2(), { fromAddress: true, failed: "stats" });
    expect(container.querySelector('[role="tab"]')).toBeNull();

    window.history.replaceState(null, "", "/dashboard/settings");
    await draw(v2(), { fromAddress: true });
    expect(container.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Publishing");
    expect(document.activeElement).not.toBe(container.querySelector('[role="tab"][aria-selected="true"]'));
  });

  it("cancels pending editor focus when workspace access is held during the return", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    const continuation = button("Continue to Settings");
    continuation.focus();
    await click(continuation);
    expect(replace).toHaveBeenCalledOnce();

    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    await draw(v2(), { fromAddress: true });
    expect(visibleStatus()).toContain("Workspace access is temporarily unavailable");

    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    const general = container.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')!;
    expect(general.textContent).toBe("Publishing");
    expect(general.closest("[hidden], [inert]")).toBeNull();
    expect(document.activeElement).not.toBe(general);
  });

  it("keeps legacy weights on the same owner when the expired result is cleared", async () => {
    openReceipt();
    await draw(v1(), { fromAddress: true });
    await click(button("Check schedule"));
    await enter("Event photos", "60.");
    await draftSchedule();
    await draw(v1(), { fromAddress: true, resultStatus: 404 });
    await click(button("Continue to Settings"));
    expect(window.location.search).toBe("");
    await draw(v1(), { fromAddress: true, resultStatus: 404 });
    expect(field("Event photos")?.value).toBe("60.");
    expect(schedule()?.value).toBe("4");
    expect(request).not.toHaveBeenCalled();
  });

  it("allows an explicit retry when the current workspace could not be verified", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    unreadSession = true;
    await click(button("Continue to Settings"));
    expect(visibleStatus()).toContain("We couldn’t verify your workspace. Try again.");
    expect(replace).not.toHaveBeenCalled();
    expect(window.location.search).toContain(RESULT);

    unreadSession = false;
    await click(button("Continue to Settings"));
    expect(replace).toHaveBeenCalledExactlyOnceWith("/dashboard/settings", { scroll: false });
    expect(request).not.toHaveBeenCalled();
  });

  it("drops a delayed successful verification after workspace access changes", async () => {
    openReceipt();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    const oldReply = currentSessionReply();
    const pending = Promise.withResolvers<Response>();
    sessionOverride = () => pending.promise;
    await click(button("Continue to Settings"));
    expect(button("Checking workspace…").disabled).toBe(true);

    sessionOverride = null;
    session = B;
    await act(async () => watcher.current?.("selection"));
    await act(async () => pending.resolve(oldReply));
    expect(container.textContent).toContain("Your workspace or role changed");
    expect(window.location.search).toContain(RESULT);
    expect(replace).not.toHaveBeenCalled();
    expect(request).not.toHaveBeenCalled();
  });

  it.each([{ ...A, role: "member" as const }, B, null])("blocks clean continuation after the session changes to %j", async (next) => {
    openReceipt();
    await draw(v2(), { fromAddress: true });
    await click(button("Check schedule"));
    await editV2();
    await draw(v2(), { fromAddress: true, resultStatus: 404 });
    const continueButton = button("Continue to Settings");
    session = next;
    await click(continueButton);
    expect(replace).not.toHaveBeenCalled();
    expect(window.location.search).toContain(RESULT);
    expect(container.textContent).not.toContain("Fixture creator");
    expect(field("Event photos")).toBeUndefined();
    expect(container.textContent).toContain("Choose workspace");
    expect(request).not.toHaveBeenCalled();
  });
});

describe("mounted protocol 2", () => {
  it.each(["stats", "category-mix"])("keeps exact text through a separate %s 503 and a revision below the conflict floor", async (failed) => {
    request.mockResolvedValueOnce(Response.json({ error: "mix_conflict", current_revision: 10 }, { status: 409 }));
    await draw(v2());
    await editV2();
    await click(button("Save percentages"));
    expect(writes()).toHaveLength(1);
    await draw(v2(), { failed });
    expect(field("Event photos")).toBeUndefined();
    expect(container.textContent).not.toContain("60.");
    await draw(v2(9));
    expect(field("Event photos")).toBeUndefined();
    expect(visibleStatus()).toContain("Waiting for the current posting mix");
    await draw(v2(10, "0.7", "0.3"));
    expect(container.textContent).toContain("yours 60.%");
    expect(container.textContent).toContain("yours 40.00%");
    await click(button("Use my percentages on the current mix"));
    expect(field("Event photos")?.value).toBe("60.");
    expect(field("Products")?.value).toBe("40.00");
    expect(writes()).toHaveLength(1);
    request.mockResolvedValueOnce(Response.json(v2(11, "0.6", "0.4", "custom")));
    await click(button("Save percentages"));
    expect(JSON.parse(String(writes()[1][1]?.body))).toMatchObject({ expected_revision: 10 });
  });

  it.each([true, false])("reconciles a lost reply through a fresh saved read, matching=%s", async (matches) => {
    request.mockRejectedValueOnce(new Error("lost reply"));
    await draw(v2());
    await editV2();
    await click(button("Save percentages"));
    expect(visibleStatus()).toContain("couldn’t confirm");
    await draw(v2(), { failed: "category-mix" });
    expect(visibleStatus()).toContain("couldn’t confirm");
    await draw(matches ? v2(9, "0.6", "0.4", "custom") : v2());
    if (matches) {
      expect(visibleStatus()).toContain("now matches the changes");
      expect(field("Event photos")).toBeUndefined();
    } else {
      expect(container.textContent).toContain("yours 60.%");
      expect(visibleStatus()).toContain("differs from your request");
      expect(() => button("Save percentages")).toThrow();
    }
    expect(writes()).toHaveLength(1);
  });

  it("requires a new preview after an unavailable read, without queuing a write", async () => {
    const label = "Event photos (Google Drive)";
    const off = {
      ...v2(8, "0", "1"),
    };
    request.mockResolvedValueOnce(Response.json(off));
    await draw(v2());
    const toggle = container.querySelector<HTMLElement>(`[role="switch"][aria-label="${label}"]`)!;
    await click(toggle);
    expect(request.mock.calls[0][0]).toMatch(/\/category-mix\/preview$/);
    await draw(v2(), { failed: "category-mix" });
    expect(container.textContent).not.toContain("Confirm change");
    await draw(v2());
    expect(button("Preview again")).toBeDefined();
    expect(writes()).toHaveLength(0);
    expect(request).toHaveBeenCalledOnce();
  });

  it("does not forward a write when the edit-time session check is unavailable", async () => {
    await draw(v2());
    await editV2();
    unreadSession = true;
    await click(button("Save percentages"));
    expect(field("Event photos")).toBeUndefined();
    expect(writes()).toHaveLength(0);
    unreadSession = false;
    await click(button("Check saved mix"));
    await draw(v2());
    expect(field("Event photos")?.value).toBe("60.");
  });

  it.each(["toggle", "reset"])("keeps a confirmed %s tracked through verification and a lost PUT reply", async (change) => {
    const isToggle = change === "toggle";
    const original = isToggle ? v2() : v2(8, "0.7", "0.3", "custom");
    const preview = isToggle ? v2(8, "0", "1") : v2();
    const saved = { ...preview, revision: 9 };
    const access = Promise.withResolvers<Response>();
    const result = Promise.withResolvers<Response>();
    request.mockResolvedValueOnce(Response.json(preview)).mockReturnValueOnce(result.promise);
    await draw(original);
    if (isToggle) {
      await click(container.querySelector<HTMLElement>('[role="switch"][aria-label="Event photos (Google Drive)"]')!);
    } else {
      await click(button("Reset to equal"));
    }

    sessionOverride = () => access.promise;
    const confirm = button("Confirm");
    const cancel = button("Cancel");
    expect(cancel.disabled).toBe(false);
    // The second click reaches the pre-render handler, before React has
    // disabled the button. The owner must already hold the confirmed action.
    await act(async () => {
      confirm.click();
      cancel.click();
    });
    expect(button("Cancel").disabled).toBe(true);
    await click(button("Cancel"));
    expect(writes()).toHaveLength(0);

    sessionOverride = null;
    await act(async () => access.resolve(currentSessionReply()));
    expect(writes()).toHaveLength(1);
    expect(JSON.parse(String(writes()[0][1]?.body))).toMatchObject({
      action: isToggle ? "set_enabled" : "reset_equal", expected_revision: 8,
    });
    expect(button("Cancel").disabled).toBe(true);
    await act(async () => result.reject(new Error("lost reply")));
    expect(visibleStatus()).toContain("couldn’t confirm");
    await draw(saved);
    expect(visibleStatus()).toContain("now matches the changes");
    expect(writes()).toHaveLength(1);
  });

  it.each([true, false])("keeps preview rows through refocus and requires verified access (success %s)", async ok => {
    request.mockResolvedValueOnce(Response.json(v2(8, "0", "1")));
    await draw(v2());
    await click(container.querySelector<HTMLElement>('[role="switch"][aria-label="Event photos (Google Drive)"]')!);
    const confirm = button("Confirm");
    const pending = Promise.withResolvers<Response>();
    sessionOverride = () => pending.promise;
    await act(async () => watcher.current?.("focus"));
    expect(button("Confirm")).toBe(confirm);
    expect(confirm.closest("[inert]")).toBeTruthy();
    await act(async () => pending.resolve(ok ? currentSessionReply() : Response.json({}, { status: 503 })));
    if (ok) {
      expect(button("Confirm")).toBe(confirm);
      expect(confirm.closest("[inert]")).toBeNull();
    } else {
      sessionOverride = null;
      await act(async () => watcher.current?.("focus"));
      expect(button("Preview again")).toBeDefined();
    }
    expect(writes()).toHaveLength(0);
  });

  it("invalidates a confirmed preview after an intervening workspace hold, even with the same page read", async () => {
    const access = Promise.withResolvers<Response>();
    request.mockResolvedValueOnce(Response.json(v2(8, "0", "1")));
    await draw(v2());
    await click(container.querySelector<HTMLElement>('[role="switch"][aria-label="Event photos (Google Drive)"]')!);
    sessionOverride = () => access.promise;
    await click(button("Confirm"));

    sessionOverride = null;
    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    expect(visibleStatus()).toContain("Workspace access is temporarily unavailable");
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    // No server render has changed the page read id.
    expect(button("Preview again")).toBeDefined();
    await act(async () => access.resolve(currentSessionReply()));
    expect(writes()).toHaveLength(0);
    expect(request).toHaveBeenCalledOnce();
    expect(button("Preview again").disabled).toBe(false);
  });

  it("keeps a custom Save tracked when Cancel and an edit arrive before React commits the verification hold", async () => {
    const access = Promise.withResolvers<Response>();
    const result = Promise.withResolvers<Response>();
    await draw(v2());
    await editV2();
    request.mockReturnValueOnce(result.promise);
    sessionOverride = () => access.promise;
    const save = button("Save percentages");
    const cancel = button("Cancel");
    const input = field("Event photos")!;
    expect(cancel.disabled).toBe(false);
    await act(async () => {
      save.click();
      cancel.click();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "70.");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(button("Cancel").disabled).toBe(true);
    expect(input.disabled).toBe(true);
    expect(input.value).toBe("60.");
    expect(writes()).toHaveLength(0);

    sessionOverride = null;
    await act(async () => access.resolve(currentSessionReply()));
    expect(writes()).toHaveLength(1);
    expect(JSON.parse(String(writes()[0][1]?.body))).toMatchObject({
      action: "save_custom", rows: [{ source_id: "one", ratio: "0.6" }, { source_id: "two", ratio: "0.4" }],
    });
    await act(async () => result.reject(new Error("lost reply")));
    expect(visibleStatus()).toContain("couldn’t confirm");
    await draw(v2(9, "0.6", "0.4", "custom"));
    expect(visibleStatus()).toContain("now matches the changes");
    expect(writes()).toHaveLength(1);
  });

  it("marks all removed rows and does not silently pick the legacy write format", async () => {
    await draw(v2());
    await editV2();
    await draw({ ...v2(9), rows: [] });
    expect(container.textContent).toContain("removed since you started");
    expect(container.textContent).toContain("yours 40.00%");
    await draw({ ...v2(9), rows: [{ source_id: "broken" }] });
    expect(field("Event photos")).toBeUndefined();
    await draw(v1());
    expect(visibleStatus()).toContain("format changed");
    expect(() => button("Save mix")).toThrow();
    await draw(v2(9));
    expect(container.textContent).toContain("yours 60.%");
    expect(writes()).toHaveLength(0);
  });
});

describe("sources removed during mix recovery", () => {
  it.each(["stats", "category-mix"])("only offers discard after %s failed and the entire source list was removed", async (failed) => {
    await draw(v2());
    await editV2();
    await draw(v2(), { failed });
    await draw({ ...v2(9), rows: [] });
    expect(container.textContent).toContain("yours 60.%");
    expect(() => button("Use my percentages on the current mix")).toThrow();
    expect(() => button("Save percentages")).toThrow();
    await click(button("Discard my percentages"));
    expect(container.textContent).toContain("No sources are connected yet");
    expect(() => button("Discard my percentages")).toThrow();
    expect(writes()).toHaveLength(0);
  });

  it.each(["stats", "category-mix"])("keeps Cancel after %s failed and the pending toggle's source was removed", async (failed) => {
    request.mockResolvedValueOnce(Response.json(v2(8, "0", "1")));
    await draw(v2());
    await click(container.querySelector<HTMLElement>('[role="switch"][aria-label="Event photos (Google Drive)"]')!);
    await draw(v2(), { failed });
    await draw({ ...v2(9), rows: [v2Row("two", "Products", "1")] });
    expect(container.textContent).toContain("This source is no longer in the mix");
    expect(() => button("Confirm")).toThrow();
    await click(button("Cancel"));
    expect(container.textContent).not.toContain("This source is no longer in the mix");
    expect(writes()).toHaveLength(0);
  });
});

describe("independent source policy state", () => {
  it("keeps the exact policy draft across access, Stats and mix holds and discards it for a removed source", async () => {
    const original = withPolicy(v2());
    request.mockResolvedValueOnce(Response.json(policy(4, 90)));
    await draw(original);
    await click(button("Past posts settings"));
    await changePolicyAge("0120");
    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    expect(policyAge()).toBeUndefined();
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    expect(policyAge()?.value).toBe("0120");
    for (const failed of ["stats", "category-mix"]) {
      await draw(original, { failed });
      expect(policyAge()).toBeUndefined();
      await draw(original);
      expect(policyAge()?.value).toBe("0120");
    }
    expect(request).toHaveBeenCalledOnce();

    await draw({ ...original, revision: 9, rows: original.rows.slice(1) });
    await draw({ ...original, revision: 10 });
    expect(policyAge()).toBeUndefined();
    request.mockResolvedValueOnce(Response.json(policy(5, 91)));
    await click(button("Past posts settings"));
    expect(policyAge()?.value).toBe("91");
  });

  it("keeps policy through a newer mix acknowledgment and still requires review at a changed policy revision", async () => {
    const original = withPolicy(v2(8, "0.7", "0.3", "custom"));
    const saved = withPolicy(v2(9));
    request.mockResolvedValueOnce(Response.json(policy(4, 90)));
    await draw(original);
    await click(button("Past posts settings"));
    await changePolicyAge("0120");

    request.mockResolvedValueOnce(Response.json(withPolicy(v2()))).mockResolvedValueOnce(Response.json(saved));
    await click(button("Reset to equal"));
    await click(button("Confirm"));
    expect(visibleStatus()).toContain("Waiting for the current posting mix");
    expect(policyAge()).toBeUndefined();
    await draw(saved);
    expect(policyAge()?.value).toBe("0120");

    request.mockResolvedValueOnce(Response.json({ error: "policy_conflict", current_revision: 5 }, { status: 409 }))
      .mockResolvedValueOnce(Response.json(policy(5, 91)));
    await click(button("Save settings"));
    const policyWrite = writes().find(([path]) => path.endsWith("/policy"));
    expect(JSON.parse(String(policyWrite?.[1]?.body))).toMatchObject({ expected_revision: 4 });
    expect(policyAge()?.value).toBe("0120");
    expect(container.textContent).toContain("saved 91");
    expect(button("Save settings").disabled).toBe(true);
    await click(button("Keep my changes on these settings"));
    expect(button("Save settings").disabled).toBe(false);
    expect(writes().filter(([path]) => path.endsWith("/policy"))).toHaveLength(1);
  });
});

describe("mounted legacy weights", () => {
  it.each(["stats", "category-mix"])("retains exact modes and text through %s 503 and compares raw ratios", async (failed) => {
    const mixed = { rows: [...v1().rows, v1Row("three", "Outtakes", null)] };
    await draw(mixed);
    await enter("Event photos", "60.");
    await enter("Products", "40.00");
    const mode = container.querySelector<HTMLSelectElement>('select[aria-label="Outtakes weighting"]')!;
    await act(async () => {
      mode.value = "off";
      mode.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await draw(mixed, { failed });
    expect(field("Event photos")).toBeUndefined();
    await draw({ rows: [...v1(0.5001, 0.4999).rows, v1Row("four", "New folder", null)] });
    expect(container.textContent).toContain("saved 50.01% · weight changed");
    expect(container.textContent).toContain("Outtakes: yours Off · saved — · removed");
    expect(container.textContent).toContain("New folder: yours — · saved Automatic · added");
    await click(button("Use my weights on the current mix"));
    expect(field("Event photos")?.value).toBe("60.");
    expect(field("Products")?.value).toBe("40.00");
    expect(writes()).toHaveLength(0);
  });

  it("keeps the fresh wire precision of untouched legacy weights when rebasing a different edit", async () => {
    const automatic = v1Row("third", "Outtakes", null);
    const before = { rows: [...v1().rows, automatic] };
    const concurrent = { rows: [...v1(0.5001, 0.4999).rows, automatic] };
    await draw(before);
    await setLegacyMode("Outtakes", "off");
    await draw(concurrent);
    expect(container.textContent).toContain("saved 50.01% · weight changed");
    expect(container.textContent).toContain("saved 49.99% · weight changed");
    await click(button("Use my weights on the current mix"));
    expect(field("Event photos")?.value).toBe("50.01");
    expect(field("Products")?.value).toBe("49.99");
    request.mockResolvedValueOnce(Response.json(concurrent))
      .mockResolvedValueOnce(Response.json({ rows: [...concurrent.rows.slice(0, 2), v1Row("third", "Outtakes", 0)] }));
    await click(button("Save mix"));
    expect(writes()).toHaveLength(1);
    expect(JSON.parse(String(writes()[0][1]?.body))).toEqual({ rows: [
      { source_id: "one", ratio: 0.5001 }, { source_id: "two", ratio: 0.4999 }, { source_id: "third", ratio: 0 },
    ] });
  });

  it("compares a fresh legacy read immediately before a deliberate PUT", async () => {
    request.mockResolvedValueOnce(Response.json(v1(0.5001, 0.4999)));
    await draw(v1());
    await enter("Event photos", "60.");
    await enter("Products", "40.00");
    await click(button("Save mix"));
    expect(request).toHaveBeenCalledOnce();
    expect(writes()).toHaveLength(0);
    expect(visibleStatus()).toContain("Check the current saved weights");
    await draw(v1(0.5001, 0.4999));
    await click(button("Use my weights on the current mix"));
    request.mockResolvedValueOnce(Response.json(v1(0.5001, 0.4999))).mockResolvedValueOnce(Response.json(v1(0.6, 0.4)));
    await click(button("Save mix"));
    expect(writes()).toHaveLength(1);
    expect(JSON.parse(String(writes()[0][1]?.body))).toEqual({ rows: [
      { source_id: "one", ratio: 0.6 }, { source_id: "two", ratio: 0.4 },
    ] });
  });

  it("locks legacy edits and discard in the same batch as Save, then invalidates a delayed baseline GET across a hold", async () => {
    const comparison = Promise.withResolvers<Response>();
    await draw(v1());
    await enter("Event photos", "60.");
    await enter("Products", "40.00");
    request.mockReturnValueOnce(comparison.promise);
    const save = button("Save mix");
    const discard = button("Discard edits");
    const input = field("Event photos")!;
    await act(async () => {
      save.click();
      discard.click();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "70.");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(button("Discard edits").disabled).toBe(true);
    expect(input.disabled).toBe(true);
    expect(input.value).toBe("60.");

    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    await act(async () => comparison.resolve(Response.json(v1())));
    expect(request).toHaveBeenCalledOnce();
    expect(writes()).toHaveLength(0);
    expect(field("Event photos")?.value).toBe("60.");
    expect(button("Save mix").disabled).toBe(false);
  });

  it.each([true, false])("checks a lost legacy reply, matching=%s, without replay", async (matches) => {
    request.mockResolvedValueOnce(Response.json(v1())).mockRejectedValueOnce(new Error("lost reply"));
    await draw(v1());
    await enter("Event photos", "60.");
    await enter("Products", "40.00");
    await click(button("Save mix"));
    await draw(v1(), { failed: "stats" });
    expect(visibleStatus()).toContain("couldn’t confirm");
    await draw(matches ? v1(0.6, 0.4) : v1());
    expect(container.textContent).toContain(matches ? "now matches the changes" : "yours 60.%");
    expect(field("Event photos")?.value).toBe(matches ? "60" : undefined);
    expect(writes()).toHaveLength(1);
  });
});

describe("scope and deliberate departure", () => {
  describe.each(["legacy", "versioned"] as const)("direct %s save verification", (protocol) => {
    it.each(["signed out", "503", "malformed"] as const)("handles a %s session reply before sending any mix request", async (state) => {
      const isLegacy = protocol === "legacy";
      const original = isLegacy ? v1() : v2();
      await draw(original);
      if (isLegacy) {
        await enter("Event photos", "60.");
        await enter("Products", "40.00");
      } else {
        await editV2();
      }

      if (state === "signed out") session = null;
      if (state === "503") unreadSession = true;
      if (state === "malformed") sessionOverride = async () => Response.json({});
      await click(button(isLegacy ? "Save mix" : "Save percentages"));
      expect(field("Event photos")).toBeUndefined();
      expect(request).not.toHaveBeenCalled();

      // Refresh the same mounted owner and scope, without a watcher event
      // unmounting it. Explicit sign-out must clear the text on its own.
      session = A;
      unreadSession = false;
      sessionOverride = null;
      await draw(original);
      if (state === "signed out") {
        if (isLegacy) {
          expect(field("Event photos")?.value).toBe("50");
          expect(button("Save mix").disabled).toBe(true);
        } else {
          expect(field("Event photos")).toBeUndefined();
          expect(button("Edit percentages").disabled).toBe(false);
        }
      } else {
        expect(field("Event photos")?.value).toBe("60.");
        expect(field("Products")?.value).toBe("40.00");
      }
      expect(request).not.toHaveBeenCalled();
    });
  });

  describe.each(["legacy", "versioned"] as const)("%s write after a verified session", (protocol) => {
    it.each([
      [401, "unauthenticated", "retire"],
      [401, "http_401", "retire"],
      [403, "http_403", "retire"],
      [404, "http_404", "retire"],
      [403, "cross_site", "retain"],
      [400, "invalid_mix_sum_not_one", "retain"],
      [503, "target_router_unreachable", "review"],
    ] as const)("handles HTTP %s %s with %s", async (status, error, disposition) => {
      const isLegacy = protocol === "legacy";
      const original = isLegacy ? v1() : v2();
      await draw(original);
      if (isLegacy) {
        await enter("Event photos", "60.");
        await enter("Products", "40.00");
        request.mockResolvedValueOnce(Response.json(original));
      } else {
        await editV2();
      }
      const verified = vi.fn(async () => currentSessionReply());
      sessionOverride = verified;
      request.mockResolvedValueOnce(Response.json({ error }, { status }));
      await click(button(isLegacy ? "Save mix" : "Save percentages"));

      expect(writes()).toHaveLength(1);
      if (disposition === "retire") {
        expect(field("Event photos")).toBeUndefined();
        expect(verified).toHaveBeenCalledTimes(2);
        expect(refresh).toHaveBeenCalledOnce();
        await draw(original);
        expect(field("Event photos")?.value).toBe(isLegacy ? "50" : undefined);
      } else if (disposition === "retain") {
        expect(field("Event photos")?.value).toBe("60.");
        expect(verified).toHaveBeenCalledOnce();
        expect(refresh).not.toHaveBeenCalled();
      } else {
        expect(visibleStatus()).toContain("couldn’t confirm");
        await draw(original);
        expect(container.textContent).toContain("yours 60.%");
      }
      expect(writes()).toHaveLength(1);
    });
  });

  describe.each(["legacy comparison", "versioned preview"] as const)("%s after a positive session check", (kind) => {
    it.each([
      [401, "unauthenticated", true],
      [403, "http_403", true],
      [404, "http_404", true],
      [403, "cross_site", false],
      [503, "target_router_unreachable", false],
    ] as const)("handles HTTP %s %s without forwarding a PUT", async (status, error, retire) => {
      const isLegacy = kind === "legacy comparison";
      const original = isLegacy ? v1() : v2();
      await draw(original);
      const verified = vi.fn(async () => currentSessionReply());
      sessionOverride = verified;
      request.mockResolvedValueOnce(Response.json({ error }, { status }));
      if (isLegacy) {
        await enter("Event photos", "60.");
        await enter("Products", "40.00");
        await click(button("Save mix"));
        expect(field("Event photos")).toBeUndefined();
      } else {
        await click(container.querySelector<HTMLElement>('[role="switch"][aria-label="Event photos (Google Drive)"]')!);
        expect(() => button("Confirm")).toThrow();
      }

      const expectedRecheck = isLegacy || retire || status === 503;
      expect(verified).toHaveBeenCalledTimes(expectedRecheck ? 2 : 1);
      expect(refresh).toHaveBeenCalledTimes(expectedRecheck ? 1 : 0);
      await draw(original);
      if (isLegacy) {
        expect(field("Event photos")?.value).toBe(retire ? "50" : "60.");
      } else if (status === 503) {
        expect(button("Preview again").disabled).toBe(false);
        expect(() => button("Confirm")).toThrow();
      } else {
        expect(() => button("Preview again")).toThrow();
        expect(button("Edit percentages").disabled).toBe(false);
      }
      expect(request).toHaveBeenCalledOnce();
      expect(writes()).toHaveLength(0);
    });
  });

  it("opens a scope-neutral Stay or Discard prompt from the fallback chooser during a watcher 503", async () => {
    await draw(v2());
    await editV2();
    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    const chooser = [...container.querySelectorAll<HTMLAnchorElement>('a[href="/workspaces"]')]
      .find((link) => link.textContent === "Choose workspace")!;
    expect(chooser).toBeDefined();
    const followed = vi.fn((event: Event) => event.preventDefault());
    chooser.addEventListener("click", followed);

    // Keyboard activation delivers the same click before native navigation.
    await act(async () => {
      chooser.focus();
      chooser.click();
    });
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.closest("[hidden], [inert], [aria-hidden='true']")).toBeNull();
    expect(dialog?.textContent).not.toContain(A.name);
    expect(dialog?.textContent).not.toContain("Admin");
    expect(() => button("Keep and switch tab")).toThrow();
    expect(followed).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(button("Stay"));
    await click(button("Stay"));
    await vi.waitFor(() => expect(document.activeElement).toBe(chooser));

    // The retained text is available if verification recovers.
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    expect(field("Event photos")?.value).toBe("60.");
    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    const retryChooser = [...container.querySelectorAll<HTMLAnchorElement>('a[href="/workspaces"]')]
      .find((link) => link.textContent === "Choose workspace")!;
    retryChooser.addEventListener("click", followed);
    await click(retryChooser);
    await click(button("Discard and continue"));
    expect(followed).toHaveBeenCalledOnce();
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    expect(field("Event photos")).toBeUndefined();
    expect(writes()).toHaveLength(0);
  });

  it("holds during a transient identity read and discards when the verified selection changes", async () => {
    await draw(v2());
    await editV2();
    unreadSession = true;
    await act(async () => watcher.current?.("selection"));
    expect(field("Event photos")).toBeUndefined();
    unreadSession = false;
    await act(async () => watcher.current?.("selection"));
    expect(field("Event photos")?.value).toBe("60.");
    session = B;
    await act(async () => watcher.current?.("selection"));
    expect(field("Event photos")).toBeUndefined();
    await draw(v2(), { scope: B, plain: true });
    expect(field("Event photos")).toBeUndefined();
    expect(writes()).toHaveLength(0);
  });

  it.each([{ ...A, role: "member" as const }, { ...A, userId: "new-person" }, null])(
    "never displays the old draft after scope loses its match: %j",
    async (next) => {
      await draw(v1());
      await enter("Event photos", "60.");
      session = next;
      await act(async () => watcher.current?.("selection"));
      expect(field("Event photos")).toBeUndefined();
      expect(writes()).toHaveLength(0);
    },
  );

  it("offers Stay, Keep and explicit Discard for the real keyboard-driven tabs", async () => {
    await draw(v2());
    await editV2();
    const account = await chooseTab("Connections");
    expect(account.getAttribute("aria-selected")).toBe("false");
    await click(button("Stay"));
    expect(field("Event photos")?.value).toBe("60.");
    await chooseTab("Connections");
    await click(button("Keep and switch tab"));
    expect(account.getAttribute("aria-selected")).toBe("true");
    await vi.waitFor(() => expect(document.activeElement?.id).toBe(account.id));
    expect(field("Event photos")).toBeUndefined();
    await chooseTab("Publishing");
    expect(field("Event photos")?.value).toBe("60.");
    await chooseTab("Connections");
    await click(button("Discard and continue"));
    await chooseTab("Publishing");
    expect(field("Event photos")).toBeUndefined();
    expect(writes()).toHaveLength(0);
  });

  it.each(["sidebar", "chooser", "callback"])("holds the %s link before committing and never promises Keep", async (id) => {
    await draw(v2());
    await editV2();
    const anchor = document.getElementById(id)!;
    const followed = vi.fn((event: Event) => event.preventDefault());
    anchor.addEventListener("click", followed);
    await click(anchor);
    expect(followed).not.toHaveBeenCalled();
    expect(() => button("Keep and switch tab")).toThrow();
    await click(button("Stay"));
    await vi.waitFor(() => expect(document.activeElement?.id).toBe(anchor.id));
    expect(field("Event photos")?.value).toBe("60.");
    await click(anchor);
    await click(button("Discard and continue"));
    expect(followed).toHaveBeenCalledOnce();
    expect(field("Event photos")).toBeUndefined();
  });

  it("keeps a mix draft when staying on the page from the bottom bar", async () => {
    await draw(v2());
    await editV2();
    const calendar = document.querySelector<HTMLElement>('nav a[href="/dashboard/media/calendar"]')!;
    const followed = vi.fn((event: Event) => event.preventDefault());
    calendar.addEventListener("click", followed);
    await click(calendar);
    await click(button("Stay"));
    expect(followed).not.toHaveBeenCalled();
    expect(field("Event photos")?.value).toBe("60.");
    await click(calendar);
    await click(button("Discard and continue"));
    expect(followed).toHaveBeenCalledOnce();
  });

  it("leaves the phone drawer open on Stay and closes it when the link is followed", async () => {
    await draw(v2());
    await editV2();
    await click(button("Open navigation"));
    const queue = document.querySelector<HTMLElement>('[data-slot="sheet-content"] a[href="/dashboard/queue"]')!;
    const followed = vi.fn((event: Event) => event.preventDefault());
    queue.addEventListener("click", followed);
    await click(queue);
    await click(button("Stay"));
    expect(document.querySelector('[data-slot="sheet-content"]')).not.toBeNull();
    await vi.waitFor(() => expect(document.activeElement).toBe(queue));
    await click(queue);
    await click(button("Discard and continue"));
    expect(followed).toHaveBeenCalledOnce();
    expect(document.querySelector('[data-slot="sheet-content"]')).toBeNull();
  });

  it("retains edits when an account check withdraws the pending sign-out action", async () => {
    await draw(v2());
    await editV2();
    await click(document.querySelector("header summary")!);
    await click(document.querySelector("header details details summary")!);
    const trigger = button("Sign out of all devices");
    await click(trigger);
    const pending = Promise.withResolvers<Response>();
    sessionOverride = () => pending.promise;
    await act(async () => watcher.current?.("selection"));
    expect(trigger.isConnected).toBe(false);
    await act(async () => pending.resolve(currentSessionReply()));
    await click(button("Discard and continue"));
    expect(request).not.toHaveBeenCalled();
    expect(field("Event photos")?.value).toBe("60.");
    expect(visibleStatus()).toContain("Your edits are still here");
    await click(button("Cancel"));
    await click(button("Edit percentages"));
    expect(visibleStatus()).not.toContain("Your edits are still here");
  });

  it.each(["Sign out", "Sign out of all devices"])("guards %s before the sign-out POST", async (label) => {
    await draw(v2());
    await editV2();
    await click(document.querySelector("header summary")!);
    if (label === "Sign out of all devices") await click(document.querySelector("header details details summary")!);
    await click(button(label));
    expect(request).not.toHaveBeenCalled();
    await click(button("Stay"));
    expect(field("Event photos")?.value).toBe("60.");
    await vi.waitFor(() => expect(document.activeElement).toBe(button(label)));
    expect(button(label).closest("details:not([open])")).toBeNull();
    await click(button(label));
    await click(button("Discard and continue"));
    expect(button("Couldn't sign out. Try again").closest("details:not([open])")).toBeNull();
    expect(request).toHaveBeenCalledExactlyOnceWith(
      label === "Sign out" ? "/api/auth/logout" : "/api/auth/logout?everywhere=1",
      label === "Sign out"
        ? { method: "POST" }
        : { method: "POST", mode: "same-origin", headers: { Accept: "application/json" } },
    );
  });
});

// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { deriveSettings } from "@/lib/dashboard-payloads";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { parseSourceMix } from "@/lib/source-mix";
import type { Destination } from "@/lib/types";
import { WorkspaceContextBoundary, WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { AccountConnectionScope, AccountsTab } from "./accounts-tab";
import { ConnectionResultBanner } from "./connection-result-banner";
import { ScheduleDraftProvider } from "./schedule-draft";
import { SettingsEditorReads } from "./editor-read-state";
import { GeneralTab } from "./general-tab";
import { MixDrafts } from "./mix-drafts";
import { SourceMixCard } from "./source-mix-card";
import { VisitedSettingsPanel, SettingsTabs, SettingsTabSelection } from "./settings-tabs";
import { TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

vi.mock("next/navigation", () => ({ useSearchParams: () => null, useRouter: () => ({ refresh: vi.fn() }) }));

const WS = "workspace-example";
const RETURN_URL = "https://api.instagram.com/oauth/authorize?state=synthetic";
const NOTHING_NEW = "No new Instagram connection was found. Open Connections to see your accounts or try again.";
const ID = "ig-example";
const NAME = "example_creator";
const named: Destination = {
  id: ID, handle: NAME, display_name: null, state: "reauth_required", tz: null,
  provider_account_ref: "manual:example_creator", next_slot_at: null, last_posted_at: null,
  credential_status: "expired", credential_connected_at: "2026-12-01T12:00:00Z",
};
type WireRow = Pick<Destination, "id" | "credential_status" | "credential_connected_at">;

function response(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status });
}

function preview({
  mode = "manual", history = true, reconnect = false, saved = false, revision = 8, rows = [], folders = 1,
}: {
  mode?: "manual" | "api" | "simulation" | "unknown";
  history?: boolean;
  reconnect?: boolean;
  saved?: boolean;
  revision?: number;
  rows?: WireRow[];
  folders?: number;
} = {}) {
  const share = String(1 / (folders + 1));
  const reset = history && !reconnect ? {
    applies: true,
    mode_after: "equal",
    rows_after: [
      { source_id: null, provider: "instagram_past_posts", name: null, target_share: share },
      ...Array.from({ length: folders }, (_, i) => ({
        source_id: `drive-${i}`, provider: "gdrive", name: `Example photos ${i + 1}`, target_share: share,
      })),
    ],
  } : null;
  return response({
    past_posts_available: history,
    account_id: reconnect ? ID : null,
    entry: reconnect ? "reconnect" : "add",
    handle: reconnect ? NAME : null,
    history: reconnect
      ? { editable: false, default: null, saved_enabled: saved }
      : { editable: history, default: history, saved_enabled: null },
    expected_mix_revision: revision,
    preview_version: 1,
    reset,
    connection_status: {
      workspace_id: WS,
      api_publishing_enabled: mode === "unknown" ? null : mode !== "manual",
      dry_run_mode: mode === "simulation",
      accounts: rows,
    },
  });
}

const fetchMock = vi.fn<typeof fetch>();
const assign = vi.fn();
const scrollIntoView = vi.fn();
const originalScroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
let host: HTMLDivElement;
let root: Root;

function select(id: string) {
  document.cookie = `${WORKSPACE_COOKIE}=${id}; path=/`;
}

function button(label: string) {
  const match = [...document.querySelectorAll("button")].find((el) => el.textContent?.trim() === label);
  if (!match) throw Error(`Missing action: ${label}`);
  return match;
}

const scope = {
  userId: "actor-example", workspaceId: WS, name: "Example studio", role: "owner", state: "active",
} as const;

function ConnectionFixture({ children, ready = true }: { children: ReactNode; ready?: boolean }) {
  return (
    <SettingsEditorReads scope={scope} ready={ready} revision="read" fallback={null}>
      <AccountConnectionScope workspaceId={WS}>{children}</AccountConnectionScope>
    </SettingsEditorReads>
  );
}

function mount(accounts: Destination[] = []) {
  act(() => root.render(
    <ConnectionFixture>
      <AccountsTab isAdmin workspaceId={WS} accounts={accounts} />
    </ConnectionFixture>,
  ));
}

async function press(label: string) {
  await act(async () => button(label).click());
}

const dialog = () => document.querySelector('[role="dialog"]');
const methods = () => fetchMock.mock.calls.map(([, init]) => init?.method ?? "GET");

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  assign.mockReset();
  scrollIntoView.mockReset();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scrollIntoView });
  const browser = Object.create(window, { location: { value: { assign, href: window.location.href } } });
  vi.stubGlobal("window", browser);
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => { throw Error("unexpected fixture request"); });
  vi.stubGlobal("fetch", fetchMock);
  select(WS);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  if (originalScroll) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", originalScroll);
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.unstubAllGlobals();
});

async function returned(event: "pageshow" | "visibilitychange" | "both" = "pageshow") {
  await act(async () => {
    if (event !== "visibilitychange") {
      window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    }
    if (event !== "pageshow") document.dispatchEvent(new Event("visibilitychange"));
  });
}

describe("Accounts connection consent", () => {
  it("opens a disclosure when history is unavailable and submits {} only after Continue", async () => {
    fetchMock.mockResolvedValueOnce(preview({ history: false })).mockResolvedValueOnce(preview({ history: false }))
      .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }));
    mount();
    await press("Connect Instagram");
    expect(dialog()?.textContent).toContain("Past-posts reuse is unavailable");
    expect(dialog()?.querySelector('[role="switch"]')).toBeNull();
    expect(methods()).toEqual(["GET"]);
    await press("Continue to Instagram");
    expect(methods()).toEqual(["GET", "GET", "POST"]);
    expect(fetchMock.mock.calls[2][1]?.body).toBe("{}");
    expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
  });

  it("blocks an unreadable preview, then unknown mode, and retries by reading only", async () => {
    fetchMock.mockResolvedValueOnce(response({}, 503)).mockResolvedValueOnce(preview({ mode: "unknown" }))
      .mockResolvedValueOnce(preview());
    mount();
    await press("Connect Instagram");
    expect(dialog()).toBeNull();
    await press("Retry choices");
    expect(dialog()).toBeNull();
    await press("Retry status");
    expect(dialog()?.textContent).toContain("Direct publishing is off");
    expect(methods()).toEqual(["GET", "GET", "GET"]);
    expect(assign).not.toHaveBeenCalled();
  });

  it.each([
    ["Connect Instagram", []],
    ["Reconnect Instagram @example_creator", [named]],
  ] as const)("restores focus to the remounted %s button after canceling a failed preview retry", async (label, accounts) => {
    fetchMock.mockResolvedValueOnce(response({}, 503));
    mountSettings(false, [...accounts]);
    await switchTab("Accounts");
    const opener = button(label);
    await press(label);
    expect(opener.disabled).toBe(true);

    await switchTab("General");
    expect(opener.isConnected).toBe(false);
    await switchTab("Accounts");
    const remountedOpener = button(label);
    expect(remountedOpener).not.toBe(opener);
    expect(remountedOpener.disabled).toBe(true);

    button("Cancel").focus();
    await press("Cancel");

    expect(remountedOpener.disabled).toBe(false);
    expect(document.activeElement).toBe(remountedOpener);
    expect(methods()).toEqual(["GET"]);
  });

  it.each(["initial", "pre-Continue"])("holds the grant when the %s preview leaves out the prospective reset", async (stage) => {
    const incomplete = await preview().json();
    delete incomplete.reset;
    if (stage === "pre-Continue") fetchMock.mockResolvedValueOnce(preview());
    fetchMock.mockResolvedValueOnce(response(incomplete));
    mount();
    await press("Connect Instagram");
    if (stage === "pre-Continue") await press("Continue to Instagram");

    expect(dialog()).toBeNull();
    expect(button("Retry choices")).toBeDefined();
    expect(methods()).toEqual(stage === "pre-Continue" ? ["GET", "GET"] : ["GET"]);
  });

  it("restores focus on keyboard Cancel and leaves for General without a grant", async () => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview());
    mount();
    const source = button("Connect Instagram");
    source.focus();
    await press("Connect Instagram");
    expect(dialog()).not.toBeNull();
    expect(document.activeElement?.textContent).toBe("Connect Instagram");
    const cancel = button("Cancel");
    cancel.focus();
    await act(async () => cancel.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(dialog()).toBeNull();
    await vi.waitFor(() => expect(document.activeElement).toBe(source));

    await press("Connect Instagram");
    const schedule = dialog()?.querySelector<HTMLAnchorElement>("a");
    expect(schedule?.getAttribute("href")).toBe("/dashboard/settings?tab=general");
    // Preserve bubbling to React, suppress jsdom's unimplemented navigation.
    document.addEventListener("click", (event) => event.preventDefault(), { once: true });
    await act(async () => schedule?.click());
    expect(dialog()).toBeNull();
    expect(methods()).toEqual(["GET", "GET"]);
  });

  it.each([
    ["Add", [], {}, "Connect Instagram", "api", "publish eligible new Stories"],
    ["Reconnect", [named], { reconnect: true, saved: true, rows: [named] }, "Reconnect Instagram @example_creator", "simulation", "simulate publishing"],
  ] as const)("asks again when mode changed before %s", async (_name, accounts, options, label, mode, copy) => {
    fetchMock.mockResolvedValueOnce(preview({ ...options, rows: [...accounts], folders: 9 }))
      .mockResolvedValueOnce(preview({ ...options, rows: [...accounts], mode, folders: 9 }))
      .mockResolvedValueOnce(preview({ ...options, rows: [...accounts], mode, folders: 9 }))
      .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }));
    mount([...accounts]);
    await press(label);
    const modal = dialog()!;
    modal.scrollTop = 500;
    button("Continue to Instagram").focus();
    await press("Continue to Instagram");

    const disclosure = modal.querySelector('[role="status"] [tabindex="-1"]');
    expect(disclosure?.textContent).toContain("Publishing settings changed");
    expect(disclosure?.textContent).toContain(copy);
    expect(document.activeElement).toBe(disclosure);
    expect(scrollIntoView.mock.contexts).toContain(disclosure);
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "start" });
    expect(methods()).toEqual(["GET", "GET"]);
    if (accounts.length) {
      expect(dialog()?.textContent).toContain("Past posts: On");
      expect(dialog()?.querySelector('[role="switch"]')).toBeNull();
    }
    await press("Continue to Instagram");
    expect(methods()).toEqual(["GET", "GET", "GET", "POST"]);
    expect(JSON.parse(String(fetchMock.mock.calls[3][1]?.body))).toEqual(accounts.length
      ? { past_posts_choice: null }
      : { past_posts_choice: { use_history: true, expected_mix_revision: 8, preview_version: 1 } });
  });

  it("shows changed mix after a refused start without a second POST", async () => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
      .mockResolvedValueOnce(response({ error: "mix_conflict" }, 409))
      .mockResolvedValueOnce(preview({ revision: 9, folders: 3 }));
    mount();
    await press("Connect Instagram");
    expect(dialog()?.textContent).toContain("50%");
    await press("Continue to Instagram");
    expect(document.activeElement?.textContent).toContain("The posting mix changed");
    expect(dialog()?.textContent).toContain("Example photos 3");
    expect(dialog()?.textContent).toContain("25%");
    expect(methods()).toEqual(["GET", "GET", "POST", "GET"]);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("connection while the dashboard rechecks access", () => {
  const session = () => response({ user: {
    userId: scope.userId, activeWorkspaceId: WS,
    workspaces: [{ id: WS, name: scope.name, role: scope.role, state: scope.state }],
  } });
  const connected = () => preview({ rows: [{ ...named, credential_status: "active" }] });

  function mountDashboard(ready = true) {
    vi.stubGlobal("BroadcastChannel", undefined);
    act(() => root.render(
      <WorkspaceContextBoundary scope={scope}>
        <WorkspacePageScope scope={scope}>
          <ConnectionFixture ready={ready}>
            <AccountsTab isAdmin={ready} workspaceId={WS} accounts={[]} />
          </ConnectionFixture>
        </WorkspacePageScope>
      </WorkspaceContextBoundary>,
    ));
  }

  async function restoreAccess() {
    fetchMock.mockResolvedValueOnce(session());
    await press("Try again");
    expect(host.querySelector("[hidden][inert]")).toBeNull();
  }

  it.each([
    ["preview", "during the hold"],
    ["preview", "after access returns"],
    ["POST", "during the hold"],
    ["POST", "after access returns"],
  ])("discards a delayed %s reply %s even when the cookie stays selected", async (phase, timing) => {
    const issued = phase === "POST";
    const pending = Promise.withResolvers<Response>();
    fetchMock.mockResolvedValueOnce(preview());
    if (issued) fetchMock.mockResolvedValueOnce(preview());
    fetchMock.mockReturnValueOnce(pending.promise).mockResolvedValueOnce(response({}, 503));
    mountDashboard();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    expect(methods()).toEqual(issued ? ["GET", "GET", "POST"] : ["GET", "GET"]);

    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/auth/session");
    expect(host.textContent).toContain("Workspace access is temporarily unavailable");
    expect(dialog()).toBeNull();
    if (timing === "after access returns") await restoreAccess();
    await act(async () => pending.resolve(issued ? response({ authorizationUrl: RETURN_URL }) : preview()));
    expect(methods().filter((method) => method === "POST")).toHaveLength(issued ? 1 : 0);
    expect(assign).not.toHaveBeenCalled();
    if (timing === "during the hold") await restoreAccess();
    expect(dialog()).toBeNull();

    if (issued) {
      fetchMock.mockResolvedValueOnce(connected());
      await press("Retry status");
      expect(host.textContent).toContain("Instagram access is now active in this workspace");
      expect(assign).not.toHaveBeenCalled();
    } else {
      fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
        .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }));
      await press("Retry choices");
      expect(methods()).not.toContain("POST");
      await press("Continue to Instagram");
      expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
    }
    expect(methods().filter((method) => method === "POST")).toHaveLength(1);
  });

  it("requires fresh choices after a Settings read fails and recovers during Continue", async () => {
    const pending = Promise.withResolvers<Response>();
    fetchMock.mockResolvedValueOnce(preview()).mockReturnValueOnce(pending.promise);
    mountDashboard();
    await press("Connect Instagram");
    await press("Continue to Instagram");

    mountDashboard(false);
    expect(host.querySelector("[hidden][inert]")).not.toBeNull();
    expect(dialog()).toBeNull();
    mountDashboard();
    await act(async () => pending.resolve(preview()));
    expect(methods()).toEqual(["GET", "GET"]);
    expect(assign).not.toHaveBeenCalled();
    expect(dialog()).toBeNull();
    fetchMock.mockResolvedValueOnce(preview());
    await press("Retry choices");
    expect(dialog()).not.toBeNull();
    expect(methods()).toEqual(["GET", "GET", "GET"]);
  });

  it("keeps the return check after an actual handoff while the shell revalidates", async () => {
    const check = Promise.withResolvers<Response>();
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
      .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }))
      .mockReturnValueOnce(check.promise).mockResolvedValueOnce(connected());
    mountDashboard();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    await returned();
    expect(fetchMock.mock.calls[3][0]).toBe("/api/auth/session");
    expect(host.querySelector("[hidden][inert]")).not.toBeNull();
    await act(async () => check.resolve(session()));
    expect(host.textContent).toContain("Instagram access is now active in this workspace");
    expect(host.querySelector("[hidden][inert]")).toBeNull();
    expect(methods()).toEqual(["GET", "GET", "POST", "GET", "GET"]);
    expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
  });
});

describe("scope and interruption", () => {
  it("drops a previous workspace’s choice before Continue, and stays held on return", async () => {
    fetchMock.mockResolvedValueOnce(preview());
    mount();
    await press("Connect Instagram");
    select("workspace-other");
    await press("Continue to Instagram");
    select(WS);
    await returned();
    expect(dialog()).toBeNull();
    expect(document.body.textContent).toContain("We can’t confirm the selected workspace");
    expect(methods()).toEqual(["GET"]);
  });

  it("suppresses a late start URL when the workspace is switched during the POST", async () => {
    const start = Promise.withResolvers<Response>();
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview()).mockReturnValueOnce(start.promise);
    mount();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    await press("Opening Instagram...");
    expect(methods()).toEqual(["GET", "GET", "POST"]);
    select("workspace-other");
    await act(async () => start.resolve(response({ authorizationUrl: RETURN_URL })));
    expect(assign).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("Choose workspace");
  });

  it("suppresses an opened flow’s stale UI after returning to another workspace", async () => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview()).mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }));
    mount();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    select("workspace-other");
    await returned("both");
    expect(assign).toHaveBeenCalledTimes(1);
    expect(methods()).toEqual(["GET", "GET", "POST"]);
    expect(document.body.textContent).toContain("Choose workspace");
  });

  it.each(["pageshow", "visibilitychange", "both"] as const)("checks current Accounts once on %s after the grant already opened", async (event) => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
      .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }))
      .mockResolvedValueOnce(preview({ rows: [{ ...named, credential_status: "active" }] }));
    mount();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    await returned(event);
    expect(dialog()).toBeNull();
    expect(document.body.textContent).toContain("Instagram access is now active in this workspace");
    expect(document.querySelector('a[href="/dashboard/settings?tab=accounts"]')?.textContent).toBe("Open Connections");
    expect(host.textContent).not.toContain("Connect Instagram");
    expect(methods()).toEqual(["GET", "GET", "POST", "GET"]);
  });

  it("says that no new connection was found when someone comes back without connecting", async () => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
      .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }))
      .mockResolvedValueOnce(preview());
    mount();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    await returned();
    expect(host.textContent).toContain(NOTHING_NEW);
    expect(host.textContent).not.toContain("Settings › Connections");
    expect(host.querySelector('a[href="/dashboard/settings?tab=accounts"]')?.textContent).toBe("Open Connections");
  });

  it("holds an unresolved return after a lost response and retries status without issuing another POST", async () => {
    fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
      .mockRejectedValueOnce(new TypeError("synthetic network loss")).mockResolvedValueOnce(response({}, 503))
      .mockResolvedValueOnce(preview({ mode: "simulation" }));
    mount();
    await press("Connect Instagram");
    await press("Continue to Instagram");
    // The check itself failed, so the page says that it does not know.
    expect(host.textContent).toContain("We don’t know yet whether Instagram connected. Choose Retry status to check again.");
    await press("Retry status");
    expect(dialog()).toBeNull();
    expect(document.body.textContent).toContain(NOTHING_NEW);
    expect(host.textContent).not.toContain("Connect Instagram");
    expect(methods()).toEqual(["GET", "GET", "POST", "GET", "GET"]);
    expect(assign).not.toHaveBeenCalled();
  });
});

const savedSchedule = { posts_per_day: 1, posting_hours_start: 9, posting_hours_end: 18, tz: "UTC" };
const settings = deriveSettings({
  id: WS,
  name: "Example studio",
  state: "active",
  ...savedSchedule,
  approval_mode: null,
  approval_ttl_minutes: null,
  dry_run_mode: false,
  is_paused: false,
  paused_at: null,
  repost_ttl_days: null,
  skip_ttl_days: null,
  caption_style: null,
  enable_ai_captions: null,
  api_publishing_enabled: false,
  offboarding_at: null,
  restorable_until: null,
  defaults: { repost_ttl_days: 90, skip_ttl_days: 15 },
  created_at: "2026-12-01T12:00:00Z",
  updated_at: null,
}, [], { media_by_state: {} });

const scheduleField = () => host.querySelector<HTMLInputElement>("#posts-per-day");
function editSchedule(value: string) {
  const field = scheduleField()!;
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", value, field);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

const settingsMix = parseSourceMix({
  protocol_version: 2, revision: 8, mode: "equal", supported_actions: ["save_custom"], destinations: [],
  rows: ["Example photos", "Example updates"].map((name, index) => ({
    source_id: `folder-${index}`, name, provider: "gdrive", state: "active", enabled: true, ratio: "0.5", target_share: "0.5",
  })),
})!;

function mountSettings(
  receipt = false,
  accounts: Destination[] = [],
  { persistGeneral = false, includeMix = false, isOwner = false }: {
    persistGeneral?: boolean;
    includeMix?: boolean;
    isOwner?: boolean;
  } = {},
) {
  const general = (
    <GeneralTab settings={settings} workspaceId={WS}
      workspaceState="active" isOwner={isOwner} isAdmin accounts={accounts}
      categoryMix={includeMix ? <SourceMixCard workspaceId={WS} data={settingsMix} editable /> : undefined} />
  );
  const editor = (
      <ConnectionFixture>
        <SettingsTabSelection initialTab="general">
          {receipt && (
            <ConnectionResultBanner workspaceId={WS} sourceMixRevision={settingsMix.revision} result={{
              outcome: "connected_history_on", accountId: null, historyEnabled: true, mixRevision: 8, currentMixRevision: 8,
            }} />
          )}
          <SettingsTabs>
            <TabsList>
              <TabsTrigger value="general">General</TabsTrigger>
              <TabsTrigger value="accounts">Accounts</TabsTrigger>
            </TabsList>
            {persistGeneral
              ? <VisitedSettingsPanel value="general">{general}</VisitedSettingsPanel>
              : <TabsContent value="general">{general}</TabsContent>}
            <TabsContent value="accounts"><AccountsTab isAdmin workspaceId={WS} accounts={accounts} /></TabsContent>
          </SettingsTabs>
        </SettingsTabSelection>
      </ConnectionFixture>
  );
  act(() => root.render(
    <ScheduleDraftProvider actorId="actor-example" workspaceId={WS} editable read={savedSchedule}>
      {includeMix ? <MixDrafts scope={scope} editable readId="read" source={settingsMix} legacy={null}>{editor}</MixDrafts> : editor}
    </ScheduleDraftProvider>,
  ));
}

async function switchTab(label: "General" | "Accounts") {
  await act(async () => button(label).dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 })));
}

it.each(["consent", "receipt"])("opens General from %s without discarding the schedule draft", async (source) => {
  mountSettings(source === "receipt");
  editSchedule("4");
  expect(scheduleField()?.value).toBe("4");
  await switchTab("Accounts");
  expect(scheduleField()).toBeNull();
  if (source === "consent") {
    fetchMock.mockResolvedValueOnce(preview());
    await press("Connect Instagram");
    await act(async () => dialog()?.querySelector<HTMLAnchorElement>("a")?.click());
  } else {
    await press("Check schedule");
  }
  expect(scheduleField()?.value).toBe("4");
  expect(host.textContent).toContain("Saved workspace check times are 9:00 AM (UTC).");
  expect(host.textContent).toContain("Unsaved draft check times are 9:00 AM, 11:15 AM, 1:30 PM, 3:45 PM (UTC).");
  expect(host.textContent).not.toContain("Posts go out at");
  await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Posting schedule"));
  expect(scrollIntoView.mock.contexts).toContain(document.activeElement);
  expect(assign).not.toHaveBeenCalled();
  expect(methods()).toEqual(source === "consent" ? ["GET"] : []);
});


it("reveals and focuses the mounted General draft from a receipt on Accounts", async () => {
  mountSettings(true, [], { persistGeneral: true });
  editSchedule("4");
  const input = scheduleField()!;
  await switchTab("Accounts");
  expect(input.closest("[hidden][inert]")).not.toBeNull();
  await press("Check schedule");
  expect(scheduleField()).toBe(input);
  expect(input.closest("[hidden], [inert]")).toBeNull();
  expect(input.value).toBe("4");
  await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Posting schedule"));
  expect(scrollIntoView.mock.contexts).toContain(document.activeElement);
  expect(methods()).toEqual([]);
});

it.each(["before consent", "after return"] as const)("shows the owner’s schedule tip %s without filling or saving anything", async (visit) => {
  const receipt = visit === "after return";
  const account: Destination = { ...named, state: "active", credential_status: "active",
    tz: "America/Los_Angeles", posts_per_day: 2, posting_hours_start: null, posting_hours_end: 2 };
  mountSettings(receipt, receipt ? [account] : [], { persistGeneral: true, isOwner: true });
  await switchTab("Accounts");
  if (receipt) {
    await press("Check schedule");
    expect(host.textContent).toContain("account schedule with overrides · 2 checks per day · 9:00 AM–2:00 AM next day · America/Los_Angeles");
  } else {
    fetchMock.mockResolvedValueOnce(preview());
    await press("Connect Instagram");
    await act(async () => dialog()?.querySelector<HTMLAnchorElement>("a")?.click());
    expect(host.textContent).not.toMatch(/account schedule|first slot/i);
  }
  const tip = [...host.querySelectorAll("details")].find((node) => node.querySelector("summary")?.textContent === "Starting out?")!;
  const before = scheduleField()?.value;
  await act(async () => tip.querySelector("summary")?.click());
  expect(tip.open).toBe(true);
  expect(tip.textContent).toContain("A new workspace checks at 10 AM, 2 PM and 6 PM.");
  expect(before).toBe("1");
  expect(scheduleField()?.value).toBe(before);
  expect(methods()).toEqual(receipt ? [] : ["GET"]);
  expect(assign).not.toHaveBeenCalled();
});

it("focuses the schedule from a receipt when General is already selected, even if a draft is incomplete", async () => {
  mountSettings(true);
  editSchedule("");
  button("Check schedule").focus();
  await press("Check schedule");

  expect(scheduleField()?.value).toBe("");
  expect(host.textContent).toContain("Saved workspace check times are 9:00 AM (UTC).");
  expect(host.textContent).not.toContain("Unsaved draft times");
  await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Posting schedule"));
  expect(scrollIntoView.mock.contexts).toContain(document.activeElement);
  expect(methods()).toEqual([]);
});

it("keeps a detected attachment behind Open Connections across Settings tab switches", async () => {
  fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
    .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }))
    .mockResolvedValueOnce(preview({ rows: [{ ...named, credential_status: "active" }] }));
  mountSettings();
  editSchedule("4");
  await switchTab("Accounts");
  await press("Connect Instagram");
  await press("Continue to Instagram");
  await returned();

  expect(host.textContent).toContain("Instagram access is now active in this workspace");
  await switchTab("General");
  expect(scheduleField()?.value).toBe("4");
  await switchTab("Accounts");

  expect(host.textContent).toContain("Instagram access is now active in this workspace");
  expect(host.querySelector('a[href="/dashboard/settings?tab=accounts"]')?.textContent).toBe("Open Connections");
  expect(host.textContent).not.toContain("Connect Instagram");
  expect(methods()).toEqual(["GET", "GET", "POST", "GET"]);
  expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
});

it("keeps an in-flight return check and Retry status across Settings tabs without replaying the grant", async () => {
  const recovery = Promise.withResolvers<Response>();
  fetchMock.mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
    .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }))
    .mockReturnValueOnce(recovery.promise)
    .mockResolvedValueOnce(preview({ mode: "simulation" }));
  mountSettings();
  editSchedule("4");
  await switchTab("Accounts");
  await press("Connect Instagram");
  await press("Continue to Instagram");
  await returned();

  await switchTab("General");
  expect(scheduleField()?.value).toBe("4");
  await switchTab("Accounts");
  expect(host.textContent).toContain("Checking Instagram accounts and publishing settings");
  expect(host.textContent).not.toContain("Connect Instagram");

  await switchTab("General");
  await act(async () => recovery.resolve(response({}, 503)));
  expect(scheduleField()?.value).toBe("4");
  await switchTab("Accounts");
  expect(host.textContent).not.toContain("Connect Instagram");
  await press("Retry status");
  expect(host.textContent).toContain(NOTHING_NEW);
  expect(host.textContent).not.toContain("Connect Instagram");
  expect(methods()).toEqual(["GET", "GET", "POST", "GET", "GET"]);
  expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
});

function mixField() {
  return [...host.querySelectorAll<HTMLInputElement>('input[inputmode="decimal"]')]
    .find((field) => field.getAttribute("aria-label")?.startsWith("Example photos"));
}

async function editMix() {
  await press("Edit percentages");
  const field = mixField()!;
  await act(async () => {
    Reflect.set(HTMLInputElement.prototype, "value", "60.", field);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

it("leaves a modified native link to the browser while a mix draft is open", async () => {
  mountSettings(false, [], { persistGeneral: true, includeMix: true });
  await editMix();
  const link = document.createElement("a");
  link.href = "/dashboard/queue";
  const follow = vi.fn((event: MouseEvent) => event.preventDefault());
  link.addEventListener("click", follow);
  host.append(link);
  await act(async () => {
    link.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, shiftKey: true }));
  });
  expect(follow).toHaveBeenCalledOnce();
  expect(mixField()?.value).toBe("60.");
  expect(document.body.textContent).not.toContain("Leave the posting mix?");
});

it.each([false, true])("guards Instagram Continue with shiftKey %s and keeps Retry choices read-only", async (shiftKey) => {
  fetchMock.mockResolvedValueOnce(response({ error: "target_router_unreachable" }, 503))
    .mockResolvedValueOnce(preview()).mockResolvedValueOnce(preview())
    .mockResolvedValueOnce(response({ authorizationUrl: RETURN_URL }));
  mountSettings(false, [], { persistGeneral: true, includeMix: true });
  await editMix();
  await switchTab("Accounts");
  await press("Keep and switch tab");
  await vi.waitFor(() => expect(document.activeElement).toBe(button("Accounts")));

  await press("Connect Instagram");
  await press("Retry choices");
  expect(methods()).toEqual(["GET", "GET"]);
  const continueButton = button("Continue to Instagram");
  await act(async () => {
    continueButton.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, shiftKey }));
  });
  expect(methods()).toEqual(["GET", "GET"]);
  expect(assign).not.toHaveBeenCalled();
  await press("Stay");
  await vi.waitFor(() => expect(document.activeElement).toBe(continueButton));
  expect(mixField()?.value).toBe("60.");

  await press("Continue to Instagram");
  await press("Discard and continue");
  expect(methods()).toEqual(["GET", "GET", "GET", "POST"]);
  expect(assign).toHaveBeenCalledExactlyOnceWith(RETURN_URL);
  expect(mixField()).toBeUndefined();
});

it("keeps both drafts and the saved account override when Check schedule returns to General", async () => {
  fetchMock.mockResolvedValueOnce(preview());
  const account: Destination = { ...named, state: "active", credential_status: "active",
    tz: "America/Los_Angeles", posts_per_day: 2, posting_hours_start: null, posting_hours_end: 2 };
  mountSettings(false, [account], { persistGeneral: true, includeMix: true });
  editSchedule("4");
  await editMix();
  await switchTab("Accounts");
  await press("Keep and switch tab");
  await press("Connect Instagram");
  await act(async () => dialog()?.querySelector<HTMLAnchorElement>("a")?.click());
  expect(scheduleField()?.value).toBe("4");
  expect(mixField()?.value).toBe("60.");
  expect(host.textContent).toContain("Saved workspace check times are 9:00 AM (UTC).");
  expect(host.textContent).toContain("Unsaved draft check times are 9:00 AM, 11:15 AM, 1:30 PM, 3:45 PM (UTC).");
  expect(host.textContent).toContain("account schedule with overrides · 2 checks per day · 9:00 AM–2:00 AM next day · America/Los_Angeles");
  await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Posting schedule"));
  expect(document.body.textContent).not.toContain("Leave the posting mix?");
  expect(methods()).toEqual(["GET"]);
  expect(assign).not.toHaveBeenCalled();
});

it("holds the receipt's programmatic document navigation until Discard", async () => {
  mountSettings(true, [], { persistGeneral: true, includeMix: true });
  await editMix();
  await press("See current status");
  expect(assign).not.toHaveBeenCalled();
  expect(mixField()?.value).toBe("60.");
  await press("Stay");
  await vi.waitFor(() => expect(document.activeElement).toBe(button("See current status")));
  await press("See current status");
  await press("Discard and continue");
  expect(assign).toHaveBeenCalledExactlyOnceWith("/dashboard");
  expect(mixField()).toBeUndefined();
});

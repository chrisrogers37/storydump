/**
 * The applied-result banner on Settings (#1644). Where past posts are
 * a choice, the Instagram callback lands on `?connection=<id>`; the page reads
 * the result the id names and says its outcome. What is pinned: each outcome's
 * sentence, the line beside a result the mix has moved past, the link to the
 * current source status, that only an id-shaped query is read, that a result
 * the API will not give stays historical-unknown, and provider flags cannot
 * prove an authorization happened.
 *
 * As in `mix-card-choice.test.tsx`, the page, an async server component, is
 * called with its doors mocked and the returned tree is read without
 * rendering; the banner itself is rendered to markup.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { createElement, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const { workspaceFetch, viewer } = vi.hoisted(() => ({
  workspaceFetch: vi.fn(),
  viewer: { role: "admin", hasMembership: true, several: true, workspaceId: "ws-1" },
}));

vi.mock("@/lib/page-guards", () => ({
  requireWorkspacePage: async () => ({
    workspaceId: viewer.workspaceId,
    context: { userId: "u-1", workspaceId: viewer.workspaceId, name: "Example Workspace", role: viewer.role, state: "active" },
    session: {
      userId: "u-1",
      workspaces: viewer.hasMembership ? [
        { id: "ws-1", name: "Example Workspace", role: viewer.role, state: "active" },
        ...(viewer.several ? [{ id: "ws-2", name: "Other Workspace", role: "member", state: "active" }] : []),
      ] : [],
    },
  }),
}));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));
vi.mock("next/navigation", () => ({ useSearchParams: () => null, useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session")>()),
  getSessionToken: async () => "tok",
}));

import SettingsPage from "./page";
import { OwnerStopScope } from "@/components/dashboard/settings/owner-connections";
import AuthErrorPage from "@/app/auth/error/page";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { ConnectionResultBanner } from "@/components/dashboard/settings/connection-result-banner";
import { SUPERSEDED_COPY, parseConnectionResult, type ConnectionResult } from "@/lib/connection-result";

const RESULT_ID = "77777777-7777-4777-8777-777777777777";

/** `connect_choice.result`, as the API answers it. */
function applied(over: Record<string, unknown> = {}) {
  return {
    account_id: "55555555-5555-4555-8555-555555555555",
    source_id: "22222222-2222-4222-8222-222222222222",
    outcome: "connected_history_on",
    history_enabled: true,
    mix_revision: 10,
    mix_reset_applied: true,
    next_action: null,
    current_mix_revision: 10,
    created_at: "2026-10-12T14:00:00+00:00",
    ...over,
  };
}

function* walk(node: ReactNode): Generator<ReactElement> {
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  if (!isValidElement(node)) return;
  yield node;
  for (const value of Object.values(node.props as Record<string, unknown>)) {
    if (isValidElement(value) || Array.isArray(value)) yield* walk(value as ReactNode);
  }
}

const ok = (data: unknown) => ({ ok: true, data });
let resultRead: unknown = ok(applied());
let mixRead: unknown;
let missingStats = false;
let matchingAccount = true;
let credential = "active";
let driveRead: unknown;
let sourcesRead: unknown;

function answer(path: string) {
  if (path.startsWith("connection-results/")) return resultRead;
  switch (path) {
    case "":
      return ok({ id: viewer.workspaceId, name: "WS", state: "active", tz: "UTC" });
    case "accounts":
      return ok({ accounts: matchingAccount ? [{
        id: "55555555-5555-4555-8555-555555555555",
        display_name: "Example creator", handle: null, credential_status: credential, state: "active",
      }] : [] });
    case "sources":
      return sourcesRead;
    case "stats":
      return missingStats ? { ok: false, status: 503 } : ok({ intents_by_state: {}, media_by_state: {}, posts_by_day: [], accounts: 0, sources: 0 });
    case "drive":
      return driveRead;
    case "category-mix":
      return mixRead;
  }
  return ok({});
}

import { resolveSettingsDestination, type SettingsSearch } from "@/lib/dashboard-links";

async function page(params: SettingsSearch) {
  const account = await SettingsPage({ searchParams: Promise.resolve(params) });
  // Passive tasks and provider inspections never mount the workspace editor.
  const editor = resolveSettingsDestination(params).kind === "legacy";
  if (editor) {
    expect(account.type).toBe(OwnerStopScope);
    expect(account.key).toBe("u-1");
    expect(account.props.userId).toBe("u-1");
  }
  const scoped = editor ? account.props.children : account;
  expect(scoped.type).toBe(WorkspacePageScope);
  expect(scoped.props.scope.workspaceId).toBe(viewer.workspaceId);
  const tree = scoped.props.children;
  const elements = [...walk(tree)];
  return {
    tree,
    banners: elements.filter((el) => el.type === ConnectionResultBanner),
    markup: () => renderToStaticMarkup(tree),
  };
}

function bannerText(result: ConnectionResult): string {
  return renderToStaticMarkup(createElement(ConnectionResultBanner, {
    workspaceId: "ws-1", result, sourceMixRevision: 10, editable: true, pastPostsAvailable: true,
  }))
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, " ")
    .trim();
}

function parsed(over: Record<string, unknown> = {}): ConnectionResult {
  const result = parseConnectionResult(applied(over));
  if (!result) throw new Error("fixture did not parse");
  return result;
}

const offMix = {
  protocol_version: 2, revision: 10, mode: "equal", supported_actions: ["set_enabled"],
  rows: [{ source_id: applied().source_id, provider: "instagram_past_posts", enabled: false, ratio: "0", target_share: "0" }],
};

beforeEach(() => {
  resultRead = ok(applied());
  mixRead = ok({ ...offMix, past_posts_available: true });
  viewer.role = "admin";
  viewer.hasMembership = true;
  viewer.several = true;
  viewer.workspaceId = "ws-1";
  missingStats = false;
  matchingAccount = true;
  credential = "active";
  driveRead = ok({ drive: { status: "active", connected_at: null } });
  sourcesRead = ok({ sources: [] });
  workspaceFetch.mockReset();
  workspaceFetch.mockImplementation(async (path: string) => answer(path));
});

describe("the final Settings result", () => {
  const params = { tab: "accounts", connection: RESULT_ID };

  it("only reads the exact id in the selected workspace, then renders the receipt with a matching live account", async () => {
    resultRead = ok(applied({ outcome: "reconnected_preserved", history_enabled: false }));
    const { banners, markup } = await page(params);
    expect(workspaceFetch.mock.calls[0]).toEqual([`connection-results/${RESULT_ID}`, "ws-1"]);
    expect(banners).toHaveLength(1);
    expect(banners[0].props).toMatchObject({ result: {
      accountId: "55555555-5555-4555-8555-555555555555",
      outcome: "reconnected_preserved",
      historyEnabled: false,
      mixRevision: 10,
      currentMixRevision: 10,
    }});
    expect(markup()).toContain('id="instagram-connection-result" tabindex="-1"');
  });

  it("keeps an Off receipt historical when the later mix read shows past posts enabled", async () => {
    viewer.role = "owner";
    resultRead = ok(applied({ outcome: "reconnected_preserved", history_enabled: false }));
    mixRead = ok({
      protocol_version: 2, revision: 11, mode: "equal",
      rows: [{ source_id: applied().source_id, provider: "instagram_past_posts", enabled: true, ratio: "1", target_share: "1" }],
    });
    const { banners } = await page(params);
    expect(workspaceFetch.mock.calls[0]).toEqual([`connection-results/${RESULT_ID}`, "ws-1"]);
    expect(workspaceFetch).toHaveBeenCalledWith("category-mix", "ws-1");
    const banner = renderToStaticMarkup(banners[0]);
    expect(banner).toContain("was kept: Off.");
    expect(banner).toContain(SUPERSEDED_COPY);
    expect(banner).not.toMatch(/Google Drive|turn past posts on|Check sources on Overview/i);
  });

  it.each([
    ["missing mix", 10, { ok: false, status: 503 }],
    ["unreadable mix", 10, ok({ protocol_version: 2, revision: 11, rows: [] })],
    ["older mix", 10, ok({ protocol_version: 2, revision: 9, mode: "equal", rows: [] })],
    ["missing receipt revision", null, ok({ protocol_version: 2, revision: 10, mode: "equal", rows: [] })],
    ["older receipt revision", 9, ok({ protocol_version: 2, revision: 10, mode: "equal", rows: [] })],
  ] as const)("does not infer current or superseded status from incomplete reads (%s)", async (_, revision, read) => {
    resultRead = ok(applied({ outcome: "connected_history_off", history_enabled: false, current_mix_revision: revision }));
    mixRead = read;
    const { banners } = await page(params);
    const banner = renderToStaticMarkup(banners[0]);
    expect(banner).toContain("Past posts were left Off.");
    expect(banner).not.toContain(SUPERSEDED_COPY);
    expect(banner).not.toMatch(/Google Drive|turn them on|Check sources on Overview/i);
  });

  it.each(["admin", "owner", "member"])("points the %s to Overview for sources and Queue for the next check", async (role) => {
    viewer.role = role;
    resultRead = ok(applied({ outcome: "reconnected_preserved", history_enabled: false }));
    const { banners } = await page(params);
    const banner = renderToStaticMarkup(banners[0]);
    expect(banner).toContain("Google Drive folder");
    if (role !== "member") expect(banner).toContain("You can turn past posts on later in Posting mix.");
    expect(banner).toContain("Check sources on Overview");
    expect(banner).toContain("An empty Queue shows the next scheduled check when available.");
    expect(banner).not.toMatch(/Overview[^.]*next scheduled check/);
  });

  it.each(["connected_history_off", "reconnected_preserved", "connected_history_off_mix_conflict"])(
    "keeps %s readable after demotion without offering a member the edit", async (outcome) => {
      viewer.role = "member";
      resultRead = ok(applied({ outcome, history_enabled: false }));
      const { banners } = await page(params);
      const banner = renderToStaticMarkup(banners[0]);
      expect(banner).toContain("Off");
      expect(banner).toContain("A workspace owner or admin can turn past posts on in Posting mix.");
      expect(banner).not.toContain("You can turn");
      expect(banner).toContain("Open Queue");
    },
  );

  it.each(["owner", "member"])("omits the enablement suggestion for %s without confirmed activation", async (role) => {
    viewer.role = role;
    resultRead = ok(applied({ outcome: "connected_history_off", history_enabled: false }));
    for (const mix of [{ ...offMix, past_posts_available: false }, offMix]) {
      mixRead = ok(mix);
      const { banners } = await page(params);
      const banner = renderToStaticMarkup(banners[0]);
      expect(banner).toContain("Past posts were left Off.");
      expect(banner).not.toMatch(/can turn|turn them on/i);
      expect(banner).toContain("Google Drive folder");
      expect(banner).toContain("Open Posting mix");
      expect(banner).toContain("Open Queue");
    }
  });

  it.each([404, 503])("keeps a neutral named view when the result read fails with %s", async (status) => {
    resultRead = { ok: false, status };
    missingStats = true;
    const { markup } = await page(params);
    expect(markup()).toContain("The earlier connection result is unavailable");
    expect(markup()).toContain("Retry status");
    expect(markup()).toContain("Continue to Settings");
    expect(markup()).not.toMatch(/Earlier result|Instagram connected|Connect Instagram|Example creator|role="tab"/);
    expect(workspaceFetch.mock.calls).toEqual([[`connection-results/${RESULT_ID}`, "ws-1"]]);
  });

  it("does not try another membership when the bookmark is opened in the wrong workspace", async () => {
    viewer.workspaceId = "ws-2";
    viewer.role = "member";
    resultRead = { ok: false, status: 404 };
    const { markup } = await page(params);
    expect(markup()).toContain("The earlier connection result is unavailable");
    expect(markup()).not.toContain("Example creator");
    expect(workspaceFetch.mock.calls).toEqual([[`connection-results/${RESULT_ID}`, "ws-2"]]);
  });

  it("keeps valid history visible with unknown live status during a Stats outage and restores the live account after a read", async () => {
    missingStats = true;
    resultRead = ok(applied({ outcome: "reconnected_preserved", history_enabled: false, current_mix_revision: 11 }));
    const historic = (await page(params)).markup();
    expect(historic).toContain("Instagram reconnected. Your past-posts setting was kept: Off.");
    expect(historic).toContain("Earlier result.");
    expect(historic).toContain("The posting mix has changed since this result.");
    expect(historic).toContain("Current Instagram status could not be confirmed.");
    expect(historic).not.toMatch(/Example creator|Check schedule|turn past posts on|Connect Instagram|role="tab"/i);

    missingStats = false;
    const current = (await page(params)).markup();
    expect(current).toContain("Example creator");
    expect(current).toContain("Check schedule");
  });

  it("does not attribute an unrelated saved account to the result", async () => {
    resultRead = ok(applied({ account_id: "80000000-0000-4000-8000-000000000003" }));
    const historical = (await page(params)).markup();
    expect(historical).toContain("Instagram connected. Past posts were turned on");
    expect(historical).toContain("Current Instagram status could not be confirmed.");
    expect(historical).not.toMatch(/Example creator|Connect Instagram/);
  });

  it("treats malformed result data as unavailable", async () => {
    resultRead = ok(applied({ outcome: "connected_everything" }));
    expect((await page(params)).markup()).toContain("The earlier connection result is unavailable");
  });
});

describe("passive Settings entry", () => {
  it.each(["mix", "invite", "personal-tokens", "service-tokens"])(
    "keeps the %s task independent of editor reads",
    async (task) => {
      const markup = (await page({ task })).markup();
      expect(markup).toContain("Read-only task view");
      expect(markup).toContain("Example Workspace");
      expect(markup).not.toMatch(/<form|<input|<button|<a |role="tab|\/auth\//);
      expect(workspaceFetch).not.toHaveBeenCalled();
    },
  );

  it.each([
    [{ connected: "instagram" }, "Instagram accounts", ["accounts"]],
    [{ connected: "gdrive" }, "Google Drive", ["drive", "sources"]],
    [{ connection: "../accounts" }, "Instagram accounts", ["accounts"]],
    [{ task: "drive", connection: RESULT_ID }, "Instagram accounts", ["accounts"]],
    [{ tab: "general", connection: RESULT_ID }, "Instagram accounts", ["accounts"]],
    [{ connected: ["gdrive", "gdrive"] }, "Google Drive", ["drive", "sources"]],
  ] satisfies Array<[SettingsSearch, string, string[]]>)("inspects saved provider status without claiming success from %j", async (input, label, paths) => {
    credential = "none";
    driveRead = ok({ drive: { status: "none", connected_at: null } });
    const markup = (await page(input)).markup();
    expect(markup).toContain(label);
    expect(markup).toContain("The earlier connection result is unavailable.");
    expect(markup).toContain("Retry status");
    expect(markup).not.toMatch(/access was granted|is connected|Instagram connected|Connect Instagram|Reconnect Google Drive|<form|\/auth\//);
    expect(workspaceFetch.mock.calls).toEqual(paths.map((path) => [path, "ws-1"]));
  });

  const folder = { id: "f1", provider: "gdrive", folder_name: "Trips", folder_ref: "r1", state: "active", last_sync_success_at: null, next_sync_at: null };
  /** What a page that confirms nothing says. */
  const UNCONFIRMED = /Read-only connection status|earlier connection result|Retry status/;

  it.each([
    ["admin", [], "Google Drive is connected to this workspace. Next, add the folder with your photos and videos.", "Add a Drive folder"],
    ["owner", [], "Google Drive is connected to this workspace. Next, add the folder with your photos and videos.", "Add a Drive folder"],
    ["member", [], "Google Drive is connected to this workspace. An owner or admin can add a folder.", "Open Connections"],
    // After a reconnect the folders are there already.
    ["admin", [folder], "Google Drive is connected to this workspace.", "Open Connections"],
    // A folder somebody removed is none.
    ["admin", [{ ...folder, removed: true }], "Google Drive is connected to this workspace. Next, add the folder with your photos and videos.", "Add a Drive folder"],
    ["admin", null, "Google Drive is connected to this workspace.", "Open Connections"],
  ] as const)("says that Drive is connected, and what is left, from the saved status (%s, %j)", async (role, rows, said, button) => {
    viewer.role = role;
    sourcesRead = rows ? ok({ sources: rows }) : { ok: false, status: 503 };
    const markup = (await page({ connected: "gdrive" })).markup();
    expect(markup).toContain(`>${said}</p>`);
    expect(markup).toContain(`>${button}</button>`);
    expect(markup).not.toMatch(UNCONFIRMED);
  });

  it.each(["expired", "revoked", "none"])("keeps the words for a return whose saved status is %s", async (status) => {
    driveRead = ok({ drive: { status, connected_at: null } });
    const markup = (await page({ connected: "gdrive" })).markup();
    expect(markup).not.toContain("is connected");
    expect(markup).toMatch(UNCONFIRMED);
  });

  it.each(["instagram", "gdrive"])("keeps the words for a return from %s whose status can't be read", async (connected) => {
    driveRead = { ok: false, status: 503 };
    matchingAccount = false;
    const markup = (await page({ connected })).markup();
    expect(markup).not.toContain("is connected");
    expect(markup).toContain("The earlier connection result is unavailable.");
  });

  it("says that Instagram is connected where the return brought no result, and names the account", async () => {
    const markup = (await page({ connected: "instagram" })).markup();
    expect(markup).toContain(">Instagram is connected to this workspace.</p>");
    expect(markup).toContain("Example creator · ");
    expect(markup).not.toMatch(UNCONFIRMED);
    credential = "expired";
    const broken = (await page({ connected: "instagram" })).markup();
    expect(broken).not.toContain("is connected to");
    expect(broken).toContain("Current access needs reconnecting");
  });

  // Every tab shows the workspace that was chosen last, in whichever tab.
  it.each([
    ["gdrive", true], ["instagram", true], ["gdrive", false], ["instagram", false],
  ])("says which workspace to choose after a return from %s that worked, to somebody with several (%s)", async (connected, several) => {
    viewer.several = several;
    const markup = (await page({ connected })).markup();
    expect(markup).toContain("is connected to this workspace.");
    expect(markup.includes("If you started in a different workspace, choose it")).toBe(several);
  });

  it.each([
    { connected: ["instagram", "gdrive"] },
    { connection: RESULT_ID, connected: "gdrive" },
  ])("offers both provider tasks for %j without fetching either", async (input) => {
    const markup = (await page(input)).markup();
    expect(markup).toContain("Connection status");
    expect(markup).toContain("Instagram accounts");
    expect(markup).toContain("Google Drive");
    expect(markup).not.toContain("Retry status");
    expect(workspaceFetch).not.toHaveBeenCalled();
  });

  it("offers a read-only check of saved Instagram status after an incomplete grant", async () => {
    const error = renderToStaticMarkup(await AuthErrorPage({
      searchParams: Promise.resolve({ flow: "instagram", reason: "permissions_unconfirmed" }),
    }));
    expect(error).toContain("Instagram may have granted access");
    expect(error).toContain('href="/dashboard/settings?task=instagram"');
    expect(error).not.toMatch(/\/callback|\/connect\b/);
    expect(workspaceFetch).not.toHaveBeenCalled();
  });

  it.each([
    ["drive", "Google Drive", "Google Drive is connected to this workspace.", ["drive", "sources"]],
    ["instagram", "Instagram", "Example creator · Saved connection is active", ["accounts"]],
  ] as const)("offers read-only access to an active %s grant after an unavailable return", async (flow, label, current, reads) => {
    const error = renderToStaticMarkup(await AuthErrorPage({
      searchParams: Promise.resolve({ flow, reason: "unavailable" }),
    }));
    expect(error).toContain(`We couldn’t confirm the ${label} connection result.`);
    expect(error).toContain(`href="/dashboard/settings?task=${flow}"`);
    expect(error).not.toMatch(/was not connected|access was granted|\/callback|\/connect\b/);
    expect(workspaceFetch).not.toHaveBeenCalled();

    const inspection = (await page({ task: flow })).markup();
    expect(inspection).toContain(current);
    expect(inspection).toContain("is connected to this workspace.");
    expect(inspection).not.toMatch(/Earlier result|access was granted|Reconnect Google Drive|Connect Instagram/);
    expect(workspaceFetch.mock.calls).toEqual(reads.map((read) => [read, "ws-1"]));
  });

  it("shows the service-token role restriction without reading tokens", async () => {
    viewer.role = "member";
    expect((await page({ task: "service-tokens" })).markup())
      .toContain("A workspace owner or admin manages this task.");
    expect(workspaceFetch).not.toHaveBeenCalled();
  });

  it("gives reopen guidance when the selected membership cannot be verified", async () => {
    viewer.hasMembership = false;
    const markup = (await page({ task: "invite" })).markup();
    expect(markup).toContain("Choose a workspace and reopen this link.");
    expect(markup).not.toMatch(/<form|<button|Example Workspace/);
    expect(workspaceFetch).not.toHaveBeenCalled();
  });
});

describe("the banner says the outcome", () => {
  it.each([
    [
      "connected_history_on",
      true,
      "Instagram connected. Past posts were turned on and indexing started.",
    ],
    [
      "connected_history_off",
      false,
      "Instagram connected. Past posts were left Off. You can turn them on in Posting mix.",
    ],
    [
      "connected_history_off_mix_conflict",
      false,
      "Instagram connected. Past posts were left Off because the posting mix changed while you were connecting.",
    ],
    ["reconnected_preserved", true, "Instagram reconnected. Your past-posts setting was kept: On."],
    ["reconnected_preserved", false, "Instagram reconnected. Your past-posts setting was kept: Off."],
  ])("%s (past posts %s)", (outcome, history, sentence) => {
    const text = bannerText(parsed({ outcome, history_enabled: history }));
    expect(text.startsWith(sentence)).toBe(true);
    expect(text).not.toContain(SUPERSEDED_COPY);
  });

  it("says where to turn past posts on when a reconnect keeps them Off, and only then", () => {
    const off = bannerText(parsed({ outcome: "reconnected_preserved", history_enabled: false }));
    expect(off).toContain(
      "Instagram reconnected. Your past-posts setting was kept: Off. You can turn past posts on later in Posting mix.",
    );
    const on = bannerText(parsed({ outcome: "reconnected_preserved", history_enabled: true }));
    expect(on).toContain("Your past-posts setting was kept: On.");
    expect(on).not.toMatch(/turn past posts on/i);
  });

  it("keeps the mix remedy and distinguishes current On and Off results", () => {
    const conflict = renderToStaticMarkup(
      createElement(ConnectionResultBanner, {
        workspaceId: "ws-1",
        sourceMixRevision: 10,
        result: parsed({ outcome: "connected_history_off_mix_conflict", history_enabled: false }),
      }),
    );
    expect(conflict).toContain(">Review posting mix</button>");
    expect(conflict).toContain("Check sources on Overview");
    expect(bannerText(parsed())).toContain("See current status");
    expect(bannerText(parsed())).toContain("Open Posting mix");
    expect(bannerText(parsed())).toContain("Check schedule");
    expect(bannerText(parsed({ outcome: "reconnected_preserved" }))).toContain("See current status");
    expect(bannerText(parsed({ outcome: "reconnected_preserved", history_enabled: false }))).toContain("Check sources on Overview");
    expect(bannerText(parsed({ current_mix_revision: 11 }))).not.toContain("See current status");
    expect(bannerText(parsed({ current_mix_revision: null }))).not.toContain("See current status");
  });

  it("says when the mix has moved on since the result, rather than presenting it as current", () => {
    const text = bannerText(parsed({ current_mix_revision: 11 }));
    expect(text).toContain(SUPERSEDED_COPY);
  });

  it("is a polite status", () => {
    const html = renderToStaticMarkup(createElement(ConnectionResultBanner, { workspaceId: "ws-1", result: parsed(), sourceMixRevision: 10 }));
    expect(html).toMatch(/^<div role="status"/);
  });
});

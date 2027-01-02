// @vitest-environment jsdom
// @vitest-environment-options {"url":"https://storydump.app/"}

import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { isOwnerRequest, synthetic } from "@/lib/owner-connections";
import { HostedOwnerConnections, OwnerStopScope } from "./owner-connections";
import { WorkspaceContextBoundary, WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { OwnerConnectionRestart } from "./owner-connections-restart";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

const context: WorkspaceContext = {
  role: "member", state: "active", name: "Studio", workspaceId: crypto.randomUUID(), userId: crypto.randomUUID(),
};
const issuer = "https://api.storydump.app";
const local = "http://127.0.0.1/callback";
const claude = "https://claude.ai/api/mcp/auth_callback";
const clients = [
  { label: "CLI", client_id: "storydump-workspace-cli", audience: "cli", redirect_uri: local },
  { label: "Claude", client_id: "storydump-claude", audience: "mcp", redirect_uri: claude },
  { label: "Codex", client_id: "storydump-codex", audience: "mcp", redirect_uri: local },
] as const;
const profile = { issuer, clients };
const planning = { issuer, clients: [clients[0], clients[2]], contract: "sd3" };
const readiness = { ...planning, contract: "sd4" };
const inspection = { ...planning, contract: "sd5", contracts: ["sd3", "sd4", "sd5"] };
const withoutReadiness = { ...inspection, contracts: ["sd3", "sd5"] };
const closed = { issuer, clients: [] };
const settings = "/dashboard/settings?tab=connections";
const list = "?workspace_id=" + context.workspaceId;
const setup = (client = clients[2] as (typeof clients)[number]) => ({
  client_id: client.client_id, resource: issuer + (client.audience === "cli" ? "/owner" : "/mcp"),
  redirect_uri: client.redirect_uri === local ? "http://127.0.0.1:51432/callback" : client.redirect_uri,
  scope: "workspace:status stories:planned", state: "fixture state", response_type: "code",
  code_challenge_method: "S256", code_challenge: "A".repeat(43),
});
const reviewFor = (request: ReturnType<typeof setup>) => ({
  connection_ref: crypto.randomUUID(), client_id: request.client_id, workspace_ref: "ws_" + "a".repeat(32),
  scopes: request.scope.split(" ").sort(), resource: request.resource, audience: request.resource.endsWith("/owner") ? "cli" : "mcp",
  redirect_uri: request.redirect_uri, pending_until: new Date(Date.now() + 300000).toISOString(),
});
const empty = { connections: [], next_cursor: null };
const api = "/api/me/owner-connections";
const fetcher = vi.fn<typeof fetch>();
const navigate = vi.fn();
const paths = () => fetcher.mock.calls.map(([path]) => String(path).slice(api.length));
const body = (index: number) => JSON.parse(String(fetcher.mock.calls[index][1]?.body));
let host: HTMLDivElement;
let root: Root;
const button = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label);
const click = (label: string) => act(async () => button(label)!.click());
const show = (role: WorkspaceContext["role"] = "member") => act(async () => root.render(<StrictMode>
  <HostedOwnerConnections context={{ ...context, role }} navigate={navigate} />
</StrictMode>));

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetcher.mockReset().mockImplementation(async () => Response.json(empty)));
  navigate.mockReset();
  history.replaceState(null, "", settings);
  document.cookie = "storydump_workspace=" + context.workspaceId + "; path=/";
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  sessionStorage.clear();
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

it("drops even a valid handoff before checking availability and hides an unconfigured release", async () => {
  history.replaceState(null, "", settings + "#" + new URLSearchParams(setup()));
  let hash;
  fetcher.mockImplementationOnce(async () => {
    hash = location.hash;
    return Response.json({}, { status: 404 });
  });
  await show();
  expect(hash).toBe("");
  expect(paths()).toEqual(["/profile"]);
  expect(host.textContent).toBe("");
  expect(synthetic(profile)).toBe(false);
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    headers: { "X-Owner-Actor": context.userId, "X-Owner-Workspace": context.workspaceId },
    redirect: "error", referrerPolicy: "no-referrer", cache: "no-store",
  });
});

it("explains separate setup only for the eligible clients", async () => {
  fetcher.mockResolvedValueOnce(Response.json({ issuer, clients: [clients[0], clients[2]] }));
  await show();
  const help = host.querySelector("details")!;
  expect(help.textContent).toContain("storydump owner connect --alias studio");
  expect(help.textContent).toContain("codex mcp login storydump");
  expect(help.textContent).toContain("storydump owner list --workspace studio");
  expect(help.textContent).toContain("Listing tools alone");
  expect(host.textContent).not.toMatch(/planning_calendar|planned_reviews/);
  expect(help.textContent).not.toContain("Claude");
  const config = help.querySelector("pre")!.textContent;
  expect(config).toContain('client_id = "storydump-codex"');
  expect(config).toContain('resource = "https://api.storydump.app/mcp"');
  expect(config).toContain('callback_url = "http://127.0.0.1/callback"');
  expect(config).toContain('enabled_tools = ["workspace_status", "planned_stories"]');
  expect(paths()).toEqual(["/profile", list]);
});

it("offers separate planning and readiness instructions without starting either client", async () => {
  fetcher.mockResolvedValueOnce(Response.json(readiness));
  await show("owner");
  expect(host.textContent).toContain("Existing connections keep their permissions");
  const [standard, expanded] = host.querySelectorAll("details details");
  expect(standard.textContent).toContain("storydump owner connect --alias studio");
  expect(standard.textContent).not.toMatch(/--access|readiness/);
  expect(standard.textContent).toContain("codex mcp login storydump");
  expect(standard.textContent).toContain('scopes = ["stories:planned", "workspace:status"]');
  expect(standard.textContent).toContain('enabled_tools = ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews"]');
  expect(expanded.textContent).toContain("storydump owner connect --alias studio-ready --access planning-and-readiness");
  expect(expanded.textContent).toContain("storydump owner list --workspace studio-ready");
  expect(expanded.textContent).toContain("codex mcp login storydump_ready");
  for (const line of [
    "[mcp_servers.storydump_ready]", 'url = "https://api.storydump.app/mcp"',
    'scopes = ["stories:planned", "workspace:readiness", "workspace:status"]',
    'enabled_tools = ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews", "account_summary", "source_summary", "workspace_readiness"]',
    "[mcp_servers.storydump_ready.oauth]", 'client_id = "storydump-codex"',
    'callback_url = "http://127.0.0.1/callback"', 'resource = "https://api.storydump.app/mcp"',
  ]) expect(expanded.querySelector("pre")?.textContent).toContain(line);
  expect(paths()).toEqual(["/profile", list]);
  expect(navigate).not.toHaveBeenCalled();
});

it.each([inspection, withoutReadiness])("offers matching CLI and Codex choices for each available task %#", async offer => {
  fetcher.mockResolvedValueOnce(Response.json(offer));
  await show("owner");
  const choices = [...host.querySelectorAll("details details")];
  const help = (title: string) => choices.find(choice => choice.querySelector("summary")?.textContent === title);
  expect(help("Planning only")?.textContent).toContain("storydump owner connect --alias studio");
  expect(!!help("Planning and readiness")).toBe(offer === inspection);
  expect(host.textContent).not.toMatch(/--allow media|stories:media|story_preview/);
  expect(host.querySelectorAll("input")).toHaveLength(4);
  for (const [title, alias, access, scopes, tools] of [
    ["Workspace settings only", "settings", "settings", ["workspace:settings"], ["workspace_settings"]],
    ["Story history only", "history", "history", ["stories:history"], ["story_history"]],
    ["Forecast, content supply and activity", "insights", "insights", ["workspace:insights"], ["forecast", "activity", "runway"]],
    ["Private Settings guidance", "controls", "controls", ["workspace:controls"], ["workspace_controls"]],
    ["All reads", "all", "all-reads",
      ["stories:history", "stories:planned", "workspace:controls", "workspace:insights", "workspace:readiness", "workspace:settings", "workspace:status"],
      ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews", "account_summary",
        "source_summary", "workspace_readiness", "workspace_settings", "forecast", "activity", "runway", "workspace_controls", "story_history"]],
  ] as const) {
    const choice = help(title)!;
    expect(choice.textContent).toContain(`storydump owner connect --alias studio-${alias} --access ${access}`);
    expect(choice.textContent).toContain(`storydump owner list --workspace studio-${alias}`);
    expect(choice.textContent).toContain(`codex mcp login storydump_${alias}`);
    const config = choice.querySelector("pre")!.textContent;
    expect(config).toContain(`[mcp_servers.storydump_${alias}.oauth]`);
    expect(config).toContain('client_id = "storydump-codex"');
    expect(config).toContain('callback_url = "http://127.0.0.1/callback"');
    expect(config).toContain('resource = "https://api.storydump.app/mcp"');
    expect(JSON.parse(config.match(/^scopes = (.*)$/m)![1])).toEqual(scopes);
    expect(JSON.parse(config.match(/^enabled_tools = (.*)$/m)![1]).sort()).toEqual([...tools].sort());
    const options = choice.querySelectorAll("input");
    if (access !== "history" && access !== "all-reads") {
      expect(options).toHaveLength(0);
      continue;
    }
    expect(choice.textContent).toContain("signed-in browser link by default");
    expect(options).toHaveLength(2);
    const [cli, codex] = options;
    expect(cli.checked || codex.checked).toBe(false);
    await act(async () => cli.click());
    expect(choice.textContent).toContain(`--access ${access} --allow media`);
    expect(choice.querySelector("pre")!.textContent).toBe(config);
    await act(async () => codex.click());
    await act(async () => cli.click());
    expect(choice.textContent).not.toContain("--allow media");
    const optedIn = choice.querySelector("pre")!.textContent;
    expect(JSON.parse(optedIn.match(/^scopes = (.*)$/m)![1])).toEqual([...scopes, "stories:media"].sort());
    expect(JSON.parse(optedIn.match(/^enabled_tools = (.*)$/m)![1])).toEqual([...tools, "story_preview"]);
    await act(async () => codex.click());
    expect(choice.querySelector("pre")!.textContent).toBe(config);
  }
  expect(host.textContent).not.toMatch(/sd[345]/);
  expect(paths()).toEqual(["/profile", list]);
  expect(navigate).not.toHaveBeenCalled();
});

it("offers four planning tools but shows each active grant’s own reads", async () => {
  const stamp = "2026-01-05T09:45:00Z";
  const existing = {
    client_id: clients[2].client_id, workspace_ref: "ws_" + "a".repeat(32),
    scopes: ["stories:planned"], resource: issuer + "/mcp", audience: "mcp",
    state: "verified", first_read_at: stamp, last_read_at: stamp, expires_at: stamp, access_until: stamp,
  };
  const connections = [
    { ...existing, contract: "sd3" }, { ...existing, contract: "sd3", scopes: ["workspace:status"] },
    { ...existing, contract: "sd3", state: "blocked" }, existing,
  ].map(row => ({ ...row, connection_ref: crypto.randomUUID() }));
  fetcher.mockResolvedValueOnce(Response.json(planning))
    .mockResolvedValueOnce(Response.json({ connections, next_cursor: null }));
  await show();
  expect(host.querySelector("pre")?.textContent).toContain(
    'enabled_tools = ["workspace_status", "planned_stories", "planning_calendar", "planned_reviews"]',
  );
  const reads = host.querySelectorAll('[aria-label="Your connections"] details');
  expect(reads).toHaveLength(3);
  expect(reads[0].textContent).toMatch(/planned_stories.*planning_calendar.*planned_reviews/);
  expect(reads[0].textContent).not.toContain("workspace_status");
  expect(reads[1].textContent).toContain("workspace_status");
  expect(reads[1].textContent).not.toMatch(/planned|calendar/);
  expect(reads[2].textContent).toContain("planned_stories");
  expect(reads[2].textContent).not.toMatch(/planning_calendar|planned_reviews/);
  expect([...host.querySelectorAll("button")].filter(b => b.textContent === "Revoke")).toHaveLength(4);
  expect(paths()).toEqual(["/profile", list]);
});

it.each([inspection, readiness, closed])("preserves mixed history, narrowed scopes and individual withdrawal %#", async offer => {
  const stamp = "2026-01-05T09:45:00Z";
  const connections = [
    { scopes: ["stories:planned"] },
    { contract: "sd3", scopes: ["stories:planned"] },
    { contract: "sd4", scopes: ["workspace:status"] },
    { contract: "sd4", scopes: ["workspace:readiness"] },
    { contract: "sd4", state: "blocked", scopes: ["workspace:readiness"] },
    { contract: "sd3", state: "revoked", scopes: ["stories:planned"] },
    { contract: "sd5", scopes: ["stories:history"] },
    { contract: "sd5", scopes: ["workspace:settings"] },
    { contract: "sd5", scopes: ["workspace:readiness"] },
    { contract: "sd5", scopes: ["workspace:status"] },
    { contract: "sd5", state: "blocked", scopes: ["stories:history", "workspace:settings"] },
    { contract: "sd5", scopes: ["stories:history", "stories:media"] },
    { contract: "sd5", scopes: ["stories:media"] },
    { contract: "sd6", scopes: ["stories:media", "stories:planned"] },
    { contract: "sd6", scopes: ["stories:history", "stories:media"] },
  ].map(row => ({
    connection_ref: crypto.randomUUID(), client_id: clients[2].client_id, workspace_ref: "ws_" + "a".repeat(32),
    resource: issuer + "/mcp", audience: "mcp", first_read_at: stamp, last_read_at: stamp,
    expires_at: stamp, access_until: stamp, state: "verified", ...row,
  }));
  fetcher.mockResolvedValueOnce(Response.json(offer))
    .mockResolvedValueOnce(Response.json({ connections, next_cursor: null }));
  await show("owner");
  const rows = host.querySelectorAll('[aria-label="Your connections"] > ul > li');
  const tools = (index: number) => [...rows[index].querySelectorAll("details li code")].map(tag => tag.textContent);
  expect(tools(0)).toEqual(["planned_stories"]);
  expect(tools(1)).toEqual(["planned_stories", "planning_calendar", "planned_reviews"]);
  expect(tools(2)).toEqual(["workspace_status"]);
  expect(tools(3)).toEqual(["account_summary", "source_summary", "workspace_readiness"]);
  expect(rows[4].textContent).toMatch(/Blocked.*workspace_readiness.*Access unavailable/);
  expect(rows[5].textContent).toMatch(/Revoked.*planned_reviews/);
  expect(rows[5].querySelector("button")).toBeNull();
  expect(tools(6)).toEqual(["story_history"]);
  expect(rows[6].textContent).toMatch(/next_offset.*truncated/);
  expect(tools(7)).toEqual(["workspace_settings"]);
  expect(rows[7].textContent).not.toContain("next_offset");
  expect(tools(8)).toEqual(["account_summary", "source_summary", "workspace_readiness"]);
  expect(tools(9)).toEqual(["workspace_status"]);
  expect(rows[10].textContent).toMatch(/Blocked.*Access unavailable/);
  expect(rows[10].textContent).toContain("story_history");
  expect(rows[10].textContent).toContain("workspace_settings");
  expect(tools(11)).toEqual(["story_history", "story_preview"]);
  expect(rows[11].textContent).toContain("Posted Story previews in chat");
  expect(rows[11].textContent).toContain("may keep it after you revoke access");
  expect(tools(12)).toEqual([]);
  expect(rows[12].textContent).toContain("can’t request previews");
  expect(rows[12].querySelector("button")?.textContent).toBe("Revoke");
  expect(tools(13)).toEqual(["planned_stories", "planning_calendar", "planned_reviews"]);
  expect(tools(14)).toEqual(["story_history", "story_preview"]);
  expect(rows[14].textContent).toContain("Change permissions are incomplete");
  expect(host.querySelector("img, video, iframe")).toBeNull();
  const target = offer === readiness ? 4 : 10;
  expect(paths()).toEqual(["/profile", list]);
  await act(async () => rows[target].querySelector("button")!.click());
  expect(paths()).not.toContain("/revoke");
  fetcher.mockResolvedValueOnce(Response.json({ revoked: true }));
  await click("Confirm revoke");
  expect(paths()).toEqual(["/profile", list, "/revoke", list]);
  expect(body(2)).toEqual({ workspace_id: context.workspaceId, connection_ref: connections[target].connection_ref });
});

it.each([
  { selected: planning, marker: {} },
  { selected: profile, marker: { contract: "sd3" } },
  { selected: planning, marker: { contract: "sd4" } },
  { selected: readiness, marker: {} },
  { selected: readiness, marker: { contract: "sd4" } },
  { selected: inspection, marker: {} },
  { selected: inspection, marker: { contract: "sd5" } },
])("refuses a changed review contract before showing the decision controls %#", async ({ selected, marker }) => {
  const request = setup();
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(selected));
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), ...marker }));
  await click("Use this workspace");
  expect(button("Allow read access")).toBeUndefined();
  expect(host.textContent).toContain("Couldn’t verify this request");
  expect(paths()).not.toContain("/decision");
});

it.each([profile, planning, closed, readiness])("does not start readiness review without owner eligibility %#", async offer => {
  const request = { ...setup(), scope: "workspace:readiness" };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(offer));
  await show(offer === readiness ? "admin" : "owner");
  expect(button("Use this workspace")).toBeUndefined();
  expect(paths()).toEqual(["/profile", list]);
});

it.each([
  { offer: inspection, role: "admin", scope: "workspace:settings" },
  { offer: inspection, role: "member", scope: "stories:history" },
  { offer: inspection, role: "member", scope: "stories:history stories:media" },
  { offer: readiness, role: "owner", scope: "stories:history stories:media" },
  { offer: readiness, role: "owner", scope: "stories:history workspace:readiness" },
  { offer: planning, role: "owner", scope: "workspace:settings" },
  { offer: withoutReadiness, role: "owner", scope: "workspace:readiness stories:planned" },
] as const)("requires owner eligibility and the exact registration for $scope", async ({ offer, role, scope }) => {
  history.replaceState(null, "", settings + "#" + new URLSearchParams({ ...setup(), scope }));
  fetcher.mockResolvedValueOnce(Response.json(offer));
  await show(role);
  expect(button("Use this workspace")).toBeUndefined();
  expect(host.textContent).toContain("Start again");
  expect(paths()).toEqual(["/profile", list]);
});

it("shows only planning setup to a non-owner even if the profile includes owner choices", async () => {
  fetcher.mockResolvedValueOnce(Response.json(inspection));
  await show("admin");
  expect(host.textContent).toContain("planning_calendar");
  expect(host.textContent).not.toMatch(/--access|workspace_settings|story_history|workspace_readiness/);
});

it.each([
  { offer: readiness, scope: "stories:planned", contract: "sd3" },
  { offer: readiness, scope: "workspace:readiness", contract: "sd4" },
  { offer: inspection, scope: "workspace:readiness", contract: "sd4" },
  { offer: withoutReadiness, scope: "stories:planned", contract: "sd3" },
  { offer: inspection, scope: "stories:history", contract: "sd5" },
  { offer: inspection, scope: "workspace:settings", contract: "sd5" },
  { offer: withoutReadiness, scope: "stories:history workspace:readiness", contract: "sd5" },
])("offers exactly the requested reads for $scope under $offer.contract", async ({ offer, scope, contract }) => {
  const request = { ...setup(), scope };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(offer));
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), contract }));
  await click("Use this workspace");
  expect(button("Allow read access")).toBeDefined();
  expect(host.textContent).not.toMatch(/workspace_status|Pause and dry-run/);
  expect(host.textContent?.includes("planned_reviews")).toBe(contract === "sd3");
  expect(host.textContent?.includes("workspace_readiness")).toBe(scope.includes("workspace:readiness"));
  expect(host.textContent?.includes("workspace_settings")).toBe(scope.includes("workspace:settings"));
  expect(host.textContent?.includes("story_history")).toBe(scope.includes("stories:history"));
  expect(host.textContent).not.toMatch(/stories:media|story_preview/);
  expect(paths()).toEqual(["/profile", list, "/review"]);
  expect(navigate).not.toHaveBeenCalled();
});

it("keeps the planning tools out of a status-only approval", async () => {
  const request = { ...setup(), scope: "workspace:status" };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(planning));
  await show();
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), contract: "sd3" }));
  await click("Use this workspace");
  expect(button("Allow read access")).toBeDefined();
  expect(host.textContent).toContain("workspace_status");
  expect(host.textContent).not.toMatch(/planned_stories|planning_calendar|planned_reviews|daily counts/);
});

it.each([
  ...clients.map(client => ({ client, marker: {} })),
  ...planning.clients.map(client => ({ client, marker: { contract: "sd3" } })),
  ...readiness.clients.map(client => ({ client, marker: { contract: "sd4" } })),
  ...inspection.clients.map(client => ({ client, marker: { contract: "sd5" } })),
])("requires explicit consent with a client-specific callback and resource %#", async ({ client, marker }) => {
  const request = setup(client);
  const inspect = "contract" in marker && marker.contract === "sd5";
  const ready = inspect || ("contract" in marker && marker.contract === "sd4");
  if (ready) request.scope += " workspace:readiness";
  if (inspect) request.scope += " workspace:settings stories:history";
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json({ issuer, clients: [client], ...marker, ...(inspect && { contracts: inspection.contracts }) }));
  await show(ready ? "owner" : "member");
  expect(location.hash).toBe("");
  expect(paths()).toEqual(["/profile", list]);
  expect(host.textContent).not.toContain(request.state);
  expect(host.textContent).toContain("Choose your workspace");
  const review = { ...reviewFor(request), ...marker };
  fetcher.mockResolvedValueOnce(Response.json(review));
  await click("Use this workspace");
  expect(body(2)).toEqual({ workspace_id: context.workspaceId, request });
  for (const text of [client.client_id, request.resource, request.redirect_uri, "Studio only", "current Storydump session"]) {
    expect(host.textContent).toContain(text);
  }
  expect(host.textContent).toContain("planned_stories");
  if ("contract" in marker) {
    expect(host.textContent).toContain("daily counts in UTC");
    expect(host.textContent).toContain("planning_calendar");
    expect(host.textContent).toContain("planned_reviews");
    expect(host.textContent).toContain("Approve each client separately");
  } else {
    expect(host.textContent).not.toMatch(/planning_calendar|planned_reviews/);
  }
  if (ready) {
    expect(host.textContent).toContain("workspace:readiness");
    expect(host.textContent).toContain("aggregate counts and suggested next steps");
    expect(host.textContent).toContain("workspace settings stay outside this permission");
    expect(host.textContent).toContain("account_summary, source_summary, workspace_readiness");
    expect(host.textContent).toContain("Existing connections keep their permissions");
    expect(host.textContent).toContain("cannot change settings or publish Stories");
  } else {
    expect(host.textContent).not.toMatch(/account_summary|source_summary|readiness/);
  }
  if (inspect) {
    expect(host.textContent).toContain("Individual accounts can override workspace defaults");
    expect(host.textContent).toContain("A dry run or manual report doesn’t confirm publication");
    expect(host.textContent).toContain("workspace_settings");
    expect(host.textContent).toContain("story_history");
  } else expect(host.textContent).not.toMatch(/workspace_settings|story_history/);
  expect(host.textContent?.includes("on this device")).toBe(client.redirect_uri === local);
  expect(paths()).toEqual(["/profile", list, "/review"]);
  const redirect_uri = request.redirect_uri + "?" + new URLSearchParams({
    iss: issuer, state: request.state, code: "a".repeat(43),
  });
  fetcher.mockResolvedValueOnce(Response.json({ redirect_uri }));
  await click("Allow read access");
  expect(navigate).toHaveBeenCalledExactlyOnceWith(redirect_uri);
  expect(paths()).toEqual(["/profile", list, "/review", "/decision"]);
});

const sameUser = {
  userId: context.userId, activeWorkspaceId: context.workspaceId,
  workspaces: [{ id: context.workspaceId, name: context.name, role: context.role, state: context.state }],
};

async function showInWorkspace() {
  fetcher.mockImplementation(async path => Response.json(String(path) === api + "/profile" ? profile : empty));
  await act(async () => root.render(
    <WorkspaceContextBoundary scope={context}>
      <WorkspacePageScope scope={context}>
        <HostedOwnerConnections context={context} navigate={navigate} />
      </WorkspacePageScope>
    </WorkspaceContextBoundary>,
  ));
}

async function startCodexReview() {
  history.replaceState(null, "", settings + "#" + new URLSearchParams(setup()));
  await showInWorkspace();
  expect(button("Use this workspace")).toBeDefined();
  expect(location.hash).toBe("");
}

async function regainFocus() {
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  expect(fetcher.mock.calls.at(-1)?.[0]).toBe("/api/auth/session");
  return (user: unknown) => act(async () => { finish(Response.json({ user })); });
}

async function chooseForCodex() {
  const request = setup();
  fetcher.mockResolvedValueOnce(Response.json(reviewFor(request)));
  await click("Use this workspace");
  return request.redirect_uri + "?" + new URLSearchParams({ iss: issuer, state: request.state, code: "a".repeat(43) });
}

function connectionRow(stamp: string, state = "verified") {
  return {
    connection_ref: crypto.randomUUID(), client_id: clients[2].client_id, workspace_ref: "ws_" + "a".repeat(32),
    scopes: ["workspace:status"], resource: issuer + "/mcp", audience: "mcp",
    state, first_read_at: stamp, last_read_at: stamp, expires_at: stamp, access_until: stamp,
  };
}

function mockBlockedConnection(stamp: string) {
  fetcher.mockResolvedValueOnce(Response.json(closed))
    .mockResolvedValueOnce(Response.json({ connections: [connectionRow(stamp, "blocked")], next_cursor: null }));
}

async function showMeasuredPanel() {
  await showInWorkspace();
  const slot = button("Refresh")!.closest('[data-slot="card"]')!.parentElement!;
  Object.defineProperty(slot, "offsetHeight", { value: 561 });
  return slot;
}

it("keeps open instructions and permissions visible but inert through session, profile and list checks", async () => {
  const row = connectionRow("2026-01-05T09:45:00Z");
  fetcher.mockResolvedValueOnce(Response.json(planning))
    .mockResolvedValueOnce(Response.json({ connections: [row], next_cursor: null }));
  await showInWorkspace();
  const details = [...host.querySelectorAll("details")];
  expect(details).toHaveLength(2);
  details.forEach(item => { item.open = true; });
  function expectList(held: boolean) {
    for (const item of details) {
      expect(item.isConnected && item.open).toBe(true);
      expect(Boolean(item.closest("[inert]"))).toBe(held);
    }
    expect(host.textContent).not.toContain("Checking connections");
  }
  const checked = await regainFocus();
  expectList(true);
  let profileDone!: (response: Response) => void;
  let listDone!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { profileDone = resolve; }))
    .mockImplementationOnce(() => new Promise<Response>(resolve => { listDone = resolve; }));
  await checked(sameUser);
  expectList(true);
  await act(async () => { profileDone(Response.json(planning)); });
  expectList(true);
  expect(paths().slice(-2)).toEqual(["/profile", list]);
  const newer = { ...row, last_read_at: "2026-01-05T09:47:00Z" };
  await act(async () => { listDone(Response.json({ connections: [newer], next_cursor: null })); });
  expectList(false);
  expect(host.textContent).toContain("09:47:00");
  expect(paths().filter(p => p === list)).toHaveLength(2);
  const again = await regainFocus();
  expectList(true);
  fetcher.mockResolvedValueOnce(Response.json(planning)).mockResolvedValueOnce(Response.json(empty));
  await again(sameUser);
  expect(host.textContent).toContain("No connections in this workspace.");
  expect(details[1].isConnected).toBe(false);
  expect(button("Refresh")!.closest("[inert]")).toBeNull();
});

it("keeps an older page selected and ignores its late reply after a second focus check", async () => {
  const stamp = "2026-01-05T09:45:00Z";
  const connections = Array.from({ length: 20 }, () => connectionRow(stamp));
  const cursor = connections[19].connection_ref;
  fetcher.mockResolvedValueOnce(Response.json(planning))
    .mockResolvedValueOnce(Response.json({ connections, next_cursor: cursor }));
  await showInWorkspace();
  fetcher.mockResolvedValueOnce(Response.json({ connections: [connectionRow(stamp, "blocked")], next_cursor: null }));
  await click("Older connections");
  const checked = await regainFocus();
  let finish!: (response: Response) => void;
  fetcher.mockResolvedValueOnce(Response.json(planning))
    .mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await checked(sameUser);
  expect(paths().at(-1)).toBe(list + "&cursor=" + cursor);
  const again = await regainFocus();
  await act(async () => { finish(Response.json(empty)); });
  expect(host.textContent).toContain("Blocked");
  expect(button("Refresh")!.closest("[inert]")).not.toBeNull();
  fetcher.mockResolvedValueOnce(Response.json({}, { status: 404 }));
  await again(sameUser);
  expect(button("Refresh")).toBeUndefined();
  expect(host.textContent).not.toContain("Blocked");
  expect(paths().at(-1)).toBe("/profile");
});

it("drops the retained list on a workspace change before another profile or list can load", async () => {
  mockBlockedConnection("2026-01-05T09:45:00Z");
  await showInWorkspace();
  const held = button("Revoke")!;
  const checked = await regainFocus();
  expect(held.closest("[inert]")).not.toBeNull();
  await checked({ ...sameUser, activeWorkspaceId: null, workspaces: [] });
  expect(held.isConnected).toBe(false);
  expect(paths().filter(path => path === "/profile" || path === list)).toEqual(["/profile", list]);
  expect(paths()).not.toContain("/revoke");
});

it("focuses a new handoff only when the returning list is interactive", async () => {
  await showInWorkspace();
  history.replaceState(null, "", settings + "#" + new URLSearchParams(setup()));
  const checked = await regainFocus();
  let finish!: (response: Response) => void;
  fetcher.mockResolvedValueOnce(Response.json(profile))
    .mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await checked(sameUser);
  expect(location.hash).toBe("");
  expect(button("Refresh")!.closest("[inert]")).not.toBeNull();
  expect(document.activeElement?.textContent).not.toBe("Choose your workspace");
  await act(async () => { finish(Response.json(empty)); });
  expect(button("Use this workspace")).toBeDefined();
  expect(document.activeElement?.textContent).toBe("Choose your workspace");
  expect(document.activeElement?.closest("[inert]")).toBeNull();
  expect(paths()).not.toContain("/review");
  expect(paths()).not.toContain("/decision");
});

it("reserves the list height, but discards stale controls, until fresh connections arrive", async () => {
  mockBlockedConnection("2026-01-05T09:45:00Z");
  const slot = await showMeasuredPanel();
  await click("Revoke");
  expect(button("Confirm revoke")).toBeDefined();
  const checked = await regainFocus();
  expect(button("Refresh")).toBeUndefined();
  expect(button("Confirm revoke")).toBeUndefined();
  expect(slot.isConnected).toBe(true);
  expect(slot.style.minHeight).toBe("561px");

  let finish!: (response: Response) => void;
  fetcher.mockResolvedValueOnce(Response.json(planning))
    .mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await checked(sameUser);
  expect(paths().slice(-2)).toEqual(["/profile", list]);
  expect(slot.style.minHeight).toBe("561px");
  await act(async () => { finish(Response.json(empty)); });
  expect(slot.style.minHeight).toBe("");
  expect(button("Refresh")).toBeDefined();
  expect(button("Confirm revoke")).toBeUndefined();
  expect(paths()).not.toContain("/revoke");
  expect(navigate).not.toHaveBeenCalled();
});

it("releases the reserved height when the selection changes during the profile read", async () => {
  const slot = await showMeasuredPanel();
  const checked = await regainFocus();
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await checked(sameUser);
  expect(slot.style.minHeight).toBe("561px");
  document.cookie = "storydump_workspace=" + crypto.randomUUID() + "; path=/";
  await act(async () => { finish(Response.json(planning)); });
  expect(slot.style.minHeight).toBe("");
  expect(button("Refresh")).toBeUndefined();
  expect(paths().at(-1)).toBe("/profile");
});

it("releases the reserved height when the refreshed profile is unavailable", async () => {
  const slot = await showMeasuredPanel();
  const checked = await regainFocus();
  fetcher.mockResolvedValueOnce(Response.json({}, { status: 503 }));
  await checked(sameUser);
  expect(host.textContent).toContain("Agent connections unavailable");
  expect(slot.style.minHeight).toBe("");
  expect(button("Refresh")).toBeUndefined();
});

it("keeps the same inline consent step across focus checks without replaying it", async () => {
  await startCodexReview();
  const choose = button("Use this workspace")!;
  const checked = await regainFocus();
  expect(choose.closest("[inert]")).not.toBeNull();
  await click("Use this workspace");
  expect(paths()).not.toContain("/review");
  await checked(sameUser);
  expect(button("Use this workspace")).toBe(choose);
  const redirect_uri = await chooseForCodex();
  const allow = button("Allow read access")!;
  const again = await regainFocus();
  expect(allow.closest("[inert]")).not.toBeNull();
  await click("Allow read access");
  await again(sameUser);
  expect(button("Allow read access")).toBe(allow);
  expect(paths().filter(p => p === "/review")).toHaveLength(1);
  expect(paths()).not.toContain("/decision");
  expect(navigate).not.toHaveBeenCalled();
  expect(location.hash).toBe("");
  expect(sessionStorage.length).toBe(0);
  fetcher.mockResolvedValueOnce(Response.json({ redirect_uri }));
  await click("Allow read access");
  expect(navigate).toHaveBeenCalledExactlyOnceWith(redirect_uri);
});

it.each([
  null,
  { ...sameUser, userId: crypto.randomUUID() },
  { ...sameUser, activeWorkspaceId: null, workspaces: [] },
])("discards consent if the returning tab loses its member or workspace %#", async user => {
  await startCodexReview();
  const checked = await regainFocus();
  await checked(user);
  expect(button("Use this workspace")).toBeUndefined();
  expect(paths()).not.toContain("/review");
  expect(navigate).not.toHaveBeenCalled();
});

it("never follows a late decision callback across a focus check", async () => {
  await startCodexReview();
  const redirect_uri = await chooseForCodex();
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await click("Allow read access");
  const checked = await regainFocus();
  await checked(sameUser);
  await act(async () => { finish(Response.json({ redirect_uri })); });
  expect(navigate).not.toHaveBeenCalled();
  expect(paths().filter(p => p === "/decision")).toHaveLength(1);
  expect(button("Allow read access")).toBeUndefined();
});

it("checks the registered client, issuer and resource independently of a callback's transport", () => {
  for (const client of [clients[0], clients[2]]) {
    for (const port of [1023, 1024, 65535, 65536]) {
      const redirect_uri = "http://127.0.0.1:" + port + "/callback";
      expect(isOwnerRequest({ ...setup(client), redirect_uri })).toBe(port >= 1024 && port <= 65535);
    }
    for (const redirect_uri of [local, claude, "http://localhost:5555/callback", "http://127.0.0.1:5555/callback/",
      "http://127.0.0.1:5555/callback?x=1", "http://127.0.0.1:5555/other", "https://client.invalid/callback"]) {
      expect(isOwnerRequest({ ...setup(client), redirect_uri })).toBe(false);
    }
  }
  for (const change of [{ client_id: "other" }, { client_id: "storydump-workspace-cli" }, { client_id: "storydump-claude" },
    { resource: issuer + "/owner" }, { resource: "https://other.invalid/mcp" }, { scope: "stories:write" }]) {
    expect(isOwnerRequest({ ...setup(), ...change })).toBe(false);
  }
  expect(isOwnerRequest({ ...setup(clients[1]), redirect_uri: claude + "/" })).toBe(false);
  expect(isOwnerRequest({ ...setup(clients[1]), scope: "workspace:readiness" })).toBe(false);
  expect(isOwnerRequest({ ...setup(clients[1]), scope: "stories:history" })).toBe(false);
  expect(isOwnerRequest({ ...setup(clients[0]), resource: "https://issuer.invalid/owner", scope: "workspace:settings" })).toBe(false);
  expect(isOwnerRequest({ ...setup(), scope: "workspace:readiness workspace:readiness" })).toBe(false);
  expect(isOwnerRequest({ ...setup(clients[0]), resource: "https://issuer.invalid/owner", scope: "workspace:readiness" })).toBe(false);
  expect(synthetic({ issuer: "https://issuer.invalid", clients: [clients[0]], contract: "sd4" })).toBe(false);
});

it("rejects a valid registration outside the member's projection without starting review", async () => {
  history.replaceState(null, "", settings + "#" + new URLSearchParams(setup()));
  fetcher.mockResolvedValueOnce(Response.json({ issuer, clients: [clients[0]] }));
  await show();
  expect(host.textContent).toContain("Start again");
  expect(button("Use this workspace")).toBeUndefined();
  expect(paths()).toEqual(["/profile", list]);
});

it("with enrollment stopped, recovers a lost reply after losing the last workspace through the same operation ID", async () => {
  const stamp = "2026-01-05T09:45:00Z";
  mockBlockedConnection(stamp);
  await show();
  expect(host.textContent).toContain("Last verified read");
  expect(host.textContent).toContain("Blocked");
  expect(host.textContent).not.toContain("Expires");
  expect(host.textContent).not.toContain("How to connect");
  expect(button("Revoke")).toBeDefined();
  await click("Stop all my connections");
  fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({}, { status: 503 }));
  await click("Confirm stop");
  const { operation_id } = body(2);
  expect(host.textContent).toContain("Stop unconfirmed");
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  history.replaceState(null, "", "/workspaces?context=connections");
  fetcher.mockResolvedValueOnce(Response.json(closed))
    .mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: stamp }));
  await act(async () => root.render(<HostedOwnerConnections userId={context.userId} />));
  expect(paths()).toEqual(["/profile", list, "/stop", "/stop-status", list, "/profile", "/stop-status"]);
  expect(fetcher.mock.calls[5][1]?.headers).toEqual({ "X-Owner-Actor": context.userId });
  expect(body(6)).toEqual({ operation_id });
  expect(host.textContent).toContain("Connections stopped at");
  expect(button("Revoke")).toBeUndefined();
  expect(sessionStorage.length).toBe(0);
  await click("Stop all my connections");
  fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({}, { status: 404 }));
  await click("Confirm stop");
  expect(paths().slice(7)).toEqual(["/stop", "/stop-status"]);
  expect(body(8)).toEqual(body(7));
  expect(body(8)).not.toEqual({ operation_id });
  expect(host.textContent).toContain("Stop unconfirmed");
  expect(button("Check stop status")).toBeDefined();
});

it.each(["/login", "/welcome", "/workspaces?context=lost"])("discards inherited fragments at %s with a restart path", async path => {
  history.replaceState(null, "", path + "#" + new URLSearchParams(setup()));
  await act(async () => root.render(<OwnerConnectionRestart />));
  expect(location.hash).toBe("");
  expect(host.textContent).toContain("start again from your client");
  expect(host.textContent).not.toContain(setup().state);
  expect(fetcher).not.toHaveBeenCalled();
  expect(sessionStorage.length).toBe(0);
});

it("checks the pending stop in place from the account control when storage is blocked", async () => {
  const blocked = vi.spyOn(Object.getPrototypeOf(sessionStorage), "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  try {
    fetcher.mockResolvedValueOnce(Response.json(closed));
    await show();
    await click("Stop all my connections");
    fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({}, { status: 404 }));
    await click("Confirm stop");
    const { operation_id } = body(2);
    expect(host.textContent).toContain("Stop unconfirmed");
    fetcher.mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: new Date().toISOString() }));
    expect(host.querySelector('a[href="/workspaces?context=connections"]')).toBeNull();
    await click("manage access for your account");
    expect(paths()).toEqual(["/profile", list, "/stop", "/stop-status", list, "/stop-status"]);
    expect(body(5)).toEqual({ operation_id });
    expect(host.textContent).toContain("without selecting one");
    expect(host.textContent).toContain("Connections stopped at");
  } finally {
    blocked.mockRestore();
  }
});

it("recovers the same receipt after the keyed layout is replaced without storage", async () => {
  const blocked = vi.spyOn(Object.getPrototypeOf(sessionStorage), "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  let lose!: (error: Error) => void;
  try {
    fetcher.mockResolvedValueOnce(Response.json(closed));
    await act(async () => root.render(
      <WorkspaceContextBoundary key={context.workspaceId} scope={context}>
        <OwnerStopScope userId={context.userId}>
          <WorkspacePageScope scope={context}><HostedOwnerConnections context={context} /></WorkspacePageScope>
        </OwnerStopScope>
      </WorkspaceContextBoundary>,
    ));
    await click("Stop all my connections");
    fetcher.mockImplementationOnce(() => new Promise<Response>((_, reject) => { lose = reject; }));
    await click("Confirm stop");
    const { operation_id } = body(2);
    document.cookie = "storydump_workspace=; Max-Age=0; path=/";
    history.replaceState(null, "", "/welcome");
    fetcher.mockResolvedValueOnce(Response.json(closed));
    await act(async () => root.render(<HostedOwnerConnections userId={crypto.randomUUID()} />));
    expect(paths().slice(3)).toEqual(["/profile"]);
    await act(async () => { lose(new Error("response lost")); });
    fetcher.mockResolvedValueOnce(Response.json(closed))
      .mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: new Date().toISOString() }));
    await act(async () => root.render(<HostedOwnerConnections userId={context.userId} />));
    expect(paths().slice(4)).toEqual(["/profile", "/stop-status"]);
    expect(body(5)).toEqual({ operation_id });
    expect(host.textContent).toContain("Connections stopped at");
    expect(paths().filter(path => path === "/stop")).toHaveLength(1);
  } finally {
    blocked.mockRestore();
  }
});

it("recovers a lost account receipt through a real workspace recheck without storage", async () => {
  const blocked = vi.spyOn(Object.getPrototypeOf(sessionStorage), "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  let lost!: (error: Error) => void;
  try {
    fetcher.mockResolvedValueOnce(Response.json(closed));
    await act(async () => root.render(
      <WorkspaceContextBoundary scope={context}>
        <OwnerStopScope userId={context.userId}>
          <WorkspacePageScope scope={context}>
            <HostedOwnerConnections context={context} />
          </WorkspacePageScope>
        </OwnerStopScope>
      </WorkspaceContextBoundary>,
    ));
    await click("Stop all my connections");
    fetcher.mockImplementationOnce(() => new Promise<Response>((_, reject) => { lost = reject; }));
    await click("Confirm stop");
    expect(paths()).toEqual(["/profile", list, "/stop"]);
    const { operation_id } = body(2);
    fetcher.mockResolvedValueOnce(Response.json({ user: { userId: context.userId, workspaces: [], activeWorkspaceId: null } }));
    document.cookie = "storydump_workspace=; Max-Age=0; path=/";
    await act(async () => { window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })); });
    expect(host.textContent).toContain("Your workspace or role changed");
    await act(async () => { lost(new Error("lost")); });
    fetcher.mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: new Date().toISOString() }));
    await click("Check stop status");
    expect(host.textContent).toContain("Connections stopped at");
    expect(paths().filter(p => p === "/stop")).toHaveLength(1);
    expect(paths().at(-1)).toBe("/stop-status");
    expect(body(fetcher.mock.calls.length - 1)).toEqual({ operation_id });
    expect(fetcher.mock.calls.at(-1)?.[1]?.headers).toMatchObject({ "X-Owner-Actor": context.userId });
  } finally {
    blocked.mockRestore();
  }
});

it("keeps an account stop receipt when workspace selection changes mid-request and storage is blocked", async () => {
  fetcher.mockResolvedValueOnce(Response.json(closed));
  await show();
  const blocked = vi.spyOn(Object.getPrototypeOf(sessionStorage), "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  try {
    await click("Stop all my connections");
    fetcher.mockImplementationOnce(async () => {
      document.cookie = "storydump_workspace=; Max-Age=0; path=/";
      throw new Error("lost");
    }).mockResolvedValueOnce(Response.json({}, { status: 503 }));
    await click("Confirm stop");
    expect(paths()).toEqual(["/profile", list, "/stop", "/stop-status"]);
    expect(host.textContent).toContain("Stop unconfirmed");
    expect(host.textContent).toContain("Keep this page open");
    expect(button("Use this workspace")).toBeUndefined();
    const { operation_id } = body(2);
    fetcher.mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: new Date().toISOString() }));
    await click("Check stop status");
    expect(paths()).toEqual(["/profile", list, "/stop", "/stop-status", "/stop-status"]);
    for (const index of [2, 3, 4]) {
      expect(body(index)).toEqual({ operation_id });
      expect(fetcher.mock.calls[index][1]?.headers).toMatchObject({ "X-Owner-Actor": context.userId });
    }
    expect(host.textContent).toContain("Connections stopped at");
    expect(button("Use this workspace")).toBeUndefined();
  } finally {
    blocked.mockRestore();
  }
});

it("can stop and recover the receipt without a workspace or browser storage", async () => {
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  history.replaceState(null, "", "/welcome");
  fetcher.mockResolvedValueOnce(Response.json(closed));
  const blocked = vi.spyOn(Object.getPrototypeOf(sessionStorage), "setItem").mockImplementation(() => {
    throw new DOMException("Storage unavailable", "QuotaExceededError");
  });
  try {
    await act(async () => root.render(<HostedOwnerConnections userId={context.userId} />));
    await click("Stop all my connections");
    fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({}, { status: 503 }));
    await click("Confirm stop");
    expect(blocked).toHaveBeenCalledOnce();
    expect(paths()).toEqual(["/profile", "/stop", "/stop-status"]);
    expect(host.textContent).toContain("Stop unconfirmed");
    expect(host.textContent).toContain("Keep this page open");
    const { operation_id } = body(1);
    expect(body(2)).toEqual({ operation_id });
    fetcher.mockResolvedValueOnce(Response.json({ operation_id, stopped: true, retired_at: new Date().toISOString() }));
    await click("Check stop status");
    expect(paths()).toEqual(["/profile", "/stop", "/stop-status", "/stop-status"]);
    expect(body(3)).toEqual({ operation_id });
    expect(host.textContent).toContain("Connections stopped at");
    expect(host.textContent).not.toContain("Keep this page open");
  } finally {
    blocked.mockRestore();
  }
});

it("a fresh sign-in without a workspace can start personal withdrawal on Welcome", async () => {
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  history.replaceState(null, "", "/welcome");
  expect(sessionStorage.length).toBe(0);
  fetcher.mockResolvedValueOnce(Response.json(closed));
  await act(async () => root.render(<HostedOwnerConnections userId={context.userId} />));
  expect(paths()).toEqual(["/profile"]);
  expect(fetcher.mock.calls[0][1]?.headers).toEqual({ "X-Owner-Actor": context.userId });
  expect(button("Use this workspace")).toBeUndefined();
  await click("Stop all my connections");
  expect(button("Confirm stop")).toBeDefined();
});

const management = { ...planning, contract: "sd6", contracts: ["sd3", "sd6"] };
const readScopes = ["workspace:status", "stories:planned", "workspace:readiness", "workspace:settings", "stories:history"];
const manageScopes = [...readScopes, "changes:review", "settings:change"];

it.each([
  { offer: inspection, client: clients[0], base: ["stories:history"] },
  { offer: inspection, client: clients[2], base: readScopes },
  { offer: management, client: clients[0], base: manageScopes },
  { offer: management, client: clients[2], base: manageScopes },
])("explains preview access for $client.label on $offer.contract without fetching media", async ({ offer, client, base }) => {
  const request = { ...setup(client), scope: [...base, "stories:media"].join(" ") };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(offer));
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), contract: offer.contract }));
  await click("Use this workspace");
  expect(body(2)).toEqual({ workspace_id: context.workspaceId, request });
  for (const text of [client.client_id, "Allow posted Story previews in chat", "stories:media", "story_preview",
    "story_history", "signed-in browser link", "explicitly requests a preview", "Instagram image or video thumbnail",
    "may keep it after you revoke access", "no captions or public links", "Instagram must have confirmed the post",
    "active Instagram past posts source", "original signed-in link"]) expect(host.textContent).toContain(text);
  expect(button(offer === management ? "Allow reviewed changes" : "Allow read access")).toBeDefined();
  expect(host.querySelector("img, video, iframe")).toBeNull();
  expect(paths()).toEqual(["/profile", list, "/review"]);
  expect(navigate).not.toHaveBeenCalled();
});

function toggleScope(panel: Element, name: string) {
  return act(async () => panel.querySelector<HTMLInputElement>(`input[name="${name}"]`)!.click());
}

it("builds independent CLI and Codex permissions, with no write or chat default", async () => {
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  expect(host.textContent).not.toMatch(/--access manage|storydump_manage|--access all-reads|--access planning-and-readiness/);
  const [cli, codex] = [...host.querySelectorAll("details")].filter(item =>
    ["CLI permissions", "Codex permissions"].includes(item.querySelector("summary")?.textContent ?? ""));
  await toggleScope(cli, "settings:change");
  expect(cli.textContent).toContain("storydump owner connect --alias studio-manage --access manage --allow settings");
  expect(cli.textContent).not.toMatch(/--confirm-in|--allow publishing|--allow reschedule|--allow media/);
  expect(codex.querySelector("pre")).toBeNull();
  await toggleScope(codex, "stories:reschedule");
  const config = () => codex.querySelector("pre")!.textContent!;
  expect(config()).toContain("preview_reschedule");
  expect(config()).not.toMatch(/preview_settings|apply_change|changes:confirm|publishing:control|stories:media|story_preview/);
  await toggleScope(codex, "publishing:control");
  await toggleScope(codex, "changes:confirm");
  expect(JSON.parse(config().match(/^scopes = (.*)$/m)![1])).toEqual(
    [...readScopes, "changes:review", "stories:reschedule", "publishing:control", "changes:confirm"].sort(),
  );
  expect(JSON.parse(config().match(/^enabled_tools = (.*)$/m)![1])).toHaveLength(14);
  expect(config()).toContain("apply_change");
  expect(config()).not.toContain("preview_settings");
  expect(cli.textContent).not.toMatch(/--confirm-in|--allow publishing/);
  await toggleScope(cli, "stories:reschedule");
  await toggleScope(cli, "publishing:control");
  await toggleScope(cli, "changes:confirm");
  expect(cli.textContent).toContain("--allow settings --allow reschedule --allow publishing --confirm-in chat");
  const original = config();
  await toggleScope(cli, "stories:media");
  expect(cli.textContent).toContain("--allow media");
  expect(config()).toBe(original);
  await toggleScope(cli, "stories:media");
  await toggleScope(codex, "stories:media");
  expect(cli.textContent).not.toContain("--allow media");
  expect(config()).toContain("stories:media");
  expect(config()).toContain("story_preview");
  expect(JSON.parse(config().match(/^enabled_tools = (.*)$/m)![1])).toHaveLength(15);
  expect(paths()).toEqual(["/profile", list]);
  expect(navigate).not.toHaveBeenCalled();
});

it.each([clients[0], clients[2]])("requires fresh, exact management consent for $label", async client => {
  const chat = client.audience === "mcp";
  const scopes = chat ? [...manageScopes, "changes:confirm", "publishing:control"] : manageScopes;
  const request = { ...setup(client), scope: scopes.join(" ") };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  const review = { ...reviewFor(request), contract: "sd6" };
  fetcher.mockResolvedValueOnce(Response.json(review));
  await click("Use this workspace");
  for (const text of ["Review management access", "account handles", "preview_settings", "change_targets",
    "decline_change", "change_status", "story_history", request.redirect_uri, ...scopes]) expect(host.textContent).toContain(text);
  expect(host.textContent).not.toMatch(/preview_reschedule|can only read|No media, captions, scheduling|story_preview|stories:media/);
  expect(host.textContent).toContain(chat ? "cannot verify who replied" : "Settings confirmation only");
  expect(host.textContent?.includes("apply_change")).toBe(chat);
  expect(button("Allow read access")).toBeUndefined();
  const redirect_uri = request.redirect_uri + "?" + new URLSearchParams({
    iss: issuer, state: request.state, code: "a".repeat(43),
  });
  fetcher.mockResolvedValueOnce(Response.json({ redirect_uri }));
  await click("Allow reviewed changes");
  expect(body(3)).toEqual({ workspace_id: context.workspaceId, connection_ref: review.connection_ref, decision: "allow", state: request.state });
  expect(navigate).toHaveBeenCalledExactlyOnceWith(redirect_uri);
});

it("blocks partial, mismatched and non-owner management requests", async () => {
  for (const missing of manageScopes) {
    const partial = [...manageScopes.filter(s => s !== missing), "changes:confirm", "publishing:control"];
    expect(isOwnerRequest({ ...setup(), scope: partial.join(" ") })).toBe(false);
  }
  expect(isOwnerRequest({ ...setup(clients[1]), scope: manageScopes.join(" ") })).toBe(false);
  history.replaceState(null, "", settings + "#" + new URLSearchParams({ ...setup(), scope: manageScopes.join(" ") }));
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("admin");
  expect(button("Use this workspace")).toBeUndefined();
  expect(host.textContent).not.toMatch(/Manage with review|changes:review|Apply setting/);
  expect(paths()).toEqual(["/profile", list]);
});

const managed = { ...connectionRow("2027-01-01T00:00:00Z"), contract: "sd6", scopes: manageScopes };
const pendingChange = () => ({
  change_ref: crypto.randomUUID(), state: "pending", operation: "preview_settings", target: "Default time zone",
  before: "America/New_York", after: "America/Denver", effects: "Existing scheduled Stories keep their UTC times.",
  publishing: false, confirmation: "browser", expires_at: new Date(Date.now() + 300000).toISOString(),
});
const changesPath = "/changes" + list + "&connection_ref=" + managed.connection_ref;
const lookupPath = (change: { change_ref: string }) => changesPath + "&change_ref=" + change.change_ref;
function offerManaged(row = managed) {
  fetcher.mockResolvedValueOnce(Response.json(management))
    .mockResolvedValueOnce(Response.json({ connections: [row], next_cursor: null }));
}

it.each(["apply", "decline"])("shows the immutable preview and submits only the selected decision %s", async decision => {
  const change = pendingChange();
  offerManaged();
  await show("owner");
  expect(paths()).toEqual(["/profile", list]);
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  expect(paths().at(-1)).toBe(changesPath);
  for (const text of [context.name, managed.client_id, change.target, change.before, change.after,
    change.effects, change.expires_at.slice(0, 19).replace("T", " ") + " UTC"]) expect(host.textContent).toContain(text);
  const apply = decision === "apply";
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: apply ? "verified" : "declined" }));
  await click(apply ? "Apply setting" : "Decline");
  expect(paths().at(-1)).toBe("/changes/decision");
  expect(body(3)).toEqual({
    workspace_id: context.workspaceId, connection_ref: managed.connection_ref, change_ref: change.change_ref, decision,
  });
  expect(host.textContent).toContain(apply ? "Applied and verified" : "Declined");
  expect(button("Apply setting")).toBeUndefined();
  expect(button("Decline")).toBeUndefined();
  expect(sessionStorage.length).toBe(0);
  expect(location.href).not.toContain(change.change_ref);
});

it("checks status after an interrupted decision and never replays a move", async () => {
  const change = { ...pendingChange(), operation: "preview_reschedule", publishing: true, confirmation: "chat",
    target: "Planned Story AB12", before: "10:00 UTC", after: "11:00 UTC", effects: "Approval required." };
  offerManaged({ ...managed, scopes: [...readScopes, "stories:reschedule", "changes:review", "publishing:control", "changes:confirm"] });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  expect(host.textContent).toContain("This change can affect automatic publishing");
  fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({ changes: [{ ...change, state: "verified" }] }));
  await click("Move Story");
  expect(paths().slice(2)).toEqual([changesPath, "/changes/decision", lookupPath(change)]);
  expect(host.textContent).toContain("Applied and verified");
  expect(button("Move Story")).toBeUndefined();
});

it("refuses a changed receipt and reports uncertainty until a fresh read", async () => {
  const change = pendingChange();
  offerManaged();
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  fetcher.mockResolvedValueOnce(Response.json({ ...change, after: "UTC", state: "verified" }))
    .mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("Apply setting");
  expect(host.textContent).toContain("Outcome unknown");
  expect(host.textContent).not.toContain("Applied and verified");
  expect(button("Apply setting")?.disabled).toBe(true);
  fetcher.mockResolvedValueOnce(Response.json({ changes: [{ ...change, state: "stale" }] }));
  await click("Refresh requests");
  expect(host.textContent).toContain("Out of date");
  expect(paths().slice(-2)).toEqual([lookupPath(change), lookupPath(change)]);
  expect(button("Apply setting")).toBeUndefined();
  expect(paths().filter(p => p === "/changes/decision")).toHaveLength(1);
});

it.each([
  { ...managed, state: "revoked" },
  { ...managed, scopes: manageScopes.filter(s => s !== "changes:review") },
  { ...managed, scopes: manageScopes.filter(s => s !== "workspace:status") },
  { ...managed, scopes: [...readScopes, "changes:review", "changes:confirm"] },
])("allows history but no actions after withdrawal or narrowing %#", async row => {
  offerManaged(row);
  await show("owner");
  if (row.state !== "revoked") {
    expect(host.querySelector('[aria-label="Your connections"]')?.textContent).not.toMatch(/apply_change|preview_settings/);
  }
  fetcher.mockResolvedValueOnce(Response.json({ changes: [pendingChange(), { ...pendingChange(), state: "verified" }] }));
  await click("View requests");
  expect(host.textContent).toContain("Applied and verified");
  expect(button("Apply setting")).toBeUndefined();
  expect(button("Decline")).toBeUndefined();
});

it("discards a late decision after a selection change", async () => {
  const change = pendingChange();
  offerManaged();
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  fetcher.mockImplementationOnce(async () => {
    document.cookie = "storydump_workspace=" + crypto.randomUUID() + "; path=/";
    return Response.json({ ...change, state: "verified" });
  });
  await click("Apply setting");
  expect(host.textContent).not.toContain("Applied and verified");
  expect(host.textContent).not.toContain(change.target);
  expect(paths().slice(2)).toEqual([changesPath, "/changes/decision"]);
});

it("never offers a decision after expiry or after the original permission was dropped", async () => {
  offerManaged();
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [
    { ...pendingChange(), expires_at: "2020-01-01T00:00:00Z" },
    { ...pendingChange(), confirmation: "chat" },
    { ...pendingChange(), publishing: true },
    { ...pendingChange(), operation: "preview_reschedule" },
  ] }));
  await click("View requests");
  expect(host.textContent).toContain("Deadline passed");
  expect(host.textContent).toContain("Review unavailable");
  expect(button("Move Story")).toBeUndefined();
  expect(button("Apply setting")).toBeUndefined();
  expect(button("Decline")).toBeUndefined();
  expect(paths()).toEqual(["/profile", list, changesPath]);
});

it("keeps an open review inert through focus revalidation and discards a late result", async () => {
  const owner = { ...context, role: "owner" as const };
  const change = pendingChange();
  offerManaged();
  await act(async () => root.render(
    <WorkspaceContextBoundary scope={owner}>
      <WorkspacePageScope scope={owner}><HostedOwnerConnections context={owner} /></WorkspacePageScope>
    </WorkspaceContextBoundary>,
  ));
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  let late!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { late = resolve; }));
  await click("Apply setting");
  const review = host.querySelector('[aria-label="Recent requests"]')!;
  const checked = await regainFocus();
  expect(review.closest("[inert]")).not.toBeNull();
  let latest!: (response: Response) => void;
  offerManaged();
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { latest = resolve; }));
  await checked({ ...sameUser, workspaces: [{ ...sameUser.workspaces[0], role: "owner" }] });
  expect(paths().at(-1)).toBe(lookupPath(change));
  expect(review.isConnected && review.hasAttribute("inert")).toBe(true);
  await act(async () => { late(Response.json({ ...change, state: "verified" })); });
  expect(host.textContent).not.toContain("Applied and verified");
  expect(button("Apply setting")?.disabled).toBe(true);
  await act(async () => { latest(Response.json({ changes: [{ ...change, state: "declined" }] })); });
  expect(host.textContent).toContain("Declined");
  expect(button("Apply setting")).toBeUndefined();
  expect(paths().filter(path => path === "/changes/decision")).toHaveLength(1);
});

it("finds an older receipt on a revoked connection without offering another decision", async () => {
  const receipt = { ...pendingChange(), state: "verified" };
  offerManaged({ ...managed, state: "revoked" });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [] }));
  await click("View requests");
  const input = host.querySelector<HTMLInputElement>('[aria-label="Your connections"] input')!;
  const enter = (text: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await enter(receipt.change_ref.slice(0, 8));
  expect(button("Find request")?.disabled).toBe(true);
  await enter(receipt.change_ref);
  fetcher.mockResolvedValueOnce(Response.json({ changes: [{ ...receipt, change_ref: crypto.randomUUID() }] }));
  await click("Find request");
  expect(host.textContent).toContain("Requests unavailable");
  expect(host.textContent).not.toContain(receipt.target);
  fetcher.mockResolvedValueOnce(Response.json({ changes: [] }));
  await click("Refresh requests");
  expect(host.textContent).toContain("No matching request for this connection");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [receipt] }));
  await click("Refresh requests");
  expect(host.textContent).toContain("Applied and verified");
  expect(host.textContent).toContain(receipt.change_ref);
  expect(button("Apply setting")).toBeUndefined();
  expect(button("Decline")).toBeUndefined();
  fetcher.mockResolvedValueOnce(Response.json({ changes: [] }));
  await click("Show recent requests");
  expect(paths().slice(2)).toEqual([changesPath, lookupPath(receipt), lookupPath(receipt), lookupPath(receipt), changesPath]);
  expect(location.href).not.toContain(receipt.change_ref);
  expect(sessionStorage.length).toBe(0);
});

it("keeps an interrupted decision pinned through empty, conflicting and withdrawn history reads", async () => {
  const change = pendingChange();
  offerManaged();
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(Response.json({ changes: [] }));
  await click("Apply setting");
  expect(host.textContent).toContain("Outcome unknown");
  expect(host.textContent).toContain(change.change_ref);
  fetcher.mockResolvedValueOnce(Response.json({ changes: [{ ...change, after: "UTC", state: "verified" }] }));
  await click("Refresh requests");
  expect(host.textContent).toContain("Outcome unknown");
  expect(host.textContent).not.toContain("Applied and verified");
  fetcher.mockResolvedValueOnce(Response.json({ connections: [{ ...managed, state: "revoked" }], next_cursor: null }))
    .mockResolvedValueOnce(Response.json({ changes: [{ ...change, state: "verified" }] }));
  await click("Refresh");
  expect(host.textContent).toContain("Applied and verified");
  expect(host.textContent).not.toContain("Outcome unknown");
  expect(paths().slice(2)).toEqual([
    changesPath, "/changes/decision", lookupPath(change), lookupPath(change), list, lookupPath(change),
  ]);
  expect(sessionStorage.length).toBe(0);
});

const publishScopes = [...readScopes, "changes:review", "stories:publish"];
const photoChange = () => ({
  ...pendingChange(), operation: "preview_publish", publishing: true,
  target: "Story photo for the studio", before: "Awaiting approval", after: "Queue for publication",
  effects: "Publish to the selected account.",
});
const proposedImage = (change: { change_ref: string }) => ({
  change_ref: change.change_ref, review_code: "b".repeat(64),
  image: { type: "image", mimeType: "image/jpeg", data: "/9j/2Q==" },
});

it("separates photo review, posted previews and the right to propose a publication for each client", async () => {
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  const [cli, codex] = [...host.querySelectorAll("details")].filter(item =>
    ["CLI permissions", "Codex permissions"].includes(item.querySelector("summary")?.textContent ?? ""));
  expect(cli.querySelector('input[name="stories:review-media"]')).toBeNull();
  await toggleScope(cli, "stories:publish");
  expect(cli.textContent).toContain("--access manage --allow publish");
  expect(cli.textContent).not.toMatch(/--allow publishing|--allow media|--allow review-media/);
  expect(codex.querySelector("pre")).toBeNull();
  await toggleScope(codex, "stories:publish");
  const config = () => codex.querySelector("pre")!.textContent!;
  expect(JSON.parse(config().match(/^scopes = (.*)$/m)![1])).toEqual([...publishScopes].sort());
  expect(config()).toContain("preview_publish");
  expect(config()).not.toMatch(/apply_change|review_image|story_preview|preview_settings|preview_reschedule/);
  await toggleScope(codex, "changes:confirm");
  expect(codex.textContent).toContain("confirm in Settings");
  expect(config()).not.toContain("apply_change");
  await toggleScope(codex, "stories:review-media");
  expect(codex.textContent).toContain("in chat or Settings");
  expect(config()).toContain("review_image");
  expect(config()).toContain("apply_change");
  expect(config()).not.toMatch(/story_preview|publishing:control/);
  expect(cli.textContent).not.toContain("--allow review-media");
  await toggleScope(cli, "stories:review-media");
  expect(cli.textContent).toContain("--allow publish --allow review-media");
  await toggleScope(cli, "stories:publish");
  await toggleScope(cli, "stories:publish");
  expect(cli.textContent).not.toContain("--allow review-media");
  expect(paths()).toEqual(["/profile", list]);
});

it.each([clients[0], clients[2]])("pins photo access to a publication grant for $label", async client => {
  expect(isOwnerRequest({ ...setup(client), scope: [...manageScopes, "stories:review-media"].join(" ") })).toBe(false);
  const scopes = [...publishScopes, "stories:review-media", "changes:confirm"];
  const request = { ...setup(client), scope: scopes.join(" ") };
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), contract: "sd6" }));
  await click("Use this workspace");
  for (const text of ["preview_publish", "review_image", "already queued", "may keep a copy", "apply_change",
    "cannot verify who replied", "Review the photo and destination"]) expect(host.textContent).toContain(text);
  expect(host.textContent).not.toMatch(/story_preview|stories:media|publishing:control/);
  expect(host.querySelector("img")).toBeNull();
  expect(paths()).toEqual(["/profile", list, "/review"]);
});

it.each([false, true])("requires a displayed photo before queueing even when chat is allowed %s", async chat => {
  const change = { ...photoChange(), confirmation: chat ? "chat" : "browser" };
  const photo = proposedImage(change);
  const link = "https://storydump.app/dashboard/story-review#" + "1".repeat(64);
  offerManaged({ ...managed, scopes: [...publishScopes, "changes:confirm", ...(chat ? ["stories:review-media"] : [])] });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  expect(button("Approve and queue Story")?.disabled).toBe(true);
  expect(host.querySelector("img")).toBeNull();
  expect(paths()).toEqual(["/profile", list, changesPath]);
  fetcher.mockResolvedValueOnce(Response.json(photo));
  await click("Review photo");
  expect(paths().at(-1)).toBe("/changes/image");
  const selection = { workspace_id: context.workspaceId, connection_ref: managed.connection_ref, change_ref: change.change_ref };
  expect(body(3)).toEqual(selection);
  const img = host.querySelector("img")!;
  expect(img.src).toBe("data:image/jpeg;base64," + photo.image.data);
  expect(button("Approve and queue Story")?.disabled).toBe(true);
  await act(async () => { img.dispatchEvent(new Event("load")); });
  expect(button("Approve and queue Story")?.disabled).toBe(false);
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: "queued", review_url: link }));
  await click("Approve and queue Story");
  expect(paths().at(-1)).toBe("/changes/decision");
  expect(body(4)).toEqual({ ...selection, decision: "apply", review_code: photo.review_code });
  expect(host.textContent).toContain("Posting is unconfirmed");
  expect(host.querySelector('a[href*="/dashboard/story-review#"]')?.getAttribute("href")).toBe(link);
  expect(host.querySelector("img")).toBeNull();
  expect(button("Approve and queue Story")).toBeUndefined();
  expect(sessionStorage.length).toBe(0);
});

it("rejects mismatched and undecodable photos and permits decline without sharing an review code", async () => {
  const change = photoChange();
  offerManaged({ ...managed, scopes: publishScopes });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  fetcher.mockResolvedValueOnce(Response.json(proposedImage(photoChange())));
  await click("Review photo");
  expect(host.querySelector("img")).toBeNull();
  expect(host.textContent).toContain("could not be verified");
  fetcher.mockResolvedValueOnce(Response.json(proposedImage(change)));
  await click("Review photo");
  await act(async () => { host.querySelector("img")!.dispatchEvent(new Event("error")); });
  expect(button("Approve and queue Story")?.disabled).toBe(true);
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: "declined" }));
  await click("Decline");
  expect(body(5)).toEqual({
    workspace_id: context.workspaceId, connection_ref: managed.connection_ref, change_ref: change.change_ref, decision: "decline",
  });
  expect(host.textContent).toContain("Declined");
});

it("discards a late proposed photo after the request list is refreshed", async () => {
  const change = photoChange();
  offerManaged({ ...managed, scopes: publishScopes });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  let late!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise(resolve => { late = resolve; }));
  await click("Review photo");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("Refresh requests");
  await act(async () => { late(Response.json(proposedImage(change))); });
  expect(host.querySelector("img")).toBeNull();
  expect(button("Approve and queue Story")?.disabled).toBe(true);
  expect(paths()).not.toContain("/changes/decision");
});

it("gives each client independent scheduling and queue permissions", async () => {
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  const [cli, codex] = [...host.querySelectorAll("details")].filter(item =>
    ["CLI permissions", "Codex permissions"].includes(item.querySelector("summary")?.textContent ?? ""));
  await toggleScope(cli, "stories:plan");
  await toggleScope(codex, "stories:moderate");
  expect(cli.textContent).toContain("--access manage --allow plan");
  expect(cli.textContent).not.toContain("--allow moderate");
  const config = codex.querySelector("pre")!.textContent!;
  expect(config).toContain("preview_story");
  expect(config).not.toMatch(/preview_plan|preview_publish|apply_change|publishing:control/);
  expect(JSON.parse(config.match(/^scopes = (.*)$/m)![1])).toEqual([...readScopes, "changes:review", "stories:moderate"].sort());
  await toggleScope(cli, "stories:moderate");
  expect(cli.textContent).toContain("--allow plan --allow moderate");
});

it.each([
  ["stories:plan", "preview_plan", "Apply Story plan", "preview_story", "Confirm queue decision"],
  ["stories:moderate", "preview_story", "Confirm queue decision", "preview_plan", "Apply Story plan"],
])("only admits a matching decision for %s", async (scope, operation, label, other, wrong) => {
  const change = { ...pendingChange(), operation, target: "Story for the studio" };
  offerManaged({ ...managed, scopes: [...readScopes, "changes:review", scope] });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change, { ...pendingChange(), operation: other }] }));
  await click("View requests");
  expect(button(wrong)).toBeUndefined();
  expect(button(label)?.disabled).toBe(false);
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: "verified" }));
  await click(label);
  expect(body(3)).toEqual({
    workspace_id: context.workspaceId, connection_ref: managed.connection_ref, change_ref: change.change_ref, decision: "apply",
  });
  expect(host.textContent).toContain("Applied and verified");
});

it("shows the mix as inspectable until publishing control is present", async () => {
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  const codex = [...host.querySelectorAll("details")].find(item =>
    item.querySelector("summary")?.textContent === "Codex permissions")!;
  await toggleScope(codex, "mix:change");
  await toggleScope(codex, "changes:confirm");
  const tools = () => codex.querySelector("pre")!.textContent!;
  expect(tools()).toContain("change_targets");
  expect(tools()).not.toMatch(/preview_mix|apply_change/);
  expect(codex.textContent).toContain("No selected action can be confirmed in chat");
  await toggleScope(codex, "publishing:control");
  expect(tools()).toContain("preview_mix");
  expect(tools()).toContain("apply_change");
});

it("shows a requested sync separately from a verified change and preserves exact names", async () => {
  offerManaged({ ...managed, scopes: [...readScopes, "changes:review", "sources:change", "workspace:rename"] });
  await show("owner");
  const sync = { ...pendingChange(), operation: "preview_source", state: "requested" };
  const rename = { ...pendingChange(), operation: "preview_workspace", after: "Two  spaces" };
  fetcher.mockResolvedValueOnce(Response.json({ changes: [sync, rename] }));
  await click("View requests");
  expect(host.textContent).toContain("Request recorded");
  expect(host.textContent).toContain("Check the final outcome separately");
  expect(button("Apply source request")).toBeUndefined();
  expect(host.textContent).not.toContain("Applied and verified");
  const name = [...host.querySelectorAll("dd")].find(item => item.textContent === rename.after)!;
  expect(name.classList.contains("whitespace-pre-wrap")).toBe(true);
  expect(name.classList.contains("[overflow-wrap:anywhere]")).toBe(true);
  expect(button("Rename workspace")?.disabled).toBe(false);
});

const teamScopes = [...readScopes, "changes:review", "team:manage"];
const teamChange = () => ({
  ...pendingChange(), operation: "preview_team", target: "member@example.test",
  before: "No membership or pending invitation", after: "Create one member invitation",
  effects: "The recipient can accept to join this workspace.",
});

it("offers Team separately for each client without a target directory", async () => {
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  const [cli, codex] = [...host.querySelectorAll("details")].filter(item =>
    ["CLI permissions", "Codex permissions"].includes(item.querySelector("summary")?.textContent ?? ""));
  await toggleScope(cli, "team:manage");
  expect(cli.textContent).toContain("--access manage --allow team");
  expect(cli.textContent).not.toMatch(/--confirm-in|--allow publishing/);
  expect(codex.querySelector("pre")).toBeNull();
  await toggleScope(codex, "team:manage");
  const config = () => codex.querySelector("pre")!.textContent!;
  expect(JSON.parse(config().match(/^scopes = (.*)$/m)![1])).toEqual([...teamScopes].sort());
  expect(config()).toContain("preview_team");
  expect(config()).toContain("team_status");
  expect(config()).not.toMatch(/change_targets|apply_change|preview_workspace/);
  await toggleScope(codex, "workspace:rename");
  expect(config()).not.toContain("change_targets");
  await toggleScope(codex, "changes:confirm");
  expect(config()).toContain("apply_change");
  await toggleScope(codex, "team:manage");
  expect(config()).not.toMatch(/team:manage|preview_team|team_status|change_targets/);
  await toggleScope(codex, "stories:plan");
  expect(config()).toContain("change_targets");
  expect(paths()).toEqual(["/profile", list]);
});

it("shows the exact Team grant and email retention warning before consent", async () => {
  const request = { ...setup(), scope: teamScopes.join(" ") };
  for (const missing of [...readScopes, "changes:review"]) {
    expect(isOwnerRequest({ ...request, scope: teamScopes.filter(s => s !== missing).join(" ") })).toBe(false);
  }
  history.replaceState(null, "", settings + "#" + new URLSearchParams(request));
  fetcher.mockResolvedValueOnce(Response.json(management));
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ ...reviewFor(request), contract: "sd6" }));
  await click("Use this workspace");
  for (const text of ["team:manage", "team_status", "preview_team", "Settings confirmation only",
    "exact email address", "client may keep them", "Role upgrades, ownership and credentials stay private"]) {
    expect(host.textContent).toContain(text);
  }
  expect(host.textContent).not.toMatch(/change_targets|apply_change/);
  expect(button("Allow reviewed changes")).toBeDefined();
  expect(paths()).toEqual(["/profile", list, "/review"]);
});

it.each(["browser", "chat"])("binds a Team decision to the exact email for %s approval", async confirmation => {
  const scopes = confirmation === "chat" ? [...teamScopes, "changes:confirm"] : teamScopes;
  const target = ["a".repeat(64) + "@" + "b".repeat(60), "c".repeat(60), "d".repeat(54), "example.test"].join(".");
  expect(target).toHaveLength(254);
  const change = { ...teamChange(), target, confirmation };
  offerManaged({ ...managed, scopes });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  for (const text of [target, change.before, change.after, change.effects, "withdraws their workspace access"]) {
    expect(host.textContent).toContain(text);
  }
  expect(button("Confirm Team change")?.disabled).toBe(false);
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: "verified" }));
  await click("Confirm Team change");
  expect(body(3)).toEqual({
    workspace_id: context.workspaceId, connection_ref: managed.connection_ref, change_ref: change.change_ref, decision: "apply",
  });
  expect(host.textContent).toContain("confirms creation only");
  expect(host.textContent).toContain("A sent email does not prove delivery");
  expect(button("Confirm Team change")).toBeUndefined();
  expect(location.href).not.toContain(target);
  expect(sessionStorage.length).toBe(0);
});

it("can decline a member removal and cannot apply it under another permission", async () => {
  const change = { ...teamChange(), before: "Member", after: "Remove access", effects: "Withdraw workspace access." };
  offerManaged({ ...managed, scopes: teamScopes });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  fetcher.mockResolvedValueOnce(Response.json({ ...change, state: "declined" }));
  await click("Decline");
  expect(body(3).decision).toBe("decline");
  expect(host.textContent).toContain("Declined");
  expect(host.textContent).not.toContain("A sent email does not prove delivery");
  fetcher.mockResolvedValueOnce(Response.json({ connections: [managed], next_cursor: null }));
  await click("Refresh");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [teamChange()] }));
  await click("View requests");
  expect(host.textContent).toContain("Review unavailable");
  expect(button("Confirm Team change")).toBeUndefined();
  expect(button("Decline")).toBeUndefined();
});

it.each([
  { publishing: true },
  { state: "requested" },
  { target: "member name" },
  { target: "a".repeat(243) + "@example.test" },
  { operation: "preview_settings", target: "a".repeat(101) + "@example.test" },
])("refuses a malformed Team review or widened target %#", async invalid => {
  offerManaged({ ...managed, scopes: [...teamScopes, "settings:change"] });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [{ ...teamChange(), ...invalid }] }));
  await click("View requests");
  expect(host.textContent).toContain("Requests unavailable");
  expect(button("Confirm Team change")).toBeUndefined();
  expect(button("Apply setting")).toBeUndefined();
});

it("shows every source in a large mix before the owner decides", async () => {
  const codes = Array.from({ length: 24 }, (_, index) => index.toString(16).padStart(12, "0"));
  const before = "Equal shares among " + codes.join(", ");
  const after = "custom " + codes.map((code, i) => code + (i ? "=3%" : "=31%")).join(", ");
  const change = { ...pendingChange(), operation: "preview_mix", publishing: true, before, after };
  offerManaged({ ...managed, scopes: [...readScopes, "changes:review", "mix:change", "publishing:control"] });
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [change] }));
  await click("View requests");
  expect(host.textContent).toContain(before);
  expect(host.textContent).toContain(after);
  expect(button("Apply posting mix")?.disabled).toBe(false);
});

it("can approve an unscheduled destination without permitting a scheduled one", async () => {
  const grant = { ...managed, scopes: [...readScopes, "changes:review", "destinations:create"] };
  const parked = { ...pendingChange(), operation: "preview_destination", publishing: false,
    target: "@Example", after: "Add a handle only. No automatic schedule." };
  offerManaged(grant);
  await show("owner");
  fetcher.mockResolvedValueOnce(Response.json({ changes: [parked, {
    ...parked, change_ref: "12345678-1234-4234-8234-123456789123", after: "Start scheduling.", publishing: true,
  }] }));
  await click("View requests");
  expect(host.textContent).toContain(parked.after);
  expect(host.textContent).toContain("Review unavailable");
  expect([...host.querySelectorAll("button")].filter(b => b.textContent === "Add destination")).toHaveLength(1);
  fetcher.mockResolvedValueOnce(Response.json({ ...parked, state: "verified" }));
  await click("Add destination");
  expect(body(3).change_ref).toBe(parked.change_ref);
});

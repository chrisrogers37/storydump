// @vitest-environment jsdom

import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { OwnerConnections } from "./owner-connections";

const id = (n: number) => n.toString(16).padStart(8, "0") + "-0000-4000-8000-000000000000";
const context: WorkspaceContext = { workspaceId: id(1), userId: id(2), name: "Studio", role: "member", state: "active" };
const profile = {
  issuer: "https://issuer.invalid",
  clients: [
    { client_id: "terminal", label: "CLI", audience: "cli", redirect_uri: "http://127.0.0.1/callback" },
    { client_id: "assistant", label: "Codex", audience: "mcp", redirect_uri: "https://client.invalid/callback" },
  ],
} as const;
const request = {
  response_type: "code", client_id: "terminal", resource: profile.issuer + "/owner",
  scope: "workspace:status stories:planned", state: "sample state", redirect_uri: "http://127.0.0.1:4500/callback",
  code_challenge_method: "S256", code_challenge: "A".repeat(43),
};
const selection = {
  connection_ref: id(3), client_id: request.client_id, workspace_ref: "ws_" + "a".repeat(32),
  scopes: request.scope.split(" ").sort(), resource: request.resource, audience: "cli",
};
const review = () => ({
  ...selection, redirect_uri: request.redirect_uri, pending_until: new Date(Date.now() + 300000).toISOString(),
});
const callback = (allow = true) => request.redirect_uri + "?" + new URLSearchParams({
  iss: profile.issuer, state: request.state, ...(allow ? { code: "a".repeat(43) } : { error: "access_denied" }),
});
const stamp = "2026-01-05T09:45:00Z";
const empty = { connections: [], next_cursor: null };
const pending = {
  ...selection, state: "pending", first_read_at: null, last_read_at: null, expires_at: stamp, access_until: null,
};
const verified = { ...pending, state: "verified", first_read_at: stamp, last_read_at: stamp, access_until: stamp };
const url = "/dashboard/settings?tab=connections";
const api = "/api/me/owner-connections";
const fetcher = vi.fn<typeof fetch>();
const navigate = vi.fn();
const reply = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
const body = (index: number) => JSON.parse(String(fetcher.mock.calls[index][1]?.body));
const paths = () => fetcher.mock.calls.map(([path]) => String(path).slice(api.length));

let host: HTMLDivElement;
let root: Root;
const button = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label);
const click = (label: string) => act(async () => button(label)!.click());
const show = (scope = context) => {
  document.cookie = "storydump_workspace=" + scope.workspaceId + "; path=/";
  return act(async () => root.render(<OwnerConnections context={scope} profile={profile} navigate={navigate} />));
};

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetcher.mockReset().mockImplementation(async () => reply(empty)));
  navigate.mockReset();
  history.replaceState(null, "", url + "#" + new URLSearchParams(request));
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

it("clears the handoff but sends nothing without a reviewed synthetic profile", async () => {
  await act(async () => root.render(<OwnerConnections context={context} />));
  expect(location.hash).toBe("");
  expect(host.textContent).toBe("");
  history.replaceState(null, "", url + "#telegram");
  await act(async () => root.render(<OwnerConnections context={context} profile={{ ...profile, issuer: "https://example.com" }} />));
  expect(location.hash).toBe("#telegram");
  expect(fetcher).not.toHaveBeenCalled();
});

it.each(["&state=another", "&extra=field", "&bad=%QQ"])("discards ambiguous handoffs %s", async suffix => {
  history.replaceState(null, "", location.href + suffix);
  await show();
  expect(location.hash).toBe("");
  expect(button("Use this workspace")).toBeUndefined();
  expect(paths()).toEqual(["?workspace_id=" + context.workspaceId]);
});

it("requires the exact registered MCP destination before review", async () => {
  history.replaceState(null, "", url + "#" + new URLSearchParams({
    ...request, client_id: "assistant", resource: profile.issuer + "/mcp", redirect_uri: "https://other.invalid/callback",
  }));
  await show();
  expect(button("Use this workspace")).toBeUndefined();
  expect(host.textContent).toContain("Start again");
});

it.each(["allow", "deny"])("requires a workspace choice, then sends one %s decision and a checked callback", async decision => {
  document.cookie = "storydump_workspace=" + context.workspaceId + "; path=/";
  await act(async () => root.render(<StrictMode>
    <OwnerConnections context={context} profile={profile} navigate={navigate} />
  </StrictMode>));
  expect(location.hash).toBe("");
  expect(host.textContent).not.toContain(request.state);
  expect(document.activeElement?.textContent).toBe("Choose your workspace");
  expect(paths().every(path => path === "?workspace_id=" + context.workspaceId)).toBe(true);
  const next = paths().length;
  fetcher.mockResolvedValueOnce(reply(review()));
  await click("Use this workspace");
  expect(paths()[next]).toBe("/review");
  expect(body(next)).toEqual({ workspace_id: context.workspaceId, request });
  expect(fetcher.mock.calls[next][1]).toMatchObject({
    redirect: "error", cache: "no-store", headers: { "X-Owner-Actor": context.userId },
  });
  expect(document.activeElement?.textContent).toBe("Review read access");
  for (const text of ["Studio only", "CLI", "terminal", "127.0.0.1:4500", "stories:planned", "workspace:status",
    "Pause and dry-run", "on this device", "may keep"]) expect(host.textContent).toContain(text);
  const allow = decision === "allow";
  fetcher.mockResolvedValueOnce(reply({ redirect_uri: callback(allow) }));
  await click(allow ? "Allow read access" : "Deny");
  expect(paths()[next + 1]).toBe("/decision");
  expect(body(next + 1)).toEqual({
    workspace_id: context.workspaceId, connection_ref: selection.connection_ref, decision, state: request.state,
  });
  expect(navigate).toHaveBeenCalledExactlyOnceWith(callback(allow));
  expect(button("Deny")).toBeUndefined();
});

it.each([{ pending_until: "2000-01-01T00:00:00Z" }, { client_id: "unknown" }, { scopes: ["workspace:status"] }])(
  "declines expired or mismatched review data", async change => {
    await show();
    fetcher.mockResolvedValueOnce(reply({ ...review(), ...change }));
    await click("Use this workspace");
    expect(button("Allow read access")).toBeUndefined();
    expect(host.textContent).toContain("Couldn’t verify");
  },
);

it.each([
  callback().replace("4500", "4501"), callback().replace("issuer.invalid", "other.invalid"),
  callback().replace("sample", "changed"), callback() + "&state=extra", callback(false), null,
])("does not replay lost decisions or follow unreviewed returns", async redirect_uri => {
  await show();
  fetcher.mockResolvedValueOnce(reply(review()));
  await click("Use this workspace");
  if (redirect_uri) fetcher.mockResolvedValueOnce(reply({ redirect_uri }));
  else fetcher.mockRejectedValueOnce(new Error("lost"));
  await click("Allow read access");
  expect(host.textContent).toContain("Decision unconfirmed");
  expect(paths().filter(path => path === "/decision")).toHaveLength(1);
  expect(navigate).not.toHaveBeenCalled();
  expect(button("Deny")).toBeUndefined();
});

it.each(["change workspace", "stop"])("drops a late callback after %s", async action => {
  await show();
  fetcher.mockResolvedValueOnce(reply(review()));
  await click("Use this workspace");
  let finish!: (value: Response) => void;
  fetcher.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  await click("Allow read access");
  if (action === "stop") {
    await click("Stop all my connections");
    await click("Confirm stop");
  } else {
    await show({ ...context, workspaceId: id(4), name: "Gallery" });
    expect(host.textContent).not.toContain("Studio");
    expect(paths().at(-1)).toBe("?workspace_id=" + id(4));
  }
  await act(async () => finish(reply({ redirect_uri: callback() })));
  expect(navigate).not.toHaveBeenCalled();
  expect(button("Allow read access")).toBeUndefined();
});

it("shows unavailable separately from empty, and removes actions on session loss", async () => {
  fetcher.mockResolvedValueOnce(reply({ bad: true }));
  await show();
  expect(host.textContent).toContain("Connections unavailable");
  expect(host.textContent).not.toContain("No connections");
  fetcher.mockResolvedValueOnce(reply({}, 401));
  await click("Refresh");
  expect(host.textContent).toContain("Sign in again");
  expect(host.querySelector("button")).toBeNull();
});

it("shows only the reads in each active connection without running one", async () => {
  history.replaceState(null, "", url);
  const connections = [
    { ...verified, scopes: ["stories:planned"] },
    { ...verified, connection_ref: id(7), scopes: ["workspace:status"] },
    { ...verified, connection_ref: id(8), state: "revoked" },
  ];
  fetcher.mockResolvedValueOnce(reply({ connections, next_cursor: null }));
  await show();
  const reads = host.querySelectorAll('[aria-label="Your connections"] details');
  expect(reads).toHaveLength(2);
  expect(reads[0].textContent).toContain("planning_calendar");
  expect(reads[0].textContent).toContain("planned_reviews");
  expect(reads[0].textContent).toContain("planned_stories");
  expect(reads[0].textContent).toContain("next_offset");
  expect(reads[0].textContent).not.toContain("workspace_status");
  expect(reads[1].textContent).toContain("workspace_status");
  expect(reads[1].textContent).not.toMatch(/planned|calendar|next_offset/);
  expect(paths()).toEqual(["?workspace_id=" + context.workspaceId]);
});

it("pages by server cursor, shows all five states and confirms one revoke", async () => {
  history.replaceState(null, "", url);
  const rows = [pending, verified, { ...pending, state: "unverified", access_until: stamp },
    { ...pending, state: "expired" }, { ...verified, state: "revoked" }];
  const connections = Array.from({ length: 20 }, (_, index) => ({ ...rows[index % 5], connection_ref: id(index) }));
  fetcher.mockResolvedValueOnce(reply({ connections, next_cursor: id(19) }));
  await show();
  for (const text of ["Pending", "Verified", "Unverified", "Revoked", "Expired", "Last verified read 2026-01-05"]) {
    expect(host.textContent).toContain(text);
  }
  fetcher.mockResolvedValueOnce(reply({ connections: [verified], next_cursor: null }));
  await click("Older connections");
  expect(paths()[1]).toBe("?workspace_id=" + context.workspaceId + "&cursor=" + id(19));
  await click("Revoke");
  expect(paths()).toHaveLength(2);
  fetcher.mockResolvedValueOnce(reply({ revoked: true }));
  await click("Confirm revoke");
  expect(paths()[2]).toBe("/revoke");
  expect(body(2)).toEqual({ workspace_id: context.workspaceId, connection_ref: verified.connection_ref });
  expect(host.textContent).toContain("Connection revoked.");
});

it("checks only the signed-in actor’s saved operation after loss, never replays it or assumes empty means stopped", async () => {
  await show();
  expect(host.textContent).toContain("No connections in this workspace");
  await click("Stop all my connections");
  expect(host.textContent).toContain("active and pending connections across every workspace");
  expect(paths()).toHaveLength(1);
  fetcher.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(reply({}, 404));
  await click("Confirm stop");
  const { operation_id } = body(1);
  expect(paths().slice(1)).toEqual(["/stop", "/stop-status", "?workspace_id=" + context.workspaceId]);
  expect(body(2)).toEqual({ operation_id });
  expect(host.textContent).toContain("Stop unconfirmed");
  expect(button("Use this workspace")).toBeUndefined();
  await show({ ...context, userId: id(5) });
  expect(paths().at(-1)).toBe("?workspace_id=" + context.workspaceId);
  expect(host.textContent).not.toContain("Stop unconfirmed");
  const receipt = { operation_id, stopped: true, retired_at: stamp };
  fetcher.mockResolvedValueOnce(reply({ ...receipt, operation_id: Date.now() + "." + crypto.randomUUID() }));
  await show({ ...context, workspaceId: id(6), name: "Gallery" });
  expect(paths()[5]).toBe("/stop-status");
  expect(body(5)).toEqual({ operation_id });
  expect(host.textContent).toContain("Stop unconfirmed");
  fetcher.mockResolvedValueOnce(reply({}, 503));
  await click("Check stop status");
  expect(host.textContent).toContain("Stop unconfirmed");
  fetcher.mockResolvedValueOnce(reply(receipt)).mockResolvedValueOnce(reply({ connections: [pending], next_cursor: null }));
  await click("Check stop status");
  expect(paths().filter(path => path === "/stop")).toHaveLength(1);
  const checks = paths().flatMap((path, i) => path === "/stop-status" ? [body(i).operation_id] : []);
  expect(checks).toEqual(Array(4).fill(operation_id));
  expect(host.textContent).toContain("Connections stopped at 2026-01-05 09:45:00 UTC");
  expect(host.textContent).toContain("New permissions");
  expect(host.textContent).toContain("Pending");
  expect(sessionStorage.length).toBe(0);
});

it("keeps management available when the first stop never committed, including after reload", async () => {
  const active = { connections: [verified], next_cursor: null };
  const stops: string[] = [];
  const lookups: string[] = [];
  fetcher.mockImplementation(async (path, init) => {
    if (String(path).endsWith("/stop")) {
      const { operation_id } = JSON.parse(String(init?.body));
      stops.push(operation_id);
      if (stops.length === 1) throw new Error("Not delivered");
      return reply({ operation_id, stopped: true, retired_at: stamp });
    }
    if (String(path).endsWith("/stop-status")) {
      lookups.push(JSON.parse(String(init?.body)).operation_id);
      return reply({}, 404);
    }
    return reply(stops.length === 2 ? empty : active);
  });
  await show();
  await click("Stop all my connections");
  await click("Confirm stop");
  expect(host.textContent).toContain("Stop unconfirmed");
  expect(button("Revoke")).toBeDefined();
  act(() => root.unmount());
  root = createRoot(host);
  await show();
  expect(button("Revoke")).toBeDefined();
  await click("Check stop status");
  expect(lookups).toEqual([stops[0], stops[0], stops[0]]);
  await click("Stop all my connections");
  expect(host.textContent).toContain("new stop");
  expect(stops).toHaveLength(1);
  await click("Confirm stop");
  expect(stops).toHaveLength(2);
  expect(stops[1]).not.toBe(stops[0]);
  expect(host.textContent).toContain("Connections stopped at");
  expect(host.textContent).not.toContain("Stop unconfirmed");
  expect(sessionStorage.length).toBe(0);
});

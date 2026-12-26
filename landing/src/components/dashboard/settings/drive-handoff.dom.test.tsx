// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PortalScope } from "@/components/ui/portal-scope";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { DriveCard } from "./drive-card";

const { refresh, fetchGrant } = vi.hoisted(() => ({ refresh: vi.fn(), fetchGrant: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("./editor-read-state", () => ({
  useSettingsWrite: (_key: string, value: unknown) => ({ blocked: value === undefined }),
  SettingWriteStatus: () => null,
}));

const WS = "ws-example";
const authorize = "https://accounts.google.com/o/oauth2/v2/auth?state=synthetic";
const assign = vi.fn();
let host: HTMLDivElement;
let root: Root;
let visibility: DocumentVisibilityState;

function select(id: string) {
  document.cookie = `${WORKSPACE_COOKIE}=${id}; path=/`;
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("window", Object.create(window, { location: { value: { assign } } }));
  vi.stubGlobal("fetch", fetchGrant);
  select(WS);
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  fetchGrant.mockReset().mockImplementation(async () => Response.json({ authorizationUrl: authorize }));
  refresh.mockReset();
  assign.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function draw(status: "none" | "active" = "none", held = false) {
  act(() => root.render(
    <PortalScope.Provider value={{ held, label: "Example studio" }}>
      <DriveCard workspaceId={WS} tz="UTC" drive={{ status, connected_at: null }} isAdmin canSync
        sources={[]} mix={null} mixEstablished onError={vi.fn()} onNotice={vi.fn()} />
    </PortalScope.Provider>,
  ));
}

async function connect() {
  const control = [...host.querySelectorAll("button")].find((button) => button.textContent === "Connect Google Drive");
  expect(control).toBeDefined();
  await act(async () => { control?.click(); });
}

function show(persisted: boolean) {
  window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted }));
}
function visible(value: DocumentVisibilityState) {
  visibility = value;
  document.dispatchEvent(new Event("visibilitychange"));
}

it.each(["visibility", "Back from cache", "both"])("revalidates saved status once after %s without issuing another grant", async (event) => {
  draw();
  await connect();
  expect(fetchGrant).toHaveBeenCalledExactlyOnceWith(`/api/workspaces/${WS}/drive/connect`, expect.objectContaining({ method: "POST" }));
  expect(assign).toHaveBeenCalledExactlyOnceWith(authorize);
  expect(host.textContent).toContain("Opening Google...");
  act(() => { show(false); visible("hidden"); });
  expect(refresh).not.toHaveBeenCalled();

  act(() => {
    if (event !== "visibility") show(true);
    if (event !== "Back from cache") visible("visible");
    show(true);
  });
  expect(refresh).toHaveBeenCalledTimes(1);
  draw("active");
  expect(host.textContent).toContain("Reconnect Google Drive");
  expect(fetchGrant).toHaveBeenCalledTimes(1);
  expect(assign).toHaveBeenCalledTimes(1);
});

it("drops a delayed handoff from before a scope hold and only rechecks the saved view", async () => {
  let reply: (value: Response) => void = () => {};
  fetchGrant.mockImplementationOnce(() => new Promise<Response>((resolve) => { reply = resolve; }));
  draw();
  await connect();
  draw("none", true);
  draw();
  await act(async () => { reply(Response.json({ authorizationUrl: authorize })); });
  expect(fetchGrant).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(assign).not.toHaveBeenCalled();
});

it("latches no retry or refresh on a return after selecting a different workspace", async () => {
  draw();
  await connect();
  select("ws-other");
  act(() => { show(true); visible("visible"); });
  expect(refresh).not.toHaveBeenCalled();
  expect(fetchGrant).toHaveBeenCalledTimes(1);
  expect(assign).toHaveBeenCalledTimes(1);
});

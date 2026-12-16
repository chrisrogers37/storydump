// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ConnectionResultBanner } from "@/components/dashboard/settings/connection-result-banner";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { WorkspaceReadActions } from "./workspace-read-actions";

const { refresh } = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const assign = vi.fn();
let host: HTMLDivElement;
let root: Root;

function select(id: string) {
  document.cookie = `${WORKSPACE_COOKIE}=${id}; path=/`;
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  assign.mockReset();
  refresh.mockReset();
  // Keep the real DOM and browser event target. Only document navigation is fake.
  const browser = Object.create(window, { location: { value: { assign } } });
  vi.stubGlobal("window", browser);
  select("ws-1");
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.unstubAllGlobals();
});

function press(label: string) {
  const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
  if (!button) throw new Error(`Missing action: ${label}`);
  act(() => button.click());
}

it("navigates to the live status and mix destinations after connection", () => {
  act(() => root.render(
    <ConnectionResultBanner
      workspaceId="ws-1"
      result={{ outcome: "connected_history_on", accountId: null, historyEnabled: true, mixRevision: 3, currentMixRevision: 3 }}
    />,
  ));
  press("See current status");
  press("Open Posting mix");
  expect(assign.mock.calls).toEqual([["/dashboard"], ["/dashboard/settings?tab=general#posting-mix"]]);
});

function panel() {
  act(() => root.render(
    <WorkspaceReadActions workspaceId="ws-1" actions={[
      { href: "/dashboard/queue", label: "Open Queue" },
      { href: "/dashboard/settings?tab=general", label: "Check schedule" },
    ]}>
      Current status
    </WorkspaceReadActions>,
  ));
}

it("keeps the Queue and schedule actions distinct", () => {
  panel();
  press("Open Queue");
  press("Check schedule");
  expect(assign.mock.calls).toEqual([["/dashboard/queue"], ["/dashboard/settings?tab=general"]]);
});

it.each(["mount", "click", "focus", "pageshow", "visibilitychange"])(
  "replaces stale actions with a workspace choice on %s even after a switch back",
  (event) => {
    if (event !== "mount") panel();
    select("ws-2");
    if (event === "mount") panel();
    else if (event === "click") press("Open Queue");
    else {
      const target = event === "visibilitychange" ? document : window;
      act(() => { target.dispatchEvent(new Event(event)); });
    }
    select("ws-1");
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(assign).not.toHaveBeenCalled();
    expect(host.querySelector("button")).toBeNull();
    expect(host.querySelector("a")?.getAttribute("href")).toBe("/workspaces");
    expect(host.textContent).not.toContain("Current status");
  },
);

it("retries an inspection by rereading the scoped page and drops it after a workspace switch", () => {
  act(() => root.render(<WorkspaceReadActions workspaceId="ws-1" actions={[]} retry>
    Earlier result
  </WorkspaceReadActions>));

  press("Retry status");
  expect(refresh).toHaveBeenCalledTimes(1);
  select("ws-2");
  press("Retry status");
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(assign).not.toHaveBeenCalled();
  expect(host.querySelector("a")?.getAttribute("href")).toBe("/workspaces");
  expect(host.textContent).not.toContain("Earlier result");
});

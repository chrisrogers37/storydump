// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Workspace } from "@/lib/workspaces";
import { WorkspaceList } from "./workspace-list";

const router = { refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const workspaces: Workspace[] = [
  { id: "a", name: "Sample A", role: "owner", state: "active" },
  { id: "b", name: "Sample B", role: "member", state: "active" },
];
const fetchMock = vi.fn<typeof fetch>();
const postMessage = vi.fn();
let channel: EventTarget;
let host: HTMLDivElement;
let root: Root;

async function render(activeId: string) {
  await act(async () => root.render(
    <WorkspaceList workspaces={workspaces} userId="creator" activeId={activeId} />,
  ));
}

beforeEach(async () => {
  vi.clearAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetchMock.mockReset().mockRejectedValue(new Error("Unexpected fetch")));
  channel = new EventTarget();
  vi.stubGlobal("BroadcastChannel", function () {
    return Object.assign(channel, { postMessage, close: vi.fn() });
  });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await render("a");
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

it("says which workspace is being deleted", async () => {
  await act(async () => root.render(
    <WorkspaceList userId="creator" activeId={null} workspaces={[
      { id: "c", name: "Sample C", role: "admin", state: "offboarding" },
    ]} />,
  ));
  const row = host.querySelector("button")!;
  expect(row.textContent).toBe("Sample CAdminBeing deleted");
  expect(row.getAttribute("aria-label")).toBe("Open Sample C, Admin, Being deleted");
});

describe("workspace chooser freshness", () => {
  it("notifies other tabs as soon as selection succeeds even if verification then fails", async () => {
    const verification = Promise.withResolvers<Response>();
    fetchMock
      .mockResolvedValueOnce(Response.json({ user: { userId: "creator", activeWorkspaceId: "a", workspaces } }))
      .mockResolvedValueOnce(Response.json({ ok: true }))
      .mockReturnValueOnce(verification.promise);
    expect(host.textContent).toContain("Current");
    await act(async () => host.querySelectorAll("button")[1].click());
    expect(postMessage).toHaveBeenCalledExactlyOnceWith("changed");
    expect(host.textContent).not.toContain("Current");
    await act(async () => verification.resolve(Response.json({}, { status: 503 })));
    expect(host.querySelector("[role=alert]")).toBeTruthy();
    expect(host.textContent).not.toContain("Current");
    expect(host.querySelector('[aria-label*="current workspace"]')).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("does not resume a pending selection on Back", async () => {
    const before = Promise.withResolvers<Response>();
    fetchMock.mockReturnValueOnce(before.promise);
    await act(async () => host.querySelectorAll("button")[1].click());
    await act(async () => {
      window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
      before.resolve(Response.json({ user: { userId: "creator", activeWorkspaceId: "a", workspaces } }));
    });
    expect(router.refresh).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(postMessage).not.toHaveBeenCalled();
  });

  it("aborts the selection POST on Back and signals a late success after the chooser unmounts", async () => {
    const post = Promise.withResolvers<Response>();
    fetchMock
      .mockResolvedValueOnce(Response.json({ user: { userId: "creator", activeWorkspaceId: "a", workspaces } }))
      .mockReturnValueOnce(post.promise);
    await act(async () => host.querySelectorAll("button")[1].click());
    const [path, request] = fetchMock.mock.calls[1];
    expect(path).toBe("/api/workspaces/b/select");
    expect(request?.method).toBe("POST");
    expect(request?.signal?.aborted).toBe(false);

    await act(async () => root.render(<div>Previous page</div>));
    expect(request?.signal?.aborted).toBe(true);
    // Model a response the browser already accepted before the abort.
    const notify = vi.fn();
    const close = vi.fn();
    vi.stubGlobal("BroadcastChannel", function () { return { postMessage: notify, close }; });
    await act(async () => post.resolve(Response.json({ ok: true })));
    expect(notify).toHaveBeenCalledExactlyOnceWith("changed");
    expect(close).toHaveBeenCalledTimes(1);
    expect(postMessage).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(router.refresh).not.toHaveBeenCalled();
  });

  it.each([
    ["focus", () => window.dispatchEvent(new Event("focus"))],
    ["another tab's selection", () => channel.dispatchEvent(new Event("message"))],
    ["history", () => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))],
  ] as const)("refreshes the chooser on %s without reselecting a workspace", async (_, trigger) => {
    await act(async () => { trigger(); });
    expect(router.refresh).toHaveBeenCalledTimes(1);
    await render("b");
    expect(host.querySelector('[aria-label*="current workspace"]')?.textContent).toContain("Sample B");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(postMessage).not.toHaveBeenCalled();
  });
});

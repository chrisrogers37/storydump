// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DashboardLayout from "@/app/(dashboard)/layout";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { WorkspaceList } from "@/components/workspace/workspace-list";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { NavDrawer } from "./nav-drawer";
import { LinkDialog } from "./media/link-dialog";
import { DangerZoneCard } from "./settings/danger-zone-card";
import { WorkspacePageScope } from "./workspace-context-boundary";

const router = { refresh: vi.fn() };
const page = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/dashboard" }));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: () => page() }));

const scope: WorkspaceContext = {
  workspaceId: "a", userId: "creator", name: "Sample Studio A", role: "owner", state: "active",
};
const session = (activeWorkspaceId = "a", name = scope.name) => Response.json({
  user: { userId: scope.userId, activeWorkspaceId, workspaces: [
    { id: "a", name, role: "owner", state: "active" },
    { id: "b", name: "Sample Studio B", role: "member", state: "active" },
  ] },
});
const fetchSession = vi.fn<typeof fetch>();
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  router.refresh.mockClear();
  document.cookie = `${WORKSPACE_COOKIE}=a; path=/`;
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("BroadcastChannel", undefined);
  // jsdom has no layout. Radix scrolls the current option into view.
  HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", fetchSession.mockReset().mockRejectedValue(new Error("Unexpected fetch")));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  host.remove();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  vi.unstubAllGlobals();
});

async function render(children?: ReactNode, shell = scope, body = shell) {
  page.mockReturnValue({ context: { ...shell }, session: { displayName: "Creator" } });
  const tree = await DashboardLayout({
    children: (
      <WorkspacePageScope scope={{ ...body }}>
        <input aria-label="Draft" />
        {children}
      </WorkspacePageScope>
    ),
  });
  await act(async () => root.render(tree));
}

const draft = () => host.querySelector<HTMLInputElement>('input[aria-label="Draft"]')!;
const focus = () => window.dispatchEvent(new Event("focus"));

it("keeps Account open when WebKit blurs a summary before an inside click", async () => {
  await render();
  const menu = host.querySelector<HTMLDetailsElement>("header details")!;
  const summary = menu.querySelector("summary")!;
  menu.open = true;
  summary.focus();
  menu.querySelector("button")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  summary.dispatchEvent(new FocusEvent("focusout", { bubbles: true, relatedTarget: null }));
  expect(menu.open).toBe(true);
  draft().dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  expect(menu.open).toBe(false);

  menu.open = true;
  draft().focus();
  expect(menu.open).toBe(false);
});

describe("restoring the dashboard", () => {
  describe("returning to the selected workspace", () => {
    it("keeps the page and header in place but holds edits through both return events", async () => {
      const first = Promise.withResolvers<Response>();
      const last = Promise.withResolvers<Response>();
      fetchSession.mockReturnValueOnce(first.promise).mockReturnValueOnce(last.promise);
      await render();
      const input = draft();
      input.value = "unsaved";
      input.focus();
      const expectStable = () => {
        expect(draft()).toBe(input);
        expect(input.closest("[hidden]")).toBeNull();
        expect(input.closest("[inert]")).toBeTruthy();
        expect(host.querySelector("header")?.textContent).toContain(scope.name);
        expect(host.textContent).not.toContain("Checking workspace access");
      };
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      expectStable();
      expect(document.activeElement).not.toBe(input);
      await act(async () => { focus(); });
      await act(async () => first.resolve(session()));
      expectStable();
      await act(async () => last.resolve(session()));
      expect(draft().closest("[hidden], [inert]")).toBeNull();
      expect(draft().value).toBe("unsaved");
    });

    it.each([
      ["Back", () => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))],
      ["a different selection", () => { document.cookie = `${WORKSPACE_COOKIE}=b; path=/`; focus(); }],
    ] as const)("immediately hides the old view after %s during a focus check", async (_, interrupt) => {
      const pending = Promise.withResolvers<Response>();
      fetchSession.mockReturnValueOnce(pending.promise).mockResolvedValueOnce(session("b"));
      await render();
      await act(async () => { focus(); });
      expect(draft().closest("[hidden]")).toBeNull();
      await act(async () => { interrupt(); });
      expect(draft().closest("[hidden][inert]")).toBeTruthy();
      await act(async () => pending.resolve(session()));
      expect(draft()).toBeNull();
      expect(host.textContent).toContain("Your workspace or role changed");
    });

    it.each(["b", "; max-age=0"])("does not release a stale reply after a silent cookie change to %s", async value => {
      const pending = Promise.withResolvers<Response>();
      fetchSession.mockReturnValueOnce(pending.promise);
      await render();
      await act(async () => { focus(); });
      expect(draft().closest("[inert]")).toBeTruthy();
      document.cookie = `${WORKSPACE_COOKIE}=${value}; path=/`;
      await act(async () => pending.resolve(session()));
      expect(draft()).toBeNull();
      expect(host.textContent).toContain("Your workspace or role changed");
    });

    it("still says it is checking when a return interrupts a page refresh", async () => {
      fetchSession.mockReturnValueOnce(Promise.withResolvers<Response>().promise);
      await render(null, scope, { ...scope, name: "New studio name" });
      await act(async () => { focus(); });
      expect(host.textContent).toContain("Checking workspace access");
    });

    it("hides a failed check immediately even with another read queued", async () => {
      const first = Promise.withResolvers<Response>();
      const last = Promise.withResolvers<Response>();
      fetchSession.mockReturnValueOnce(first.promise).mockReturnValueOnce(last.promise);
      await render();
      await act(async () => { focus(); focus(); });
      await act(async () => first.resolve(Response.json({ user: null })));
      expect(draft().closest("[hidden][inert]")).toBeTruthy();
      await act(async () => last.resolve(Response.json({ user: null })));
      expect(draft()).toBeNull();
    });

    it("withholds the page after an unsuccessful check and during retry", async () => {
      const retry = Promise.withResolvers<Response>();
      fetchSession.mockResolvedValueOnce(Response.json({}, { status: 503 })).mockReturnValueOnce(retry.promise);
      await render();
      await act(async () => { focus(); });
      expect(draft().closest("[hidden][inert]")).toBeTruthy();
      await act(async () => host.querySelector<HTMLButtonElement>("main section button")!.click());
      expect(draft().closest("[hidden][inert]")).toBeTruthy();
      await act(async () => retry.resolve(Response.json({ user: null })));
      expect(draft()).toBeNull();
      expect(host.textContent).toContain("Sign in again");
    });
  });

  it("withdraws all-device sign-out while checking a changed account", async () => {
    const pending = Promise.withResolvers<Response>();
    fetchSession.mockReturnValueOnce(pending.promise);
    await render();
    const menu = host.querySelector<HTMLDetailsElement>("header details")!;
    menu.open = true;
    menu.querySelector("details")!.open = true;
    expect(menu.textContent).toContain("Sign out of all devices");
    await act(async () => { focus(); });
    expect(menu.textContent).not.toContain("Sign out of all devices");
    await act(async () => pending.resolve(Response.json({ user: {
      userId: "different", activeWorkspaceId: scope.workspaceId,
      workspaces: [{ id: scope.workspaceId, name: scope.name, role: scope.role, state: scope.state }],
    } })));
    expect(host.textContent).toContain("Your workspace or role changed");
    expect(menu.textContent).not.toContain("Sign out of all devices");
    expect(menu.textContent).toContain("Sign out");
  });

  it.each([
    ["focus", focus],
    ["visibility", () => document.dispatchEvent(new Event("visibilitychange"))],
    ["history", () => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))],
  ] as const)("waits for one trailing read after a later %s event", async (_, restore) => {
    // An unconfirmed preference keeps the view hidden through both reads.
    document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
    const first = Promise.withResolvers<Response>();
    const last = Promise.withResolvers<Response>();
    fetchSession.mockReturnValueOnce(first.promise).mockReturnValueOnce(last.promise);
    await render();
    await act(async () => { focus(); restore(); restore(); });
    expect(fetchSession).toHaveBeenCalledTimes(1);
    await act(async () => first.resolve(session()));
    expect(fetchSession).toHaveBeenCalledTimes(2);
    expect(draft().closest("[hidden][inert]")).toBeTruthy();
    await act(async () => last.resolve(session("b")));
    expect(host.textContent).toContain("Your workspace or role changed");
    expect(draft()).toBeNull();
  });

  it("checks Back after selection succeeds and its verification fails, without focus or a broadcast", async () => {
    const restored = Promise.withResolvers<Response>();
    fetchSession.mockResolvedValueOnce(session())
      .mockResolvedValueOnce(Response.json({ ok: true }))
      .mockResolvedValueOnce(Response.json({}, { status: 503 }))
      .mockReturnValueOnce(restored.promise);
    await render();
    // Model a separate chooser document while the dashboard is in the
    // back/forward cache. No channel or focus event reaches the dashboard.
    const chooser = document.createElement("div");
    const chooserRoot = createRoot(chooser);
    try {
      await act(async () => chooserRoot.render(
        <WorkspaceList userId={scope.userId} activeId="a" workspaces={[
          { id: "a", name: scope.name, role: scope.role, state: scope.state },
          { id: "b", name: "Sample Studio B", role: "member", state: "active" },
        ]} />,
      ));
      await act(async () => chooser.querySelectorAll("button")[1].click());
      expect(chooser.querySelector("[role=alert]")).toBeTruthy();
      expect(fetchSession).toHaveBeenCalledTimes(3);
    } finally {
      await act(async () => chooserRoot.unmount());
    }

    await act(async () => {
      window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    });
    expect(draft().closest("[hidden][inert]")).toBeTruthy();
    await act(async () => restored.resolve(session("b")));
    expect(draft()).toBeNull();
    expect(host.textContent).toContain("Your workspace or role changed");
    expect(fetchSession.mock.calls.map(([path, init]) => [path, init?.method ?? "GET"])).toEqual([
      ["/api/auth/session", "GET"], ["/api/workspaces/b/select", "POST"],
      ["/api/auth/session", "GET"], ["/api/auth/session", "GET"],
    ]);
  });

  it("keeps a pending check across fresh server props with equal facts", async () => {
    const check = Promise.withResolvers<Response>();
    fetchSession.mockReturnValueOnce(check.promise);
    await render();
    await act(async () => { focus(); });
    await render();
    await act(async () => check.resolve(session()));
    expect(host.textContent).not.toContain("Checking");
    expect(draft().closest("[hidden]")).toBeNull();
  });

  it("holds a draft after a focus read sees a rename until both refreshed names agree", async () => {
    const renamed = { ...scope, name: "New studio name" };
    fetchSession.mockResolvedValueOnce(session("a", renamed.name)).mockResolvedValueOnce(session("b"));
    await render();
    draft().value = "unsaved schedule";
    await act(async () => { focus(); });
    expect(draft()?.closest("[hidden][inert]")).toBeTruthy();
    expect(host.querySelector("header")?.textContent).not.toContain(scope.name);
    expect(router.refresh).toHaveBeenCalledTimes(1);
    // Neither stale props nor just one updated segment can release the hold.
    await render();
    await render(null, renamed, scope);
    expect(draft().closest("[hidden][inert]")).toBeTruthy();
    await render(null, renamed);
    expect(draft().closest("[hidden]")).toBeNull();
    expect(draft().value).toBe("unsaved schedule");
    expect(host.textContent).toContain("New studio name · Owner");
    expect(host.querySelector("header")?.textContent).toContain(renamed.name);
    expect(router.refresh).toHaveBeenCalledTimes(1);
    await act(async () => { focus(); });
    expect(draft()).toBeNull();
    expect(host.textContent).toContain("Your workspace or role changed");
  });

  it.each([false, true])("checks selection on the last renamed segment (extra focus %s)", async refocus => {
    const renamed = { ...scope, name: "New studio name" };
    fetchSession.mockResolvedValueOnce(session("a", renamed.name));
    await render();
    await act(async () => { focus(); });
    await render(null, renamed, scope);
    if (refocus) {
      fetchSession.mockResolvedValueOnce(session("a", renamed.name));
      await act(async () => { focus(); });
    }
    expect(draft().closest("[hidden][inert]")).toBeTruthy();
    document.cookie = `${WORKSPACE_COOKIE}=b; path=/`;
    await render(null, renamed);
    expect(draft()).toBeNull();
    expect(host.textContent).toContain("Your workspace or role changed");
  });

  it("keeps inline drafts across a rename but resets them on a role change", async () => {
    await render();
    draft().value = "unsaved schedule";
    const renamed = { ...scope, name: "Studio renamed" };
    // The layout and page can receive the fresh name in separate renders.
    await render(null, scope, renamed);
    expect(draft()?.closest("[hidden][inert]")).toBeTruthy();
    expect(router.refresh).toHaveBeenCalledTimes(1);
    await render(null, renamed);
    expect(host.textContent).toContain("Studio renamed · Owner");
    expect(draft().value).toBe("unsaved schedule");
    await render(null, { ...renamed, role: "member" });
    expect(draft().value).toBe("");
  });
});

describe("portaled controls", () => {
  it("holds an open library editor through a failed check and retry, then drops it on a switch", async () => {
    const submit = vi.fn();
    const pending = Promise.withResolvers<Response>();
    fetchSession.mockReturnValueOnce(pending.promise).mockResolvedValueOnce(session()).mockResolvedValueOnce(session("b"));
    await render(<LinkDialog onSubmit={submit} item={{
      id: "demo", file_name: "sample.jpg", link_url: null,
    }} />);
    draft().value = "unsaved";
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="Link sample.jpg"]')!.click());
    const dialog = () => document.querySelector('[role="dialog"]');
    const link = () => dialog()!.querySelector<HTMLInputElement>('input[type="url"]')!;
    expect(dialog()?.textContent).toContain("Sample Studio A · Owner");
    await act(async () => {
      Reflect.set(HTMLInputElement.prototype, "value", "https://example.test/draft", link());
      link().dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(dialog()!.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(false);
    await act(async () => { focus(); });
    expect(dialog()).toBeNull();
    expect(draft().closest("[inert]")).toBeTruthy();
    expect(draft().closest("[hidden]")).toBeNull();
    await act(async () => pending.resolve(Response.json({}, { status: 503 })));
    expect(dialog()).toBeNull();
    expect(host.closest("[aria-hidden=true]")).toBeNull();
    expect(document.body.style.pointerEvents).not.toBe("none");
    const retry = host.querySelector<HTMLButtonElement>("main section button")!;
    expect(retry.textContent).toBe("Try again");
    await act(async () => retry.click());
    expect(draft().value).toBe("unsaved");
    expect(link().value).toBe("https://example.test/draft");
    await act(async () => { focus(); });
    expect(dialog()).toBeNull();
    expect(draft()).toBeNull();
    expect(submit).not.toHaveBeenCalled();
  });

  it("leaves the unscoped sample drawer alone", async () => {
    await act(async () => root.render(<NavDrawer home="/demo" items={[]} />));
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="Open navigation"]')!.click());
    await act(async () => { focus(); });
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain("Navigation");
    expect(dialog?.textContent).not.toContain(scope.name);
    expect(fetchSession).not.toHaveBeenCalled();
  });

  it.each(["confirmation", "drawer", "select"])("withholds an open %s while unavailable", async (kind) => {
    fetchSession.mockResolvedValueOnce(Response.json({}, { status: 503 }));
    await render(kind === "confirmation" ? (
      <DangerZoneCard workspaceId="a" workspaceName={scope.name} state="active" restorableUntil={null} />
    ) : kind === "select" ? (
      <Select defaultOpen defaultValue="a">
        <SelectTrigger><SelectValue /></SelectTrigger>
        <SelectContent><SelectItem value="a">Example</SelectItem></SelectContent>
      </Select>
    ) : <NavDrawer workspace={scope} />);
    if (kind !== "select") {
      const trigger = kind === "drawer" ? '[aria-label="Open navigation"]' : "main button";
      await act(async () => host.querySelector<HTMLButtonElement>(trigger)!.click());
    }
    const portal = () => document.querySelector('[role="dialog"], [role="listbox"]');
    expect(portal()?.textContent).toContain(scope.name);
    expect(portal()?.textContent).toContain("Owner");
    await act(async () => { focus(); });
    expect(portal()).toBeNull();
    expect(host.textContent).toContain("Try again");
    expect(document.body.style.pointerEvents).not.toBe("none");
    expect(fetchSession).toHaveBeenCalledTimes(1);
  });
});

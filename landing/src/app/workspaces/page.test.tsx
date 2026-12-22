// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import WorkspacesPage from "./page";

const NEW_WORKSPACE = "11111111-1111-4111-8111-111111111111";
const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
const account = vi.hoisted(() => ({
  userId: "creator",
  activeWorkspaceId: "first",
  workspaces: [{ id: "first", name: "First studio", role: "owner", state: "active" }],
}));
vi.mock("next/navigation", () => ({ useRouter: () => router, redirect: vi.fn() }));
vi.mock("@/lib/entry-session", () => ({
  resolveEntrySession: async () => ({ kind: "session", session: { ...account } }),
}));
vi.mock("@/lib/workspaces", () => ({
  listMyInvitations: async () => ({ invitations: [], canResend: false }),
}));

let host: HTMLDivElement;
let root: Root;

/** A refresh reads the page again on the server and keeps the mounted tree. */
async function draw() {
  root.render(await WorkspacesPage({ searchParams: Promise.resolve({}) }));
}

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", async (path: string) => {
    if (path === "/api/workspaces") {
      account.workspaces = [
        ...account.workspaces,
        { id: NEW_WORKSPACE, name: "Example studio", role: "owner", state: "active" },
      ];
      return Response.json({ outcome: "executed", workspace_id: NEW_WORKSPACE }, { status: 201 });
    }
    account.activeWorkspaceId = NEW_WORKSPACE;
    document.cookie = `${WORKSPACE_COOKIE}=${NEW_WORKSPACE}; path=/`;
    return Response.json({ ok: true });
  });
  router.refresh.mockImplementation(draw);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(draw);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.unstubAllGlobals();
});

it("marks a workspace created here as current, with its next step still on the page", async () => {
  const input = host.querySelector("input")!;
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", "Example studio", input);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => {
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await new Promise((resolve) => setTimeout(resolve));
  });
  const current = Array.from(
    host.querySelectorAll('li [aria-label$="current workspace"]'),
    (row) => row.getAttribute("aria-label"),
  );
  expect(current).toEqual([expect.stringContaining("Example studio")]);
  expect(host.textContent).toContain("Connect Instagram");
  expect(host.textContent).toContain("Do this later");
});

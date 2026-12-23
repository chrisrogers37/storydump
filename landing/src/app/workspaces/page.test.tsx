// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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

/** Name a workspace and press Create; the port answers `created`, the select route `select`. */
async function create({
  created = { outcome: "executed", workspace_id: NEW_WORKSPACE } as object,
  select = 200,
} = {}) {
  vi.stubGlobal("fetch", async (path: string) => {
    if (path === "/api/workspaces") {
      account.workspaces = [
        ...account.workspaces.filter(({ id }) => id !== NEW_WORKSPACE),
        { id: NEW_WORKSPACE, name: "Example studio", role: "owner", state: "active" },
      ];
      return Response.json(created, { status: 201 });
    }
    if (select === 200) {
      account.activeWorkspaceId = NEW_WORKSPACE;
      document.cookie = `${WORKSPACE_COOKIE}=${NEW_WORKSPACE}; path=/`;
    }
    return Response.json({ ok: select === 200 }, { status: select });
  });
  const input = host.querySelector("input")!;
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", "Example studio", input);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => {
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await new Promise((resolve) => setTimeout(resolve));
  });
}

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  account.activeWorkspaceId = "first";
  account.workspaces = [{ id: "first", name: "First studio", role: "owner", state: "active" }];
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
  await create();
  const current = Array.from(
    host.querySelectorAll('li [aria-label$="current workspace"]'),
    (row) => row.getAttribute("aria-label"),
  );
  expect(current).toEqual([expect.stringContaining("Example studio")]);
  expect(host.textContent).toContain("Connect Instagram");
  expect(host.textContent).toContain("Do this later");
});

describe("the fold with the create form", () => {
  const fold = () => host.querySelector("details")!;

  it("opens once no workspace is left, and stays open for the next step", async () => {
    expect(host.textContent).toContain("Choose where to continue.");
    expect(fold().open).toBe(false);

    account.workspaces = [];
    await act(draw);
    expect(host.textContent).toContain("You no longer have a workspace here. Create one, or ask for a new invitation.");
    expect(host.textContent).not.toContain("Choose where to continue.");
    expect(fold().open).toBe(true);

    await create();
    expect(host.querySelector("ul")?.textContent).toContain("Example studio");
    expect(host.textContent).not.toContain("You no longer have a workspace here.");
    expect(fold().open).toBe(true);
    expect(fold().textContent).toContain("Connect Instagram");
  });
});

it.each([
  ["is a repeat of one already made", { created: { outcome: "replayed" } }],
  ["cannot be selected", { select: 503 }],
])("lists the workspace and frees the form when the create %s", async (_, answers) => {
  await create(answers);
  expect(host.querySelector("ul")?.textContent).toContain("Example studio");
  expect(host.querySelector("form button")?.textContent).toBe("Create workspace");
  expect(host.querySelector("input")?.value).toBe("");
  // The next create goes through.
  await create();
  expect(host.textContent).toContain("Connect Instagram");
});

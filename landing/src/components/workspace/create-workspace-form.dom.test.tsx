// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { CreateWorkspaceForm } from "./create-workspace-form";

const navigation = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => navigation }));

const NEW_WORKSPACE = "11111111-1111-4111-8111-111111111111";
const fetchMock = vi.fn<typeof fetch>();
const assign = vi.fn();
let host: HTMLDivElement;
let root: Root;
function submit() {
  host.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
}
function type(name: string) {
  const input = host.querySelector("input")!;
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", name, input);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

/** The port names the new workspace `workspace_id`; the select route sets the cookie. */
async function create({ selected = true, meanwhile = () => {} } = {}) {
  fetchMock.mockImplementation(async (path) => {
    if (path === "/api/workspaces") {
      meanwhile();
      return new Response(JSON.stringify({ outcome: "executed", workspace_id: NEW_WORKSPACE }), { status: 201 });
    }
    if (selected) document.cookie = `${WORKSPACE_COOKIE}=${NEW_WORKSPACE}; path=/`;
    return new Response("{}", { status: selected ? 200 : 503 });
  });
  await act(async () => submit());
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetchMock);
  // Keep the real DOM and browser event target. Only document navigation is fake.
  vi.stubGlobal("window", Object.create(window, { location: { value: { assign } } }));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  act(() => root.render(<CreateWorkspaceForm />));
  type("Example studio");
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = `${WORKSPACE_COOKIE}=; path=/; max-age=0`;
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

it.each([
  ["Connect Instagram", "/dashboard/settings?tab=accounts"],
  ["Do this later", "/dashboard"],
])("offers %s once the new workspace is selected", async (label, destination) => {
  await create();
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
    "/api/workspaces",
    `/api/workspaces/${NEW_WORKSPACE}/select`,
  ]);
  expect(host.querySelector("form")).toBeNull();
  expect(navigation.push).not.toHaveBeenCalled();
  expect(navigation.refresh).not.toHaveBeenCalled();
  const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
  act(() => button!.click());
  expect(assign).toHaveBeenCalledExactlyOnceWith(destination);
});

it("leads with Connect Instagram, with the way to put it off after it", async () => {
  await create();
  expect(Array.from(host.querySelectorAll("button"), (b) => [b.textContent, b.dataset.variant])).toEqual([
    ["Connect Instagram", "default"],
    ["Do this later", "ghost"],
  ]);
});

it("moves focus to the new workspace's name when the form goes", async () => {
  await create();
  expect(document.activeElement?.textContent).toBe("Example studio is ready.");
});

it("explains both media paths and where to resume without Telegram", async () => {
  await create();
  expect(host.textContent).toContain("eligible past posts");
  expect(host.textContent).toMatch(/past posts are off or unavailable.+Google Drive folder/);
  expect(host.textContent).toMatch(/web Queue.+Telegram is optional.+Overview/);
  expect(host.querySelectorAll("button")).toHaveLength(2);
});

it("names the workspace that was created, not what was typed while it was", async () => {
  await create({ meanwhile: () => type("Another studio") });
  expect(host.textContent).toContain("Example studio is ready.");
});

it("goes to the workspace list, with no next step, when the new workspace is not selected", async () => {
  await create({ selected: false });
  expect(navigation.push).toHaveBeenCalledExactlyOnceWith("/workspaces");
  expect(host.textContent).not.toContain("Connect Instagram");
  // Still busy: the list is another page here, and it is opening.
  expect(host.querySelector("button")?.textContent).toBe("Creating…");
});

it("asks for a workspace check when the answer names no `workspace_id`", async () => {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ id: NEW_WORKSPACE }), { status: 201 }));
  await act(async () => submit());
  expect(host.querySelector("a")?.getAttribute("href")).toBe("/workspaces");
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(navigation.push).not.toHaveBeenCalled();
});

it("needs a workspace check after response loss, with no second Create or Select", async () => {
  const request = Promise.withResolvers<Response>();
  fetchMock.mockReturnValueOnce(request.promise);
  await act(async () => {
    submit();
    submit();
  });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  await act(async () => request.reject(new TypeError("synthetic response loss")));
  expect(host.querySelector("a")?.getAttribute("href")).toBe("/workspaces");
  expect(host.textContent).toContain("Check workspaces");
  expect(host.querySelector('button[type="submit"]')).toBeNull();
  await act(async () => submit());
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(navigation.push).not.toHaveBeenCalled();
});

it("goes to the workspace list on a replay without a Select or second Create", async () => {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ outcome: "replayed" }), { status: 201 }));
  await act(async () => submit());
  expect(navigation.push).toHaveBeenCalledExactlyOnceWith("/workspaces");
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

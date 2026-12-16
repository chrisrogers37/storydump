// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CreateWorkspaceForm } from "./create-workspace-form";

const navigation = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => navigation }));

const fetchMock = vi.fn<typeof fetch>();
let host: HTMLDivElement;
let root: Root;
function submit() {
  host.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetchMock);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  act(() => root.render(<CreateWorkspaceForm />));
  const input = host.querySelector("input")!;
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", "Example studio", input);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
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

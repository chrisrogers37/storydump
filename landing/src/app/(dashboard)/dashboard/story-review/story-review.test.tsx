// @vitest-environment jsdom
// @vitest-environment-options {"url":"https://storydump.app/"}

import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WorkspaceContextBoundary, WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import type { WorkspaceContext } from "@/lib/workspace-context";
import StoryReviewPage from "./page";

const guard = vi.fn();
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: () => guard() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }), useSearchParams: () => new URLSearchParams() }));

const context: WorkspaceContext = {
  userId: crypto.randomUUID(), workspaceId: crypto.randomUUID(), role: "owner", state: "active", name: "Studio",
};
const user = {
  userId: context.userId, activeWorkspaceId: context.workspaceId,
  workspaces: [{ id: context.workspaceId, role: context.role, name: context.name, state: context.state }],
};
const api = "/api/me/owner-connections/story-review";
const path = "/dashboard/story-review";
const reference = "a".repeat(64);
const review = {
  state: "posted", evidence: "Instagram confirmation recorded", origin: "planned",
  scheduled_at: "2026-12-20T14:00:00Z", state_since: "2026-12-20T14:01:12.123456Z",
  review_url: "https://storydump.app" + path + "#" + reference,
};
const unavailable = "This Story review is unavailable";
const noMedia = "This review shows the recorded outcome only. It doesn’t load media or captions.";
const fetcher = vi.fn<typeof fetch>();
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetcher.mockReset());
  vi.stubGlobal("localStorage", { setItem: vi.fn(), getItem: () => null, removeItem: vi.fn() });
  guard.mockReset();
  history.replaceState(null, "", review.review_url);
  document.cookie = "storydump_workspace=" + context.workspaceId + "; path=/";
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

async function show(scope = context) {
  guard.mockResolvedValueOnce({ context: scope, workspaceId: scope.workspaceId });
  const page = await StoryReviewPage();
  expect(page.type).toBe(WorkspacePageScope);
  expect(page.props.scope).toBe(scope);
  await act(async () => root.render(<StrictMode>
    <WorkspaceContextBoundary scope={scope}>{page}</WorkspaceContextBoundary>
  </StrictMode>));
}

const click = (text: string) => act(async () => {
  [...host.querySelectorAll("button")].find(button => button.textContent === text)!.click();
});

it("reviews only the signed-in owner's current Story, with no media, credentials or IDs on screen", async () => {
  fetcher.mockResolvedValueOnce(Response.json(review));
  await show();
  expect(guard).toHaveBeenCalledOnce();
  expect(fetcher).toHaveBeenCalledOnce();
  expect(fetcher).toHaveBeenCalledWith(api, expect.objectContaining({
    method: "POST", redirect: "error", referrerPolicy: "no-referrer", cache: "no-store",
    body: JSON.stringify({ workspace_id: context.workspaceId, review_ref: reference }),
    headers: { "Content-Type": "application/json", "X-Owner-Actor": context.userId },
  }));
  for (const text of [context.name, review.evidence, "Planned by a member", "2026-12-20 14:00:00 UTC",
    "2026-12-20 14:01:12 UTC", "whether the Story is still visible", noMedia]) expect(host.textContent).toContain(text);
  expect(host.querySelector("img, video, iframe, a")).toBeNull();
  expect(host.textContent).not.toMatch(/is unavailable|No verified media/i);
  for (const id of [context.userId, context.workspaceId, reference]) expect(host.innerHTML).not.toContain(id);
  expect(sessionStorage.length).toBe(0);
  expect(localStorage.setItem).not.toHaveBeenCalled();
});

it.each([
  ["posted", "API post reported by a member"], ["posted", "Posted by hand according to a member"],
  ["posted", "Dry run only"], ["posted", "No confirmed outcome"], ["review_required", "Needs review"],
  ["publishing_ambiguous", "Publishing outcome uncertain"], ["scheduled", "Pending"], ["failed", "No confirmed outcome"],
])("distinguishes %s from publication confirmed by Instagram (%s)", async (state, evidence) => {
  fetcher.mockResolvedValueOnce(Response.json({ ...review, state, evidence, origin: "cadence" }));
  await show();
  expect(host.textContent).toContain(evidence);
  expect(host.textContent).toContain("Automatic schedule");
  expect(host.textContent).toContain(evidence === "Dry run only" ? "didn’t send a Story" : "Publication unconfirmed");
  expect(host.textContent?.includes(noMedia)).toBe(state === "posted");
  expect(host.textContent).not.toContain(review.evidence);
});

it.each(["", "#bad", "#" + reference.toUpperCase(), "#" + reference + "a", "?ref=" + reference,
  "?other=1#" + reference])("rejects an incomplete or noncanonical link without sending a reference %#", async suffix => {
  history.replaceState(null, "", path + suffix);
  await show();
  expect(host.textContent).toContain(unavailable);
  expect(fetcher).not.toHaveBeenCalled();
});

it.each([{ role: "admin" }, { role: "member" }, { state: "suspended" }, { state: "offboarding" }] as const)(
  "requires active ownership before looking up an outcome %#", async change => {
    await show({ ...context, ...change });
    expect(host.textContent).toContain(unavailable);
    expect(fetcher).not.toHaveBeenCalled();
  },
);

it("discards a late result when the selection changes mid-read", async () => {
  fetcher.mockImplementationOnce(async () => {
    document.cookie = "storydump_workspace=" + crypto.randomUUID() + "; path=/";
    return Response.json(review);
  });
  await show();
  expect(host.textContent).toContain(unavailable);
  expect(host.textContent).not.toContain(review.evidence);
});

it("retries the same lookup, rejects a different Story and clears stale results after loss of access", async () => {
  fetcher.mockResolvedValueOnce(Response.json({ ...review, review_url: review.review_url.slice(0, -1) + "b" }))
    .mockResolvedValueOnce(Response.json(review))
    .mockResolvedValueOnce(Response.json({ detail: "private refusal" }, { status: 404 }));
  await show();
  expect(host.textContent).toContain(unavailable);
  expect(host.textContent).not.toContain(review.evidence);
  await click("Try again");
  expect(host.textContent).toContain(review.evidence);
  await click("Refresh");
  expect(host.textContent).toContain(unavailable);
  expect(host.textContent).not.toContain(review.evidence);
  expect(host.textContent).not.toContain("private refusal");
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([api, api, api]);
});

it("replaces the review on a fragment change and ignores the older response", async () => {
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await show();
  const next = "b".repeat(64);
  const review_url = "https://storydump.app" + path + "#" + next;
  fetcher.mockResolvedValueOnce(Response.json({ ...review, review_url, evidence: "Dry run only" }));
  await act(async () => {
    history.replaceState(null, "", review_url);
    window.dispatchEvent(new Event("hashchange"));
  });
  expect(fetcher.mock.calls[1][1]?.body).toBe(JSON.stringify({ workspace_id: context.workspaceId, review_ref: next }));
  await act(async () => { finish(Response.json(review)); });
  expect(host.textContent).toContain("Dry run only");
  expect(host.textContent).not.toContain(review.evidence);
});

it("withholds a prior outcome through session and connection checks, including an actor change", async () => {
  fetcher.mockResolvedValueOnce(Response.json(review));
  await show();
  expect(host.textContent).toContain(review.evidence);
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  expect(host.textContent).not.toContain(review.evidence);
  fetcher.mockResolvedValueOnce(Response.json({ ...review, evidence: "Dry run only" }));
  await act(async () => { finish(Response.json({ user })); });
  expect(host.textContent).toContain("Dry run only");
  fetcher.mockResolvedValueOnce(Response.json({ user: { ...user, userId: crypto.randomUUID() } }));
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  expect(host.textContent).toContain("Your workspace or role changed");
  expect(host.textContent).not.toContain("Dry run only");
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([api, "/api/auth/session", api, "/api/auth/session"]);
});

// @vitest-environment jsdom
import { act, Activity } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryHistory } from "./library-history";
import { LibraryView } from "./library-view";
import type { LibraryQuery } from "@/lib/library-query";
import type { LibraryItem, LibraryOptions } from "@/lib/dashboard-payloads";
import { dispatchLibraryPreview, loadLibraryPreview } from "@/lib/library-previews";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/library-previews", async (load) => ({
  ...(await load<typeof import("@/lib/library-previews")>()),
  loadLibraryPreview: vi.fn(),
}));

const item: LibraryItem = {
  id: "item", source_id: "source", file_name: "Photo", media_kind: "image",
  mime_type: "image/jpeg", file_size: 500, category: "Trips", has_thumbnail: true,
  thumbnail_version: "version", link_url: null, state: "available", times_posted: 0,
  created_at: "2026-01-01T10:00:00Z",
  provenance: { provider: "instagram_past_posts", origin_handle: null, original_at: null },
};
const items = [item];
const choices: LibraryOptions = {
  sources: [], categories: [], sources_truncated: false, categories_truncated: false,
};
const contextRead = vi.fn<typeof fetch>();
let root: Root;
let host: HTMLDivElement;

function select(id: string) {
  document.cookie = `storydump_workspace=${id}; path=/`;
}

async function show(
  mode: "visible" | "hidden" = "visible",
  rows = items,
  options: LibraryOptions | null = choices,
  query: LibraryQuery = { filters: {} },
) {
  await act(async () => {
    root.render(<>
      <LibraryHistory />
      <Activity mode={mode}><LibraryView
        key={query.cursor} workspaceId="A" query={query} options={options}
        page={{ ok: true, data: { items: rows, first: "cutoff", next: null, workspace_tz: "UTC", as_of: "2026-01-02" } }}
      /></Activity>
    </>);
  });
}

async function click(label: string) {
  const button = host.querySelector<HTMLButtonElement>(`button[aria-label^="${label}"]`);
  expect(button?.disabled).toBe(false);
  await act(async () => button!.click());
}

function expectHeld() {
  expect(host.querySelector('a[href="/workspaces"]')).toBeTruthy();
  expect(host.textContent).not.toContain("Library results");
  expect(document.querySelector('[role="dialog"]')).toBeNull();
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", contextRead.mockReset().mockRejectedValue(new Error("Unexpected request")));
  vi.mocked(loadLibraryPreview).mockReset();
  history.replaceState({ __NA: true, __PRIVATE_NEXTJS_INTERNALS_TREE: {} }, "", "/dashboard/media");
  select("A");
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  document.cookie = "storydump_workspace=; Max-Age=0; path=/";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("blocks a delayed page from A when the chooser already selected B", async () => {
  select("B");
  await show();
  expectHeld();
  expect(contextRead).not.toHaveBeenCalled();
  expect(loadLibraryPreview).not.toHaveBeenCalled();
});

async function visitCalendar() {
  await show();
  history.pushState({ __NA: true }, "", "/dashboard/media/calendar");
  await show("hidden");
}

function observeReload() {
  const current = location;
  const reload = vi.fn(() => current.pathname + current.search);
  vi.stubGlobal("location", {
    get pathname() { return current.pathname; },
    get search() { return current.search; },
    get origin() { return current.origin; },
    reload,
  });
  return reload;
}

it("reloads the visited cursor once on same-document Back from Calendar after a row disappears", async () => {
  const reload = observeReload();
  await visitCalendar();
  expect(host.textContent).toContain("1 item on this page.");
  const cachedRestore = vi.fn();
  window.addEventListener("popstate", cachedRestore);
  try {
    history.back();
    await vi.waitFor(() => expect(reload).toHaveReturnedWith("/dashboard/media?cursor=cutoff"));
    // Duplicate notification before the replacement document is ready.
    window.dispatchEvent(new PopStateEvent("popstate", { state: history.state }));
    expect(cachedRestore).not.toHaveBeenCalled();
  } finally {
    window.removeEventListener("popstate", cachedRestore);
  }
  await show("visible", []);
  expect(host.textContent).toContain("0 items on this page.");
  expect(host.querySelector('button[aria-label^="Schedule"]')).toBeNull();
  await act(async () => {
    window.dispatchEvent(new PopStateEvent("popstate", { state: history.state }));
  });
  expect(reload).toHaveBeenCalledTimes(1);
});

it("reloads a filtered cursor once when Back stays on the Library pathname", async () => {
  const reload = observeReload();
  const filtered = { filters: { category: "Trips" }, cursor: "filtered" };
  await show("visible", items, choices, filtered);
  expect(location.search).toBe("?category=Trips&cursor=filtered");

  // The active Library link opens a new unfiltered entry in the same document.
  history.pushState({ __NA: true }, "", "/dashboard/media");
  await show();
  expect(location.search).toBe("?cursor=cutoff");
  expect(reload).not.toHaveBeenCalled();

  history.back();
  await vi.waitFor(() => expect(location.search).toBe("?category=Trips&cursor=filtered"));
  expect(reload).toHaveReturnedWith("/dashboard/media?category=Trips&cursor=filtered");
  window.dispatchEvent(new PopStateEvent("popstate", { state: history.state }));

  // Rehydrate the visited URL with the removed row missing from the fresh read.
  await act(async () => root.render(null));
  await show("visible", [], choices, filtered);
  expect(host.textContent).toContain("Results changed. Restart with these filters.");
  expect(host.querySelector<HTMLInputElement>('input[name="category"]')?.value).toBe("Trips");
  expect(reload).toHaveBeenCalledTimes(1);
});

it("leaves unrelated history events and unmarked Library entries alone", async () => {
  const reload = observeReload();
  await visitCalendar();
  window.dispatchEvent(new PopStateEvent("popstate", { state: { storydumpLibrary: { workspaceId: "A" } } }));
  history.replaceState({ __NA: true }, "", "/dashboard/media");
  window.dispatchEvent(new PopStateEvent("popstate", { state: history.state }));
  expect(reload).not.toHaveBeenCalled();
});

it("holds a previously hidden Library instead of reloading a saved cursor from another workspace", async () => {
  const reload = observeReload();
  await visitCalendar();
  select("B");
  history.back();
  await vi.waitFor(() => expect(location.pathname).toBe("/dashboard/media"));
  await show();
  expectHeld();
  expect(reload).not.toHaveBeenCalled();
});

it("holds the visible Library on a same-document history traversal without focus", async () => {
  await show();
  select("B");
  await act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); });
  expectHeld();
});

it.each(["Show preview", "Schedule"])("prevents %s after selection changes without a focus event", async (label) => {
  await show();
  select("B");
  await click(label);
  expectHeld();
  expect(contextRead).not.toHaveBeenCalled();
  expect(loadLibraryPreview).not.toHaveBeenCalled();
});

it("checks the selection after a queued preview reaches a dispatch slot", async () => {
  const occupied = Promise.withResolvers<void>();
  dispatchLibraryPreview("instagram", () => occupied.promise);
  dispatchLibraryPreview("instagram", () => occupied.promise);
  await show();
  await click("Show preview");
  expect(host.textContent).toContain("Loading preview");
  select("B");
  await act(async () => { occupied.resolve(); });
  expect(loadLibraryPreview).not.toHaveBeenCalled();
  expectHeld();
});

it("lets the user retry a pending preview cancelled while the Library was hidden", async () => {
  const image = Promise.withResolvers<string>();
  vi.mocked(loadLibraryPreview).mockReturnValueOnce(image.promise);
  await show();
  await click("Show preview");
  await show("hidden");
  expect(vi.mocked(loadLibraryPreview).mock.calls[0][1].aborted).toBe(true);
  await act(async () => { image.resolve("data:image/jpeg;base64,YQ=="); });
  await show();
  expect(host.textContent).toContain("Retry preview");
  expect(host.querySelector("img")).toBeNull();
  expect(loadLibraryPreview).toHaveBeenCalledTimes(1);
});

it("discards a preview that completes after workspace selection changes", async () => {
  const image = Promise.withResolvers<string>();
  vi.mocked(loadLibraryPreview).mockReturnValueOnce(image.promise);
  await show();
  await click("Show preview");
  expect(loadLibraryPreview).toHaveBeenCalledTimes(1);
  select("B");
  await act(async () => { image.resolve("data:image/jpeg;base64,YQ=="); });
  expectHeld();
  expect(host.querySelector("img")).toBeNull();
});

it("withholds a late schedule context after a switch", async () => {
  const pending = Promise.withResolvers<Response>();
  contextRead.mockReturnValueOnce(pending.promise);
  await show();
  await click("Schedule");
  expect(contextRead).toHaveBeenCalledTimes(1);
  select("B");
  await act(async () => { pending.resolve(Response.json({ accounts: [], workspaceTz: "UTC" })); });
  expectHeld();
});

it("does not interpret a malformed context as an empty account list", async () => {
  contextRead.mockResolvedValueOnce(Response.json({ error: "malformed_response" }));
  await show();
  await click("Schedule");
  expect(document.body.textContent).toContain("Scheduling settings could not be loaded");
  expect(document.body.textContent).not.toContain("this workspace has none");
});

it("lets Next synchronize the canonical cursor once without carrying private router markers", async () => {
  const replace = vi.spyOn(history, "replaceState");
  await show();
  await show();
  expect(replace).toHaveBeenCalledTimes(1);
  expect(replace.mock.calls[0][0]).toEqual({ storydumpLibrary: { workspaceId: "A", canGoBack: false } });
  expect(location.search).toBe("?cursor=cutoff");
});

it("offers setup when no sources are connected", async () => {
  await show("visible", []);
  expect(host.textContent).toContain("No sources connected");
  expect(host.querySelector('a[href="/dashboard/settings?tab=integrations"]')).toBeTruthy();
  expect(host.querySelector('a[href="/dashboard/settings?tab=accounts"]')?.textContent).toBe("Check Instagram options");
});

it("does not infer Drive-only capability from a complete picker containing only a Drive source", async () => {
  await show("visible", [], { ...choices, sources: [
    { id: "drive", label: "Folder", provider: "gdrive", status: "connected" },
  ] });
  expect(host.querySelector('a[href="/dashboard"]')?.textContent).toBe("Open Overview");
  expect(host.textContent).not.toMatch(/Connect Google Drive|Set up Google Drive|No sources connected/);
});

const off = { id: "s", label: "Photos", provider: "instagram_past_posts", status: "off" } as const;
it("restores the Posting mix route for a complete list of Off Instagram sources", async () => {
  await show("visible", [], { ...choices, sources: [off] });
  expect(host.textContent).toContain("Your past posts are Off");
  expect(host.querySelector('a[href="/dashboard/settings?tab=general#posting-mix"]')).toBeTruthy();
});

it.each([null, { ...choices, sources_truncated: true, sources: [off] },
  { ...choices, sources_truncated: true },
  { ...choices, categories_truncated: true },
  { ...choices, sources: [{ ...off, status: "unknown" as const }] },
])("defers to Overview when source status is uncertain %#", async (options) => {
  await show("visible", [], options);
  expect(host.querySelector('a[href="/dashboard"]')).toBeTruthy();
  expect(host.textContent).not.toMatch(/No sources connected|past posts are Off/);
});

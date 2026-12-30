// @vitest-environment jsdom
import { act, Activity, startTransition, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryHistory } from "./library-history";
import { LibraryView } from "./library-view";
import type { AccountCheck } from "@/lib/library-eligibility";
import type { LibraryQuery } from "@/lib/library-query";
import type { LibraryItem, LibraryOptions } from "@/lib/dashboard-payloads";
import { dispatchLibraryPreview, loadLibraryPreview } from "@/lib/library-previews";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/lib/library-previews", async (load) => ({
  ...(await load<typeof import("@/lib/library-previews")>()),
  loadLibraryPreview: vi.fn(),
}));

const item: LibraryItem = {
  id: "item", source_id: "source", file_name: "Photo", media_kind: "image",
  mime_type: "image/jpeg", file_size: 500, category: "Trips", has_thumbnail: true,
  thumbnail_version: "version", link_url: null, auto_approve: false, state: "available", times_posted: 0,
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
  { accounts = [], check = null, usable = null }: Partial<Pick<ComponentProps<typeof LibraryView>, "accounts" | "check" | "usable">> = {},
  failure?: { status: number; error: string } | null,
) {
  await act(async () => {
    root.render(<>
      <LibraryHistory />
      <Activity mode={mode}><LibraryView
        key={query.cursor} workspaceId="A" query={query} options={options} accounts={accounts} check={check} usable={usable}
        page={failure === null ? null : failure ? { ok: false, ...failure }
          : { ok: true, data: { items: rows, first: "cutoff", next: null, workspace_tz: "UTC", as_of: "2026-01-02" } }}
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
  refresh.mockReset();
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

/** Everything a Tab stops at, in order. */
const stops = () => [...host.querySelectorAll<HTMLElement>("a, button, select, input")];

it("puts the way on before everything else on a phone while the Library is empty", async () => {
  await show("visible", []);
  expect(stops().slice(0, 2).map(({ textContent }) => textContent)).toEqual(["Check Instagram options", "Set up Google Drive"]);
  const [phone, wide, ...more] = host.querySelectorAll('a[href="/dashboard/settings?tab=integrations"]');
  expect(more).toEqual([]);
  // One of the two on each width: a wide screen keeps it under the results.
  expect(phone.closest("div")!.classList.contains("sm:hidden")).toBe(true);
  expect(phone.closest("div")!.className).toContain("[&_a]:min-h-11");
  expect([...wide.closest("div")!.classList]).toEqual(["hidden", "sm:block"]);
  expect(host.querySelector("h2")!.compareDocumentPosition(wide) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

it("starts with the filters when they are what leaves the page empty", async () => {
  await show("visible", [], choices, { filters: { kind: "video" } });
  expect(stops()[0].textContent).toBe("Filters: 1 set");
  expect(host.textContent).not.toContain("No sources connected");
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

const folder = { id: "33333333-3333-4333-8333-333333333333", label: "Trips", provider: "gdrive", status: "connected" } as const;
const AFTER_THE_SYNC = "Photos and videos from Google Drive appear here after a folder’s first sync.";
it.each([
  ["beside past posts that are Off", [off, { ...folder, coverage: "not_synced" }]],
  ["alone", [{ ...folder, coverage: "not_synced" }]],
  // It syncs while it is Off in Posting mix too.
  ["and Off", [{ ...folder, status: "off" as const, coverage: "not_synced" }]],
  ["beside one that has synced", [{ ...folder, id: "other", coverage: "complete" }, { ...folder, coverage: "not_synced" }]],
])("says when the photos come of a folder that has not synced yet, %s", async (_, sources) => {
  await show("visible", [], { ...choices, sources });
  expect(host.textContent).toContain(AFTER_THE_SYNC);
  expect(host.querySelector('a[href="/dashboard/settings?tab=integrations"]')?.textContent).toBe("Open Connections");
  expect(host.textContent).not.toMatch(/You can also use|past posts are Off in Posting mix/);
});

it.each(["complete", "partial", "error", "paused", null])("promises nothing of a folder whose coverage is %s, and offers no other", async (coverage) => {
  await show("visible", [], { ...choices, sources: [off, { ...folder, coverage }] });
  expect(host.textContent).not.toContain(AFTER_THE_SYNC);
  expect(host.textContent).toContain("Your past posts are Off in Posting mix.");
  expect(host.textContent).not.toContain("You can also use");
});

const read = { id: "posts", label: "Example", provider: "instagram_past_posts", status: "connected", handle: "example", coverage: "complete" } as const;
it("leads to a Drive folder when the past posts were all read and there are none", async () => {
  await show("visible", [], { ...choices, sources: [read] });
  expect(stops()[0].textContent).toBe("Add a Drive folder");
  expect(host.textContent).toContain("@example has no past posts to reuse. To get Stories, add a Google Drive folder with photos or videos.");
  expect(host.textContent).not.toContain("optional");
  await show("visible", [], { ...choices, sources: [read, { ...read, id: "more", handle: "second" }] });
  expect(host.textContent).toContain("Your Instagram accounts have no past posts to reuse.");
  // A folder is there: its first sync brings something, or it needs a look.
  await show("visible", [], { ...choices, sources: [read, { ...folder, coverage: "not_synced" }] });
  expect(host.textContent).toContain(AFTER_THE_SYNC);
  await show("visible", [], { ...choices, sources: [read, { ...folder, coverage: "complete" }] });
  expect(host.textContent).toContain("Check your Google Drive folder.");
});

it.each(["indexing", "partial", "stalled", "needs_reconnect", null])("doesn't say there are no past posts while their coverage is %s", async (coverage) => {
  await show("visible", [], { ...choices, sources: [{ ...read, coverage }] });
  expect(host.textContent).not.toContain("no past posts to reuse");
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

it("names the sources that are still being read, as the picker does", async () => {
  await show("visible", items, { ...choices, sources: [
    { id: "posts", label: "Example", provider: "instagram_past_posts", status: "connected", handle: "example", coverage: "indexing" },
    { id: "old", label: "Old", provider: "gdrive", status: "unknown", coverage: "paused" },
  ] });
  expect(host.textContent).toContain("Indexed items only · UTC");
  expect([...host.querySelectorAll("p")].map((line) => line.textContent)).toEqual(expect.arrayContaining([
    "Indexing @example's past posts. Matching posts appear as indexing continues.", "Old: Paused.",
  ]));
  const picker = host.querySelector<HTMLSelectElement>('select[name="source"]')!;
  expect([...picker.options].map((option) => option.text)).toEqual(["All sources", "Example · Instagram", "Old · Drive · Paused"]);
});

it("shows the results without a claim about coverage when the sources could not be read in time", async () => {
  await show("visible", items, null);
  expect(host.textContent).toContain("Indexed items only · Coverage unknown · UTC");
  expect(host.textContent).toContain("1 item on this page.");
});

const first = { id: "11111111-1111-4111-8111-111111111111", state: "active" as const, display_name: "First account", handle: null, tz: null };
const second = { ...first, id: "22222222-2222-4222-8222-222222222222", display_name: "Second account" };
const checking = { filters: { account: second.id } };
const answer = { eligible: true, reason: null, in_the_way: [], overridable: false };

it("offers the accounts a Story can be planned onto and keeps the one chosen", async () => {
  await show("visible", items, choices, checking, { accounts: [first, second, { ...first, id: "moved", state: "moved" }] });
  const picker = host.querySelector<HTMLSelectElement>('select[name="account"]')!;
  expect([...picker.options].map((option) => option.text)).toEqual(["No account", "First account", "Second account"]);
  expect(picker.value).toBe(second.id);
});

it("keeps a chosen account it could not read the details of", async () => {
  await show("visible", items, choices, checking, { accounts: null });
  const picker = host.querySelector<HTMLSelectElement>('select[name="account"]')!;
  expect(picker.selectedOptions[0].text).toBe("Selected account (details unavailable)");
  expect(host.textContent).toContain("Account choices could not be loaded.");
});

it("shows the results first, then what the chosen account can do with each", async () => {
  const check = Promise.withResolvers<AccountCheck>();
  const rows = [item, { ...item, id: "reused", file_name: "Reused photo" }];
  await show("visible", rows, choices, checking, { accounts: [first, second], check: check.promise });
  expect(host.textContent).toContain("2 items on this page.");
  expect(host.textContent).toContain("Checking these items for Second account");
  expect(host.textContent).not.toMatch(/an be scheduled/);
  await act(async () => check.resolve({
    item: answer,
    reused: { eligible: false, reason: "locked", in_the_way: ["reject"], overridable: false },
  }));
  expect(host.textContent).toContain("1 of 2 can be scheduled on Second account now.");
  const cards = [...host.querySelectorAll("button")].filter((button) => button.textContent === "Schedule…")
    .map((button) => button.closest('[data-slot="card"]')!.textContent);
  expect(cards[0]).toContain("Can be scheduled.");
  expect(cards[1]).toContain("Can't be scheduled: it was rejected.");
});

const unfinished = "The check for Second account did not finish. Refresh this page to try again.";
it.each([
  ["does not finish", () => Promise.resolve<AccountCheck>("unread"), unfinished],
  ["loses its connection", () => Promise.reject(new Error("closed")), unfinished],
  ["finds an account that takes no Stories", () => Promise.resolve<AccountCheck>("account"),
    "Stories can't be planned onto Second account. Choose another account."],
])("keeps the results and claims nothing about them when the check %s", async (_, check, copy) => {
  await show("visible", items, choices, checking, { accounts: [first, second], check: check() });
  expect(host.textContent).toContain(copy);
  expect(host.textContent).toContain("1 item on this page.");
  expect(host.textContent).not.toMatch(/an be scheduled|Can't be scheduled|Checking/);
});

it("shows a page that is read again at once, with the last answers until the new ones come", async () => {
  await show("visible", items, choices, checking, { accounts: [first, second], check: Promise.resolve({ item: answer }) });
  const again = Promise.withResolvers<AccountCheck>();
  let drawn: Promise<void> | undefined;
  // As the router does: a refresh is a transition.
  startTransition(() => {
    drawn = show("visible", [{ ...item, category: "Moved" }], choices, checking,
      { accounts: [first, second], check: again.promise });
  });
  await drawn;
  expect(host.textContent).toContain("Moved");
  expect(host.textContent).toContain("Can be scheduled.");
  await act(async () => again.resolve({ item: { ...answer, eligible: false, reason: "live_intent" } }));
  expect(host.textContent).toContain("Can't be scheduled: it is already waiting to post on this account.");
});

it("drops the answers of an earlier read that come after a later one's", async () => {
  const late = Promise.withResolvers<AccountCheck>();
  await show("visible", items, choices, checking, { accounts: [first, second], check: late.promise });
  await show("visible", items, choices, checking, { accounts: [first, second],
    check: Promise.resolve({ item: { ...answer, eligible: false, reason: "source_off" } }) });
  await act(async () => late.resolve({ item: answer }));
  expect(host.textContent).toContain("Can't be scheduled: its source is Off.");
});

it("does not count the checked account as a filter on an empty page", async () => {
  await show("visible", [], choices, checking, { accounts: [first, second] });
  expect(host.textContent).toContain("No sources connected");
  expect(host.textContent).not.toContain("No indexed items match these filters.");
});

/** Set a field of the open Schedule dialog as a person's change does. */
async function change(field: HTMLInputElement | HTMLSelectElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value")!.set!.call(field, value);
    field.dispatchEvent(new Event(field instanceof HTMLInputElement ? "input" : "change", { bubbles: true }));
  });
}

async function press(text: string) {
  const button = [...document.querySelectorAll("button")].find(({ textContent }) => textContent === text)!;
  await act(async () => button.click());
}

/** Plan the open dialog's item, and answer the account the command names. */
async function plannedOnto() {
  const when = document.querySelector<HTMLInputElement>('input[type="datetime-local"]')!;
  await change(when, "2027-03-09T18:00");
  await act(async () => when.form!.requestSubmit());
  const [url, init] = contextRead.mock.calls.at(-1)!;
  expect(url).toBe("/api/workspaces/A/commands/schedule_item");
  return JSON.parse(String(init!.body)).ig_account_id;
}

function answerSchedule() {
  contextRead.mockImplementation(async (url) => Response.json(
    String(url).endsWith("/schedule-context") ? { accounts: [first, second], workspaceTz: "UTC" } : { outcome: "executed" },
  ));
}

it.each([
  ["the checked account, then reads the page again", checking, Promise.resolve({ item: answer }), second.id, 1],
  ["the first account when none is checked, and leaves the page alone", { filters: {} }, null, first.id, 0],
])("plans onto %s", async (_, query, check, account, reads) => {
  answerSchedule();
  await show("visible", items, choices, query, { accounts: [first, second], check });
  await click("Schedule");
  expect(await plannedOnto()).toBe(account);
  expect(refresh).not.toHaveBeenCalled();
  await press("Done");
  expect(refresh).toHaveBeenCalledTimes(reads);
});

it("opens every dialog on the checked account, whatever the last one was changed to", async () => {
  answerSchedule();
  await show("visible", items, choices, checking, { accounts: [first, second], check: Promise.resolve({ item: answer }) });
  await click("Schedule");
  await change(document.querySelector<HTMLSelectElement>('[role="dialog"] form select')!, first.id);
  await press("Cancel");
  expect(refresh).not.toHaveBeenCalled();
  await click("Schedule");
  expect(await plannedOnto()).toBe(second.id);
});

it("gives an item allowed again its Schedule… back, which takes the focus of the button that went", async () => {
  contextRead.mockImplementation(async () => Response.json({ outcome: "executed" }));
  await show("visible", [{ ...item, marks: [{ kind: "reject", until: null }] }]);
  const allow = host.querySelector<HTMLButtonElement>('button[aria-label^="Allow "]')!;
  expect(allow.parentElement!.textContent).toBe("RejectedAllow again");
  allow.focus();
  await act(async () => allow.click());
  expect(contextRead.mock.calls.map(([url]) => url)).toEqual(["/api/workspaces/A/commands/allow_item"]);
  expect(refresh).toHaveBeenCalledTimes(1);

  await show("visible", [{ ...item, marks: [] }]);
  expect(allow.isConnected).toBe(false);
  expect(document.activeElement?.textContent).toBe("Schedule…");
});

const usableOnly = { filters: { kind: "image", account: second.id, show: "usable" } };
const asks = { eligible: false, reason: "locked", in_the_way: ["recent"], overridable: true };
const link = (text: string) => [...host.querySelectorAll("a")].find(({ textContent }) => textContent === text);

it("offers the filter once an account is chosen", async () => {
  await show("visible", items, choices, { filters: {} }, { accounts: [first, second] });
  const box = host.querySelector<HTMLInputElement>('input[name="show"]')!;
  expect(box.closest("label")!.textContent).toBe("Show only what this account can use now");
  expect(box.disabled).toBe(true);
  await change(host.querySelector<HTMLSelectElement>('select[name="account"]')!, second.id);
  expect(box.disabled).toBe(false);
  expect(box.checked).toBe(false);
});

const folding = () => host.querySelector<HTMLButtonElement>("button[aria-expanded]")!;
/** What each link of the folded filters takes away, and the address it leaves. */
const clears = () => [...host.querySelectorAll("a")].map((a) => [a.textContent!, a.getAttribute("href")!])
  .filter(([text]) => text.startsWith("Clear filter: ")).map(([text, href]) => [text.slice("Clear filter: ".length), href]);
const clearAll = () => [...folding().parentElement!.querySelectorAll("a")].filter(({ textContent }) => textContent === "Clear filters")
  .map((a) => a.getAttribute("href"));

it("folds the filters into one button on a phone, which says whether they are open and keeps the focus", async () => {
  await show("visible", items, choices, { filters: { kind: "image" } });
  const button = folding();
  const form = host.querySelector("form")!;
  expect(form.id).toBeTruthy();
  expect(button.getAttribute("aria-controls")).toBe(form.id);
  // A wide screen has the form, and neither the button nor the links beside it.
  expect(button.parentElement!.classList.contains("sm:hidden")).toBe(true);
  expect(form.classList.contains("sm:block")).toBe(true);
  const seen = () => [button.getAttribute("aria-expanded"), !form.classList.contains("hidden"), clears().length];
  expect(seen()).toEqual(["false", false, 1]);

  button.focus();
  await act(async () => button.click());
  expect(seen()).toEqual(["true", true, 0]);
  expect(document.activeElement).toBe(button);
  expect(stops()[stops().indexOf(button) + 1].getAttribute("name")).toBe("provider");

  await act(async () => button.click());
  expect(seen()).toEqual(["false", false, 1]);
  expect(document.activeElement).toBe(button);
});

const moved = { ...first, id: "55555555-5555-4555-8555-555555555555", display_name: "Old account", state: "moved" };
it.each<[string, LibraryQuery["filters"], string[]]>([
  ["nothing", {}, []],
  ["the length of a page, which nobody sets", { limit: "12" }, []],
  ["a provider", { provider: "gdrive" }, ["Google Drive"]],
  ["a source, as the picker names it", { source: folder.id }, ["Trips · Drive"]],
  ["a source it can't name", { source: first.id }, ["Selected source (details unavailable)"]],
  ["a kind", { kind: "image" }, ["Photo"]],
  ["a category", { category: "Food & drink" }, ["Category · Food & drink"]],
  ["a date and both its ends, as one", { date: "original", from: "2026-10-01", to: "2026-10-08" },
    ["Original post · From Oct 1, 2026 · Before Oct 8, 2026"]],
  ["a date that is unknown", { date: "unknown" }, ["Original date unavailable (Instagram)"]],
  ["a rotation use", { use: "workspace_unused" }, ["Workspace rotation · None recorded"]],
  ["the rejected items", { use: "workspace_rejected" }, ["Workspace rotation · Rejected"]],
  ["the checked account", { account: second.id }, ["Second account"]],
  ["an account it can't name", { account: folder.id }, ["Selected account (details unavailable)"]],
  ["an account that takes no Stories any more", { account: moved.id }, ["Old account \u2014 Moved"]],
  ["the account and only what it can use", { account: second.id, show: "usable" },
    ["Second account", "Show only what this account can use now"]],
])("says on the folded filters what is set: %s", async (_, filters, names) => {
  await show("visible", items, { ...choices, sources: [folder] }, { filters }, { accounts: [first, second, moved] });
  expect(clears().map(([name]) => name)).toEqual(names);
  expect(folding().textContent).toBe(names.length ? `Filters: ${names.length} set` : "Filters");
});

it("takes one filter away and keeps the rest, without opening the form", async () => {
  const day = "date=added&from=2026-10-01";
  const account = `account=${second.id}`;
  const filters = { provider: "gdrive", kind: "image", date: "added", from: "2026-10-01", account: second.id, show: "usable", limit: "12" };
  await show("visible", items, choices, { filters, cursor: "page" }, { accounts: [first, second], usable: { item: answer } });
  expect(clears()).toEqual([
    ["Google Drive", `/dashboard/media?kind=image&${day}&${account}&show=usable&limit=12`],
    ["Photo", `/dashboard/media?provider=gdrive&${day}&${account}&show=usable&limit=12`],
    ["Added to Library · From Oct 1, 2026", `/dashboard/media?provider=gdrive&kind=image&${account}&show=usable&limit=12`],
    // Only an account can use something, so that goes with it.
    ["Second account", `/dashboard/media?provider=gdrive&kind=image&${day}&limit=12`],
    ["Show only what this account can use now", `/dashboard/media?provider=gdrive&kind=image&${day}&${account}&limit=12`],
  ]);
});

it.each([[{ kind: "image" }, 0], [{ kind: "image", provider: "gdrive" }, 1]])(
  "offers to clear all filters at once from two on: %o", async (filters, offers) => {
    await show("visible", items, choices, { filters });
    expect(clearAll()).toEqual(Array(offers).fill("/dashboard/media"));
  });

it("names what it can't read as it came, and always offers a way out of an address the page can't use", async () => {
  await show("visible", [], choices, { filters: { provider: "constructor", from: "2026-02-31" }, error: "filters" }, {}, null);
  expect(host.querySelector('[role="alert"]')!.textContent).toBe("Check the filter values and date range.");
  expect(clears()).toEqual([
    ["constructor", "/dashboard/media?from=2026-02-31"],
    ["From 2026-02-31", "/dashboard/media?provider=constructor"],
  ]);
  // A filter that stands in the address twice has no value to name.
  await show("visible", [], choices, { filters: {}, error: "filters" }, {}, null);
  expect(clears()).toEqual([]);
  expect(clearAll()).toEqual(["/dashboard/media"]);
});

// Safari doesn't focus a box that is ticked by a tap.
it.each([
  ["a field has the focus", () => host.querySelector<HTMLSelectElement>('select[name="kind"]')!.focus()],
  ["a box was ticked", () => host.querySelector<HTMLInputElement>('input[name="show"]')!.click()],
])("keeps the form a phone was turned upright on, since a phone on its side shows it unfolded: %s", async (_, use) => {
  await show("visible", items, choices, { filters: { account: second.id } }, { accounts: [first, second], check: Promise.resolve({ item: answer }) });
  expect(folding().getAttribute("aria-expanded")).toBe("false");
  await act(async () => use());
  expect(folding().getAttribute("aria-expanded")).toBe("true");
  expect(host.querySelector("form")!.classList.contains("hidden")).toBe(false);
});

it("goes back to the account in the address when the filters fold, so the shortlist stays", async () => {
  await show("visible", items, choices, { filters: { account: second.id } }, { accounts: [first, second], check: Promise.resolve({ item: answer }) });
  const account = host.querySelector<HTMLSelectElement>('select[name="account"]')!;
  const seen = () => [account.value, host.textContent!.includes("Shortlist for Second account")];
  for (const other of [first.id, ""]) {
    await act(async () => folding().click());
    await change(account, other);
    expect(seen()).toEqual([other, false]);
    await act(async () => folding().click());
    expect(seen()).toEqual([second.id, true]);
  }
});

it("gives every filter 44 px and 16 px text on a phone", async () => {
  await show();
  const form = host.querySelector("form")!;
  const fields = [...form.querySelectorAll('select, input:not([type="checkbox"])')];
  expect(fields).toHaveLength(9);
  for (const field of fields) expect([...field.classList]).toEqual(expect.arrayContaining(["min-h-11", "sm:min-h-0", "text-base", "sm:text-sm"]));
  expect([...form.querySelector('input[type="checkbox"]')!.closest("label")!.classList]).toEqual(expect.arrayContaining(["min-h-11", "sm:min-h-0"]));
  const buttons = [...form.querySelectorAll('[data-slot="button"]')];
  expect(buttons).toHaveLength(2);
  for (const button of buttons) expect(button.classList.contains("pointer-coarse:min-h-11")).toBe(true);
});

it("shows a photo whole at every width, in a box that is as high before it loads and starts the card", async () => {
  await show("visible", [item, { ...item, id: "bare", file_name: "Bare", has_thumbnail: false }]);
  const cards = [...host.querySelectorAll('[data-slot="card"]')];
  const [box, bare] = cards.map((card) => card.firstElementChild!);
  const height = (of: Element) => [...of.classList].filter((name) => /(^|:)h-/.test(name));
  expect(height(box)).toEqual(["h-64"]);
  // Beside others it keeps their height, and alone in a row on a phone it takes less.
  expect(height(bare)).toEqual(["h-32", "sm:h-64"]);
  for (const card of cards) expect([...card.classList]).toEqual(expect.arrayContaining(["gap-0", "py-0", "overflow-hidden"]));
  vi.mocked(loadLibraryPreview).mockResolvedValueOnce("data:image/jpeg;base64,YQ==");
  await click("Show preview");
  expect([...host.querySelector("img")!.classList]).toEqual(["absolute", "inset-0", "h-full", "w-full", "object-contain"]);
  expect(height(box)).toEqual(["h-64"]);
});

it("lets the rotation badge take two lines on a narrow card rather than run out of it", async () => {
  await show("visible", [{ ...item, auto_approve: true }]);
  const badge = [...host.querySelectorAll('[data-slot="badge"]')].find((each) => each.textContent!.startsWith("Workspace rotation"))!;
  expect([...badge.classList]).toEqual(expect.arrayContaining(["min-w-0", "shrink", "whitespace-normal"]));
  expect([...badge.classList].filter((name) => ["shrink-0", "whitespace-nowrap"].includes(name))).toEqual([]);
  expect(badge.parentElement!.classList.contains("min-w-0")).toBe(true);
  // The dot stays with the word before it, so the second line starts with what it says.
  expect(badge.querySelector(".whitespace-nowrap")!.textContent).toBe("rotation ·");
});

it("lists what the account can use, each item with its answer from the start", async () => {
  const rows = [item, { ...item, id: "reused", file_name: "Reused photo" }];
  await show("visible", rows, choices, usableOnly, { accounts: [first, second], usable: { item: answer, reused: asks } });
  expect(host.querySelector<HTMLInputElement>('input[name="show"]')!.checked).toBe(true);
  expect(host.textContent).toContain("1 of 2 can be scheduled on Second account now, plus 1 after you confirm.");
  expect(host.textContent).toContain("Schedule will ask first: it was posted on this account recently.");
  expect(host.textContent).not.toContain("Checking");
  expect(link("Show all items")).toBeUndefined();
});

it("says when nothing that matches can be scheduled, and offers every item with its reason", async () => {
  await show("visible", [], choices, usableOnly, { accounts: [first, second], usable: {} });
  expect(host.textContent).toContain("Nothing that matches can be scheduled on Second account now.");
  expect(host.textContent).not.toMatch(/0 of 0|No sources connected|No indexed items match/);
  expect(link("Show all items")!.getAttribute("href")).toBe(`/dashboard/media?kind=image&account=${second.id}`);
});

it.each([
  ["ran out of time", { status: 503, error: "library_read_timeout" }, {},
    "Checking what Second account can use took too long, so nothing is shown."],
  ["failed another way", { status: 503, error: "target_router_unreachable" }, {}, "Your Library could not be loaded."],
  ["found an account that takes no Stories", { status: 404, error: "http_404" }, {},
    "Stories can't be planned onto Second account. Choose another account."],
  ["found no such account or source", { status: 404, error: "http_404" }, { source: first.id },
    "The selected source, account or workspace is unavailable."],
])("lists no item when the filtered read %s", async (_, failure, more, copy) => {
  const query = { filters: { ...usableOnly.filters, ...more }, cursor: "page" };
  const accounts = [first, second];
  await show("visible", items, choices, query, { accounts, usable: { item: answer } });
  expect(host.querySelector('button[aria-label^="Schedule"]')).toBeTruthy();
  // The same page, read again: what it listed before goes too.
  await show("visible", items, choices, query, { accounts }, failure);
  expect(host.querySelector('[role="alert"]')!.textContent).toContain(copy);
  expect(host.querySelector('button[aria-label^="Schedule"]')).toBeNull();
  expect(host.textContent).not.toMatch(/on this page|an be scheduled/);
  expect(link("Retry")!.getAttribute("href")).toContain("show=usable&cursor=page");
  expect(link("Show all items")!.getAttribute("href")).not.toMatch(/show=|cursor=/);
});

it("says when a page link is out of date, and offers a restart instead of a retry", async () => {
  const query = { filters: { kind: "image" }, cursor: "page" };
  await show("visible", items, choices, query, {}, { status: 422, error: "invalid_library_cursor" });
  expect(host.querySelector('[role="alert"]')!.textContent)
    .toBe("This Library page has expired or the search changed. Restart with the current filters.");
  expect(link("Restart results")!.getAttribute("href")).toBe("/dashboard/media?kind=image");
  expect(link("Retry")).toBeUndefined();
});

it("moves to the results when a planned Story takes the focused card off the page", async () => {
  answerSchedule();
  const rows = [item, { ...item, id: "next", file_name: "Next photo" }];
  const accounts = [first, second];
  await show("visible", rows, choices, usableOnly, { accounts, usable: { item: answer, next: answer } });
  await click("Schedule Instagram post");
  await plannedOnto();
  await press("Done");
  expect(refresh).toHaveBeenCalledTimes(1);
  await vi.waitFor(() => expect(document.activeElement).toBe(host.querySelector('button[aria-label^="Schedule"]')));
  await show("visible", [rows[1]], choices, usableOnly, { accounts, usable: { next: answer } });
  expect(document.activeElement?.textContent).toBe("Library results");
});

const drive = (id: string): LibraryItem => ({ ...item, id, file_name: id, provenance: null, has_thumbnail: false });
const picks = () => [...host.querySelectorAll<HTMLButtonElement>("[data-pick]")];
const names = () => picks().map((button) => button.getAttribute("aria-label"));
const accounts = [first, second];

it("previews once across views and swaps, dismisses and resets without any writes", async () => {
  const rows = [item, drive("B"), drive("C"), drive("D"), drive("locked")];
  const usable = { item: answer, B: answer, C: answer, D: answer, locked: asks };
  await show("visible", rows, choices, usableOnly, { accounts, usable });
  vi.mocked(loadLibraryPreview).mockResolvedValueOnce("data:image/jpeg;base64,YQ==");
  await click("Show preview");
  const picture = host.querySelector("img");
  expect(picture).toBeTruthy();
  await press("Show shortlist");
  expect(names()).toEqual(["Schedule Instagram post", "Schedule B", "Schedule C"]);
  expect(host.textContent).toContain("Up to three picks from this page that can be scheduled now.");
  expect(host.querySelector("img")).toBe(picture);
  // Whole on every width while comparing.
  expect(picture!.className).toBe("absolute inset-0 h-full w-full object-contain");
  expect(picks()[1].closest('[data-slot="card"]')!.textContent).toContain("Preview unavailable");
  for (const button of picks()) {
    const card = button.closest('[data-slot="card"]')!;
    // The record says nothing here, so the card gives no reason and makes none up.
    expect(card.textContent).not.toMatch(/Never|Last used|Around|Can be scheduled|Workspace rotation|Added|Auto-approve|Link…/);
  }
  await click("Swap B");
  expect(names()).toEqual(["Schedule Instagram post", "Schedule D", "Schedule C"]);
  expect(document.activeElement).toBe(picks()[1]);
  expect(host.textContent).toContain("No more alternatives on this page");
  await click("Dismiss D");
  expect(names()).toEqual(["Schedule Instagram post", "Schedule C"]);
  await press("Back to results");
  await press("Show shortlist");
  expect(names()).toEqual(["Schedule Instagram post", "Schedule C"]);
  await click("Dismiss C");
  await click("Dismiss Instagram post");
  expect(picks()).toHaveLength(0);
  expect(host.textContent).toContain("No picks left");
  await press("Reset");
  expect(names()).toEqual(["Schedule Instagram post", "Schedule B", "Schedule C"]);
  await press("Back to results");
  expect(host.querySelector("img")).toBe(picture);
  expect(loadLibraryPreview).toHaveBeenCalledTimes(1);
  expect(contextRead).not.toHaveBeenCalled();
  expect(refresh).not.toHaveBeenCalled();
});

it("starts each pick with one line about it, for the account that was checked", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-24T15:00:00Z") });
  try {
    const old = { ...item, provenance: { ...item.provenance!, original_at: "2024-12-26T09:00:00Z" } };
    const usable = {
      item: { ...answer, last_used_at: "2026-04-12T09:00:00Z" },
      B: { ...answer, last_used_at: "2026-11-20T09:00:00Z" },
      C: { ...answer, never_used: true },
    };
    await show("visible", [old, drive("B"), drive("C")], choices, usableOnly, { accounts, usable });
    const starts = () => [...host.querySelectorAll('[data-slot="card"]:not([hidden]) [data-slot="card-content"]')]
      .map((card) => card.firstElementChild!.textContent);
    // Among the results a card says what it is, and counts for the whole workspace.
    expect(starts()).toEqual(["Instagram post", "B", "C"]);
    expect(host.textContent).toContain("Workspace rotation · None recorded");
    await press("Show shortlist");
    expect(host.textContent).toContain("Shortlist for Second account");
    expect(starts()).toEqual(["Around this day, 2 years ago", "Last used here on Nov 20", "Never used here"]);
  } finally {
    vi.useRealTimers();
  }
});

it("ranks swaps against the retained picks and leaves the whole outgoing carousel out", async () => {
  const slide = (position: number): LibraryItem => ({
    ...item, id: `slide${position}`, source_id: "posts", media_kind: "video", mime_type: "video/mp4",
    provenance: { ...item.provenance!, slide: { post_ref: "post", position, count: 2 } },
  });
  const video = { ...drive("Video"), media_kind: "video", mime_type: "video/mp4" };
  const rows = [drive("A"), slide(1), slide(2), drive("B"), drive("C"), video];
  const usable = Object.fromEntries(rows.map(({ id }) => [id, answer]));
  await show("visible", rows, choices, usableOnly, { accounts, usable });
  await press("Show shortlist");
  expect(names()).toEqual(["Schedule A", "Schedule Instagram post, slide 1 of 2", "Schedule B"]);
  await click("Swap Instagram post");
  expect(names()).toEqual(["Schedule A", "Schedule Video", "Schedule B"]);
  // A refresh can remove the passed slide while its sibling stays eligible.
  const refreshed = rows.filter(({ id }) => id !== "slide1");
  await show("visible", refreshed, choices, usableOnly, {
    accounts, usable: Object.fromEntries(refreshed.map(({ id }) => [id, answer])),
  });
  await click("Swap Video");
  expect(names()).toEqual(["Schedule A", "Schedule C", "Schedule B"]);
  expect(host.textContent).toContain("No more alternatives on this page");
  expect(contextRead).not.toHaveBeenCalled();
});

it("keeps other picks usable after a failed preview and holds the view on a workspace change", async () => {
  const rows = [item, drive("B")];
  await show("visible", rows, choices, checking, { accounts, check: Promise.resolve({ item: answer, B: answer }) });
  await press("Show shortlist");
  vi.mocked(loadLibraryPreview).mockRejectedValueOnce(new Error("Missing"));
  await click("Show preview");
  expect(picks()[0].closest('[data-slot="card"]')!.textContent).toContain("Retry preview");
  await click("Dismiss Instagram post");
  expect(names()).toEqual(["Schedule B"]);
  select("B");
  await click("Dismiss B");
  expectHeld();
  expect(contextRead).not.toHaveBeenCalled();
});

it("withdraws picks while refreshing and never suggests an override, a missing item or another account's result", async () => {
  await show("visible", items, choices, checking, { accounts, check: Promise.resolve({ item: answer }) });
  await press("Show shortlist");
  const next = Promise.withResolvers<AccountCheck>();
  await show("visible", items, choices, checking, { accounts, check: next.promise });
  expect(picks()).toHaveLength(0);
  expect(host.textContent).toContain("Checking suggestions");
  expect(host.textContent).not.toContain("can be scheduled now");
  await act(async () => next.resolve({ item: asks }));
  expect(picks()).toHaveLength(0);
  await press("Back to results");
  expect(host.textContent).toContain("Schedule will ask first");
  await show("visible", items, choices, checking, { accounts, check: Promise.resolve({ item: answer }) });
  await press("Show shortlist");
  await show("visible", [drive("new")], choices, checking, { accounts, check: Promise.resolve({ new: answer }) });
  expect(picks()).toHaveLength(0);
  await change(host.querySelector<HTMLSelectElement>('select[name="account"]')!, first.id);
  expect(host.textContent).not.toContain("Shortlist for Second account");
  const other = { filters: { account: first.id }, cursor: "different" };
  await show("visible", items, choices, other, { accounts, check: Promise.resolve({ item: { ...answer, eligible: false, reason: "destination_not_allowed" } }) });
  expect(host.textContent).toContain("Shortlist for First account");
  expect(picks()).toHaveLength(0);
  expect(host.textContent).toContain("its source isn't used for this account");
});

it("never falls back to another account when the checked one goes away", async () => {
  await show("visible", items, choices, usableOnly, { accounts, usable: { item: answer } });
  await press("Show shortlist");
  contextRead.mockResolvedValueOnce(Response.json({ accounts: [first], workspaceTz: "UTC" }));
  await act(async () => picks()[0].click());
  const dialog = document.querySelector('[role="dialog"]')!;
  expect(dialog.textContent).toContain("This pick or its account");
  expect(dialog.querySelector("form")).toBeNull();
  expect(contextRead.mock.calls.map(([url]) => url)).toEqual(["/api/workspaces/A/library/schedule-context"]);
});

it("withdraws an open suggestion when a newer check says its source is off", async () => {
  await show("visible", items, choices, checking, { accounts, check: Promise.resolve({ item: answer }) });
  await press("Show shortlist");
  contextRead.mockResolvedValueOnce(Response.json({ accounts, workspaceTz: "UTC" }));
  await act(async () => picks()[0].click());
  expect(document.querySelector('[role="dialog"] form')).toBeTruthy();
  const off = { ...answer, eligible: false, reason: "source_off" };
  await show("visible", items, choices, checking, { accounts, check: Promise.resolve({ item: off }) });
  expect(document.querySelector('[role="dialog"] form')).toBeNull();
  expect(document.querySelector('[role="dialog"] [role="alert"]')).toBeTruthy();
  expect(contextRead).toHaveBeenCalledTimes(1);
});

async function openCheckedDialog(from: "shortlist" | "library") {
  await show("visible", items, choices, usableOnly, { accounts, usable: { item: answer } });
  if (from === "shortlist") await press("Show shortlist");
  contextRead.mockResolvedValueOnce(Response.json({ accounts, workspaceTz: "UTC" }))
    .mockResolvedValueOnce(Response.json({ days: [], current: false, partial: false }));
  await click("Schedule Instagram post");
  const dialog = document.querySelector('[role="dialog"]')!;
  await change(dialog.querySelector('input[type="datetime-local"]')!, "2027-03-09T18:00");
  return dialog;
}

const submissions = () => contextRead.mock.calls.filter(([, init]) => init?.method === "POST")
  .map(([, init]) => JSON.parse(String(init!.body)));

it("offers one Story only from a shortlist and retries an unanswered request with the same submission", async () => {
  const dialog = await openCheckedDialog("shortlist");
  expect(dialog.querySelector('label[for$="-repeat"]')).toBeNull();
  expect(dialog.textContent).toContain("Adds one extra Story.");
  contextRead.mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ outcome: "replayed" }));
  await press("Schedule");
  expect(dialog.textContent).toContain("couldn't confirm whether this Story was planned");
  expect(refresh).not.toHaveBeenCalled();
  expect(submissions()).toEqual([{
    ig_account_id: second.id, media_item_id: item.id, local_at: "2027-03-09T18:00", submission_id: expect.any(String),
  }]);
  await press("Schedule");
  expect(submissions()).toHaveLength(2);
  expect(submissions()[1]).toEqual(submissions()[0]);
  expect(dialog.textContent).toContain("One extra Story planned for Second account.");
  expect(dialog.querySelector('a[href*="/calendar"]')).toBeNull();
  await press("Done");
  expect(refresh).toHaveBeenCalledOnce();
});

it.each([
  ["recent", "it was posted on this account recently"],
  ["skip", "it was skipped recently"],
])("withdraws a shortlist pick after a new %s lock without offering a second write", async (lock, reason) => {
  const dialog = await openCheckedDialog("shortlist");
  const locked = { ...asks, in_the_way: [lock] };
  contextRead.mockResolvedValueOnce(Response.json({
    error: "locked", facts: { in_the_way: locked.in_the_way, overridable: true },
  }, { status: 409 }));
  await press("Schedule");
  expect(dialog.querySelector('[role="alert"]')?.textContent).toContain(reason);
  expect(dialog.textContent).not.toMatch(/anyway/i);
  expect(dialog.querySelector("form")).toBeNull();
  await press("Check Library again");
  expect(refresh).toHaveBeenCalledOnce();
  expect(picks()).toHaveLength(0);
  expect(host.textContent).toContain("Checking suggestions");
  await show("visible", items, choices, usableOnly, { accounts, usable: { item: locked } });
  expect(picks()).toHaveLength(0);
  expect(submissions()).toHaveLength(1);
  expect(submissions()[0]).not.toHaveProperty("override_locks");
});

it.each(["account", "item"])("withdraws a shortlist pick when the %s disappears after opening", async (missing) => {
  const dialog = await openCheckedDialog("shortlist");
  contextRead.mockResolvedValueOnce(Response.json({ error: "not_found", facts: { missing } }, { status: 404 }));
  await press("Schedule");
  expect(dialog.querySelector('[role="alert"]')?.textContent).toContain(`That ${missing} is no longer`);
  expect(dialog.querySelector("form")).toBeNull();
  await press("Check Library again");
  expect(refresh).toHaveBeenCalledOnce();
  expect(picks()).toHaveLength(0);
  expect(host.textContent).toContain("Checking suggestions");
  expect(submissions()).toHaveLength(1);
});

it("still lets an ordinary Library schedule repeat and asks separately to override a new lock", async () => {
  const dialog = await openCheckedDialog("library");
  await change(dialog.querySelectorAll("select")[1], "week");
  contextRead.mockResolvedValueOnce(Response.json({
    error: "locked", facts: { in_the_way: ["recent"], overridable: true },
  }, { status: 409 })).mockResolvedValueOnce(Response.json({ outcome: "executed" }));
  await press("Schedule");
  expect(submissions()).toHaveLength(1);
  expect(submissions()[0].repeat).toEqual({ unit: "week", every: 1, days: [2] });
  expect(submissions()[0]).not.toHaveProperty("override_locks");
  await press("Schedule anyway");
  expect(submissions()).toHaveLength(2);
  expect(submissions()[1]).toMatchObject({ repeat: submissions()[0].repeat, override_locks: true });
});

it("links a fresh pick to the exact Story on the submitted account and the workspace's day", async () => {
  const dialog = await openCheckedDialog("shortlist");
  const id = "33333333-3333-4333-8333-333333333333";
  contextRead.mockResolvedValueOnce(Response.json({
    outcome: "executed", intent_id: id, schedule_slot_at: "2027-03-09T18:00:00Z", tz: "UTC",
  }));
  await press("Schedule");
  expect(submissions()).toHaveLength(1);
  expect(submissions()[0].ig_account_id).toBe(second.id);
  expect(dialog.querySelector("a")?.getAttribute("href")).toBe(
    `/dashboard/media/calendar?day=2027-03-09&account=${second.id}&story=${id}`,
  );
});

it("keeps the day link without a receipt ID and waits for fresh answers on return", async () => {
  const rows = [item, drive("B")];
  await show("visible", rows, choices, usableOnly, { accounts, usable: { item: answer, B: answer } });
  await press("Show shortlist");
  contextRead.mockResolvedValueOnce(Response.json({ accounts, workspaceTz: "UTC" }))
    .mockResolvedValueOnce(Response.json({ days: [], current: false, partial: false }))
    .mockResolvedValueOnce(Response.json({ outcome: "executed", schedule_slot_at: "2027-03-09T18:00:00Z", tz: "UTC" }));
  await act(async () => picks()[0].click());
  expect(await plannedOnto()).toBe(second.id);
  expect(document.querySelector('[role="dialog"] a')?.getAttribute("href")).toBe("/dashboard/media/calendar?day=2027-03-09");
  await press("Done");
  expect(refresh).toHaveBeenCalledOnce();
  expect(picks()).toHaveLength(0);
  await show("visible", [rows[1]], choices, usableOnly, { accounts, usable: { B: answer } });
  expect(names()).toEqual(["Schedule B"]);
});

it("shows the checked week across midnight and a clock change, then links a conflict only after one explicit confirmation", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2027-03-01T12:00:00Z") });
  try {
    const zone = "America/New_York";
    const target = { ...second, tz: zone };
    const taken = "2027-03-15T03:30:00+00:00";
    const week = { current: false, partial: false, days: [
      { date: "2027-03-13", planned: [], repeats: [], slots: [{ at: "2027-03-13T14:00:00Z" }] },
      { date: "2027-03-14", planned: [{ at: taken, name: "existing.jpg" }],
        repeats: [{ at: "2027-03-14T14:00:00Z", name: "series.jpg" }], slots: [{ at: "2027-03-14T13:00:00Z" }] },
    ] };
    contextRead.mockResolvedValueOnce(Response.json({ accounts: [first, target], workspaceTz: "UTC" }))
      .mockResolvedValueOnce(Response.json(week))
      .mockResolvedValueOnce(Response.json({ error: "illegal_transition", facts: {
        existing: { state: "scheduled", origin: "planned", cancel_requested: false, schedule_slot_at: taken },
      } }, { status: 409 }));
    await show("visible", items, choices, usableOnly, { accounts: [first, target], usable: { item: answer } });
    await press("Show shortlist");
    await act(async () => picks()[0].click());
    const dialog = document.querySelector('[role="dialog"]')!;
    await change(dialog.querySelector('input[type="datetime-local"]')!, "2027-03-14T22:00");
    expect(contextRead.mock.calls.map(([url, init]) => [url, init?.method ?? "GET"])).toEqual([
      ["/api/workspaces/A/library/schedule-context", "GET"],
      [`/api/workspaces/A/library/schedule-week?account=${second.id}&from=2027-03-08&tz=America%2FNew_York`, "GET"],
    ]);
    expect(dialog.textContent).not.toContain("First account");
    expect(dialog.textContent).toContain("Adds one extra Story.");
    expect(dialog.textContent).toContain("Planned11:30 PM existing.jpg");
    expect(dialog.textContent).toContain("Repeats10:00 AM series.jpg");
    expect(dialog.textContent?.match(/Regular slots9:00 AM/g)).toHaveLength(2);
    await press("Schedule");
    expect(contextRead).toHaveBeenCalledTimes(3);
    const [url, init] = contextRead.mock.calls[2];
    expect([url, init?.method]).toEqual(["/api/workspaces/A/commands/schedule_item", "POST"]);
    expect(JSON.parse(String(init?.body))).toEqual({
      ig_account_id: second.id, media_item_id: item.id, local_at: "2027-03-14T22:00", submission_id: expect.any(String),
    });
    expect(dialog.textContent).toContain("already scheduled on that account");
    expect(dialog.querySelector("a")?.getAttribute("href")).toBe("/dashboard/media/calendar?day=2027-03-15");
    await press("Cancel");
    expect(refresh).toHaveBeenCalledOnce();
    expect(picks()).toHaveLength(0);
  } finally {
    vi.useRealTimers();
  }
});

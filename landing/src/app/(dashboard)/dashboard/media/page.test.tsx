import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";


const { workspaceFetch, requestHeaders } = vi.hoisted(() => ({ workspaceFetch: vi.fn(), requestHeaders: vi.fn() }));
vi.mock("next/headers", () => ({ headers: requestHeaders }));
vi.mock("next/navigation", () => ({ redirect: (path: string) => { throw new Error(path); } }));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: async () => ({ workspaceId: "fixture-workspace", context: { workspaceId: "fixture-workspace" } }) }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));

import { LibraryHeader } from "@/components/dashboard/page-headers";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import LibraryPage from "./page";
import MediaLayout from "./layout";
import MediaLoading from "./loading";

async function scopedLibrary(props: Parameters<typeof LibraryPage>[0]) {
  const scoped = await LibraryPage(props);
  expect(scoped.type).toBe(WorkspacePageScope);
  expect(scoped.props.scope.workspaceId).toBe("fixture-workspace");
  return scoped.props.children;
}

async function renderLibrary(props: Parameters<typeof LibraryPage>[0]) {
  const content = await scopedLibrary(props);
  const [header, view] = content.props.children;
  expect(header.type).toBe(LibraryHeader);
  return view;
}

const options = { sources: [], categories: [], sources_truncated: false, categories_truncated: false };
const ready = { items: [], workspace_tz: "America/New_York", first: "first", next: null, as_of: "2000-01-01T00:00:00Z" };

beforeEach(() => {
  requestHeaders.mockResolvedValue(new Headers({ cookie: "storydump_workspace=fixture-workspace" }));
  workspaceFetch.mockReset();
  workspaceFetch.mockImplementation(async (path) => ({ ok: true, data: path === "library/options" ? options : ready }));
});

describe("Library server page", () => {
  it("asks only for the selected page and the small picker reads", async () => {
    const view = await renderLibrary({ searchParams: Promise.resolve({
      provider: "instagram_past_posts", category: "Beach & dunes", date: "original", from: "2026-04-18",
      to: "2026-04-19", cursor: "some-page",
    }) });
    expect(workspaceFetch.mock.calls.map(([path, workspace]) => [path, workspace])).toEqual([
      ["library?provider=instagram_past_posts&category=Beach+%26+dunes&date=original&from=2026-04-18&to=2026-04-19&cursor=some-page", "fixture-workspace"],
      ["library/options", "fixture-workspace"],
      ["accounts", "fixture-workspace"],
    ]);
    expect(view.props.query.cursor).toBe("some-page");
    expect(view.props.page.data).toBe(ready);
  });

  it("keeps matches when the picker reads fail", async () => {
    workspaceFetch.mockResolvedValue({ ok: false, status: 503 }).mockResolvedValueOnce({ ok: true, data: ready });
    const view = await renderLibrary({ searchParams: Promise.resolve({}) });
    expect(view.props.page.data).toBe(ready);
    expect(view.props.options).toBeNull();
    expect(view.props.accounts).toBeNull();
  });

  it("keeps a failed library distinct from an empty page", async () => {
    workspaceFetch.mockResolvedValueOnce({ ok: false, status: 404, error: "http_404" });
    const view = await renderLibrary({ searchParams: Promise.resolve({}) });
    expect(view.props.page).toMatchObject({ ok: false, status: 404 });
    expect(view.props.options).toBe(options);
  });

  it("retains filters on a malformed visit without making an unfiltered page read", async () => {
    const view = await renderLibrary({ searchParams: Promise.resolve({ cursor: ["a", "b"], category: "Sand" }) });
    expect(workspaceFetch.mock.calls.map(([path]) => path)).toEqual(["library/options", "accounts"]);
    expect(view.props.query).toEqual({ error: "cursor", filters: { category: "Sand" } });
  });
});

it("requires explicit workspace choice before reading when cookies are duplicated", async () => {
  requestHeaders.mockResolvedValue(new Headers({ cookie: "storydump_workspace=fixture-workspace; storydump_workspace=other" }));
  await expect(renderLibrary({ searchParams: Promise.resolve({}) })).rejects.toThrow("/workspaces");
  expect(workspaceFetch).not.toHaveBeenCalled();
});

it("keeps the same Library mount when a refreshed page now names its original cutoff", async () => {
  const first = await renderLibrary({ searchParams: Promise.resolve({}) });
  const revisit = await renderLibrary({ searchParams: Promise.resolve({ cursor: ready.first }) });
  expect(first.key).toBe(revisit.key);
});

it("limits the optional pickers separately so they cannot stall usable matches", async () => {
  const timers = new Map<AbortSignal, number>();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    const { signal } = new AbortController();
    timers.set(signal, ms);
    return signal;
  });
  try {
    await renderLibrary({ searchParams: Promise.resolve({}) });
    const [matches, ...pickers] = workspaceFetch.mock.calls.map(([, , { signal }]) => timers.get(signal));
    expect(matches).toBe(1500);
    expect(pickers).toEqual([350, 350]);
  } finally {
    timeout.mockRestore();
  }
});

const source = { id: "source", label: "Archive", provider: "gdrive", status: "connected" };
it.each([
  null,
  { ...options, categories: [null] },
  { ...options, sources: [null] },
  { ...options, sources: [{ ...source, status: "unexpected" }] },
  { ...options, sources: [{ ...source, provider: "other" }] },
  { ...options, sources_truncated: null },
  { ...options, categories_truncated: "no" },
])("retains filters without relying on malformed options %j", async (data) => {
  workspaceFetch.mockResolvedValueOnce({ ok: true, data: ready }).mockResolvedValueOnce({ ok: true, data });
  const view = await renderLibrary({ searchParams: Promise.resolve({ category: "Spring" }) });
  expect(view.props.query.filters.category).toBe("Spring");
  expect(view.props.page.data).toBe(ready);
  expect(view.props.options).toBeNull();
});

describe("the account check", () => {
  const account = "11111111-1111-4111-8111-111111111111";
  const matches = { ...ready, items: [{ id: "first" }, { id: "second" }] };
  const listed = { id: account, state: "active", display_name: "Fixture", handle: null, tz: null };
  const answer = { eligible: true, reason: null, in_the_way: [], overridable: false };

  function reads(library: unknown, check: unknown = { ok: false, status: 503 }) {
    workspaceFetch.mockImplementation(async (path: string) => path.startsWith("library/eligibility?") ? check
      : path === "library/options" ? { ok: true, data: options }
      : path === "accounts" ? { ok: true, data: { accounts: [{ ...listed, provider_account_ref: "private" }] } }
      : library);
  }

  it("asks about the page's items, leaves the search as it was and does not wait for the answer", async () => {
    const check = Promise.withResolvers<unknown>();
    reads({ ok: true, data: matches }, check.promise);
    const view = await renderLibrary({ searchParams: Promise.resolve({ kind: "image", account }) });
    expect(workspaceFetch.mock.calls.map(([path]) => path)).toEqual([
      "library?kind=image", "library/options", "accounts",
      `library/eligibility?account=${account}&item=first&item=second`,
    ]);
    expect(view.props.page.data).toBe(matches);
    expect(view.props.accounts).toEqual([listed]);
    check.resolve({ ok: true, data: { items: [{ id: "first", ...answer }, { id: "second", ...answer }] } });
    expect(await view.props.check).toEqual({ first: answer, second: answer });
  });

  it.each([
    ["no account is chosen", {}, { ok: true, data: matches }],
    ["the page is empty", { account }, { ok: true, data: ready }],
    ["the page could not be read", { account }, { ok: false, status: 503, error: "http_503" }],
  ])("is not asked when %s", async (_, params, library) => {
    reads(library);
    const view = await renderLibrary({ searchParams: Promise.resolve(params) });
    expect(view.props.check).toBeNull();
    expect(workspaceFetch).toHaveBeenCalledTimes(3);
  });
});

describe("showing only what the chosen account can use", () => {
  const account = "11111111-1111-4111-8111-111111111111";
  const answer = { eligible: true, reason: null, in_the_way: [], overridable: false };
  const asks = { eligible: false, reason: "locked", in_the_way: ["recent"], overridable: true };
  const items = [{ id: "first" }, { id: "second" }];

  function reads(library: unknown) {
    workspaceFetch.mockImplementation(async (path: string) => path === "library/options" ? { ok: true, data: options }
      : path === "accounts" ? { ok: true, data: { accounts: [] } } : library);
    return renderLibrary({ searchParams: Promise.resolve({ kind: "image", account, show: "usable" }) });
  }

  it("takes the items and their answers from the one read", async () => {
    const page = { ...ready, items, eligibility: [{ id: "first", ...answer }, { id: "second", ...asks }] };
    const view = await reads({ ok: true, data: page });
    expect(workspaceFetch.mock.calls.map(([path]) => path)).toEqual([
      `library?kind=image&usable_on=${account}`, "library/options", "accounts",
    ]);
    expect(view.props.page.data).toBe(page);
    expect(view.props.usable).toEqual({ first: answer, second: asks });
    expect(view.props.check).toBeNull();
  });

  it.each([
    ["the API answered every item, as one from before the filter does", undefined],
    ["an item came without its answer", [{ id: "first", ...answer }]],
    ["an item came that the account can't use", [{ id: "first", ...answer }, { ...asks, id: "second", overridable: false }]],
    ["the answers can't be read", [{ id: "first", ...answer }, { id: "second", eligible: "yes" }]],
  ])("lists nothing when %s", async (_, eligibility) => {
    const view = await reads({ ok: true, data: { ...ready, items, eligibility } });
    expect(view.props.page.ok).toBe(false);
    expect(view.props.usable).toBeNull();
  });

  it("lists nothing when the read runs out of time, and does not ask again without the filter", async () => {
    const late = { ok: false, status: 503, error: "library_read_timeout" };
    const view = await reads(late);
    expect(view.props.page).toBe(late);
    expect(view.props.usable).toBeNull();
    expect(workspaceFetch).toHaveBeenCalledTimes(3);
    expect(workspaceFetch.mock.calls[0][2].errorDetails).toContain("library_read_timeout");
  });

  it("says the same when the page's own limit cuts the read off", async () => {
    const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => ms === 1500 ? AbortSignal.abort() : new AbortController().signal);
    try {
      const view = await reads({ ok: false, status: 503, error: "target_router_unreachable" });
      expect(view.props.page).toEqual({ ok: false, status: 503, error: "library_read_timeout" });
    } finally {
      timeout.mockRestore();
    }
  });
});

describe("Library page identity", () => {
  function expectHeading(tree: ReactNode) {
    const html = renderToStaticMarkup(<MediaLayout>{tree}</MediaLayout>);
    expect(html.match(/<h1\b/g) ?? []).toHaveLength(1);
    expect(html).toMatch(/<h1[^>]*>Library<\/h1>/);
    expect(html.match(/<title>[^<]*<\/title>/g)).toEqual(["<title>Library</title>"]);
    expect(html).not.toContain('aria-label="Media tabs"');
  }

  it("renders its heading on the route and its loading state, with one document title", async () => {
    expectHeading(await scopedLibrary({ searchParams: Promise.resolve({}) }));
    expectHeading(<MediaLoading />);
  });

  it("keeps its heading when the matches read fails", async () => {
    workspaceFetch.mockResolvedValueOnce({ ok: false, status: 503, error: "http_503" });
    expectHeading(await scopedLibrary({ searchParams: Promise.resolve({}) }));
  });
});

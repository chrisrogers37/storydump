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
  it("asks only for the selected page and the small options read", async () => {
    const view = await renderLibrary({ searchParams: Promise.resolve({
      provider: "instagram_past_posts", category: "Beach & dunes", date: "original", from: "2026-04-18",
      to: "2026-04-19", cursor: "some-page",
    }) });
    expect(workspaceFetch.mock.calls.map(([path, workspace]) => [path, workspace])).toEqual([
      ["library?provider=instagram_past_posts&category=Beach+%26+dunes&date=original&from=2026-04-18&to=2026-04-19&cursor=some-page", "fixture-workspace"],
      ["library/options", "fixture-workspace"],
    ]);
    expect(view.props.query.cursor).toBe("some-page");
    expect(view.props.page.data).toBe(ready);
  });

  it("keeps matches when options fail", async () => {
    workspaceFetch.mockResolvedValueOnce({ ok: true, data: ready }).mockResolvedValueOnce({ ok: false, status: 503 });
    const view = await renderLibrary({ searchParams: Promise.resolve({}) });
    expect(view.props.page.data).toBe(ready);
    expect(view.props.options).toBeNull();
  });

  it("keeps a failed library distinct from an empty page", async () => {
    workspaceFetch.mockResolvedValueOnce({ ok: false, status: 404, error: "http_404" });
    const view = await renderLibrary({ searchParams: Promise.resolve({}) });
    expect(view.props.page).toMatchObject({ ok: false, status: 404 });
    expect(view.props.options).toBe(options);
  });

  it("retains filters on a malformed visit without making an unfiltered page read", async () => {
    const view = await renderLibrary({ searchParams: Promise.resolve({ cursor: ["a", "b"], category: "Sand" }) });
    expect(workspaceFetch).toHaveBeenCalledTimes(1);
    expect(workspaceFetch.mock.calls[0][0]).toBe("library/options");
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

it("limits the optional picker separately so it cannot stall usable matches", async () => {
  const timers = new Map<AbortSignal, number>();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    const { signal } = new AbortController();
    timers.set(signal, ms);
    return signal;
  });
  try {
    await renderLibrary({ searchParams: Promise.resolve({}) });
    const [matches, options] = workspaceFetch.mock.calls.map(([, , { signal }]) => timers.get(signal));
    expect(matches).toBe(1500);
    expect(options).toBeLessThanOrEqual(400);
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

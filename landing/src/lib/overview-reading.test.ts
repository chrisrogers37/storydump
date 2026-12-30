import { afterEach, describe, expect, it, vi } from "vitest";
import { askProgress, readingNews, sourceProgress, sourcesBeingRead, whatIsHeard, type Reading } from "./overview-reading";
import { parseReadiness } from "./readiness";
import { parseSourceMix } from "./source-mix";

const NOW = new Date("2026-12-25T12:00:00Z");
const POSTS = "posts-a";

/** A converted mix with one account and its past posts, being indexed. */
function mix({ view = {}, account = {}, row = {} }: {
  view?: Record<string, unknown>; account?: Record<string, unknown>; row?: Record<string, unknown>;
} = {}) {
  return {
    protocol_version: 2, revision: 1, mode: "equal", supported_actions: [], past_posts_available: true,
    rows: [{
      source_id: POSTS, provider: "instagram_past_posts", state: "active", name: "x", enabled: true,
      ratio: "1", target_share: "1", ...row,
    }],
    destinations: [{
      account_id: "a", handle: "northside", state: "indexing", tone: "progress", candidates: 0,
      sources: [{ source_id: POSTS, assignable: true, indexing: true, oldest_observed_at: "2026-11-01T00:00:00Z", ...view }],
      ...account,
    }],
    guidance: { active: 1, ready: 0, intentional: null, incomplete: [] },
  };
}
const rows = (days: number | null) => [{ id: POSTS, policy: days === null ? null : { effective: { minimum_age_days: days } } }];
const watched = (data: unknown, days: number | null = 90) =>
  sourcesBeingRead(parseSourceMix(data), parseReadiness(data), rows(days), NOW);

describe("which sources Overview watches", () => {
  it("takes past posts that are being indexed, with the age a first match needs", () => {
    expect(watched(mix())).toEqual([
      { sourceId: POSTS, accountId: "a", oldest: "2026-11-01T00:00:00Z", matchFrom: "2026-09-26T12:00:00.000Z" },
    ]);
  });

  it("needs no age once there is a match, and takes any post when the age is not known", () => {
    expect(watched(mix({ account: { state: "ready", candidates: 3 } }))[0].matchFrom).toBeNull();
    expect(watched(mix(), null)[0].matchFrom).toBe(NOW.toISOString());
  });

  it.each([
    ["is read to the end", { view: { indexing: false } }],
    ["is stalled, and runs again much later", { view: { stalled: true } }],
    ["needs reconnecting", { view: { needs_reconnect: true } }],
    ["serves another account", { view: { assignable: false } }],
    ["is Off", { row: { enabled: false, ratio: "0", target_share: "0" } }],
    ["is a Drive folder", { row: { provider: "gdrive" } }],
  ])("leaves out a source that %s", (_, change) => {
    expect(watched(mix(change))).toEqual([]);
  });

  it("watches nothing in a mix it cannot read, or an older one", () => {
    expect(watched({ rows: [] })).toEqual([]);
  });
});

describe("when the page is worth reading again", () => {
  const source: Reading = { sourceId: POSTS, accountId: "a", oldest: null, matchFrom: "2026-09-26T12:00:00Z" };
  const news = (coverage: string | null, oldest: string | null, of: Partial<Reading> = {}) =>
    readingNews([{ ...source, ...of }], [{ id: POSTS, coverage, oldest }]);

  it.each(["complete", "partial", "stalled", "needs_reconnect", "off"])("when indexing ended as %s", (coverage) => {
    expect(news(coverage, "2026-11-01T00:00:00Z")).toBe("ended");
  });

  it("for a first match once the oldest post is old enough to be one, and not before", () => {
    expect(news("indexing", "2026-09-26T12:00:01Z")).toBeNull();
    expect(news("indexing", "2026-09-26T12:00:00Z")).toBe("match");
    expect(news("indexing", null)).toBeNull();
  });

  it("not for an older post alone, when the account has a match", () => {
    expect(news("indexing", "2020-01-01T00:00:00Z", { matchFrom: null })).toBeNull();
  });

  it("not for an answer that says nothing of the source", () => {
    expect(news(null, "2020-01-01T00:00:00Z")).toBeNull();
    expect(readingNews([source], [{ id: "other", coverage: "complete", oldest: null }])).toBeNull();
  });
});

it("reads the past-posts sources of the Library's list, and three facts of each", () => {
  expect(sourceProgress({ sources: [
    { id: POSTS, label: "Northside", provider: "instagram_past_posts", status: "connected", handle: "northside", coverage: "indexing", oldest_observed_at: "2026-11-01T00:00:00Z" },
    { id: "folder", label: "Drive", provider: "gdrive", status: "connected", coverage: "complete" },
    { id: "new", label: "New", provider: "instagram_past_posts", status: "connected", coverage: null, oldest_observed_at: "never" },
  ] })).toEqual([
    { id: POSTS, coverage: "indexing", oldest: "2026-11-01T00:00:00Z" },
    { id: "new", coverage: null, oldest: null },
  ]);
  expect(sourceProgress({})).toBeNull();
  expect(sourceProgress(undefined)).toBeNull();
});

it("says an account's news in its readiness's own words, under a key that turns when indexing ends", () => {
  const readiness = parseReadiness(mix({ account: { state: "ready", candidates: 2, partial_coverage: true } }));
  const [reading] = watched(mix());
  const heard = whatIsHeard(readiness, [reading]);
  expect(heard.a.text).toBe("2 matching posts. Media is checked when used. Not every past post is indexed yet.");
  expect(heard.a.key).not.toBe(whatIsHeard(readiness, []).a.key);
  expect(whatIsHeard(null, [])).toEqual({});
});

it("puts the account's name in front where there are several, unless the words have it", () => {
  const data = mix({ account: { state: "ready", candidates: 2 } });
  const one = data.destinations[0];
  const { a, b, c } = whatIsHeard(parseReadiness({ ...data, destinations: [
    one, { ...one, account_id: "b", handle: null, display_name: "Southside" }, { ...one, account_id: "c", handle: "eastside", state: "indexing", candidates: 0 },
  ] }), []);
  expect(a.text).toMatch(/^@northside: 2 matching posts\./);
  expect(b.text).toMatch(/^Southside: 2 matching posts\./);
  expect(c.text).toMatch(/^Indexing @eastside's past posts\./);
});

describe("the question", () => {
  const fetched = vi.fn<typeof fetch>();
  afterEach(() => vi.unstubAllGlobals());
  const ask = () => {
    vi.stubGlobal("fetch", fetched);
    return askProgress("ws 1", new AbortController().signal);
  };

  it("goes to this tier's own route, past every cache", async () => {
    fetched.mockResolvedValueOnce(Response.json({ sources: [{ id: POSTS, coverage: "indexing", oldest: null }] }));
    expect(await ask()).toEqual([{ id: POSTS, coverage: "indexing", oldest: null }]);
    expect(fetched.mock.lastCall![0]).toBe("/api/workspaces/ws%201/library/reading");
    expect(fetched.mock.lastCall![1]).toMatchObject({ cache: "no-store", redirect: "error" });
  });

  it.each([
    ["a refusal", () => Response.json({ error: "workspace_changed" }, { status: 409 })],
    ["something else", () => Response.json({})],
  ])("has no answer in %s", async (_, response) => {
    fetched.mockResolvedValueOnce(response());
    expect(await ask()).toBeNull();
  });

  it("has no answer without a connection", async () => {
    fetched.mockRejectedValueOnce(new Error("offline"));
    expect(await ask()).toBeNull();
  });
});

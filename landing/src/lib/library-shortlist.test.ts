import { expect, it } from "vitest";
import type { LibraryItem } from "./dashboard-payloads";
import { pickDetail, shortlist, shortlistGroup } from "./library-shortlist";

const photo = (id: string, changes: Partial<LibraryItem> = {}): LibraryItem => ({
  id, source_id: "folder", file_name: id, media_kind: "image", mime_type: "image/jpeg",
  file_size: 2000, category: "Travel", has_thumbnail: true, thumbnail_version: "v1",
  link_url: null, auto_approve: false, state: "available", times_posted: 0, created_at: "2027-01-05T00:00:00Z",
  ...changes,
});
const yes = { eligible: true, reason: null, in_the_way: [], overridable: false };
const checked = (items: LibraryItem[]) => Object.fromEntries(items.map(({ id }) => [id, yes]));

it("mixes sources, kinds and categories, breaking ties by workspace rotation and then page order", () => {
  const rows = [
    photo("used", { times_posted: 2 }), photo("first"), photo("same"),
    photo("film", { source_id: "films", media_kind: "video", times_posted: 3 }),
    photo("art", { category: "Art" }),
  ];
  const order = rows.map(({ id }) => id);
  const result = shortlist(rows, checked(rows));
  expect(result).toEqual({ picks: ["first", "film", "art"], spare: "same" });
  expect(shortlist(rows, checked(rows))).toEqual(result);
  expect(rows.map(({ id }) => id)).toEqual(order);
});

it("takes only unqualified yes answers for this page, even when the filtered page includes overrides", () => {
  const rows = ["gone", "asked", "missing", "ready", "unclear"].map((id) => photo(id));
  const answers = {
    gone: { ...yes, eligible: false, reason: "not_found" },
    asked: { eligible: false, reason: "locked", in_the_way: ["recent"], overridable: true },
    ready: yes, unclear: { ...yes, in_the_way: ["reject"] }, elsewhere: yes,
  };
  expect(shortlist(rows, answers)).toEqual({ picks: ["ready"], spare: null });
  for (const unavailable of [null, "pending", "account", "unread"] as const) {
    expect(shortlist(rows, unavailable).picks).toEqual([]);
  }
});

it("uses at most one slide per source and parent even when the count is unknown or a pick is swapped", () => {
  const slide = (position: number, source_id: string) => photo(source_id + position, {
    source_id, provenance: {
      provider: "instagram_past_posts", origin_handle: null, original_at: null,
      slide: { post_ref: "same", position, count: null },
    },
  });
  const rows = [slide(1, "a"), slide(2, "a"), slide(1, "b"), photo("c"), photo("d")];
  expect(shortlist(rows, checked(rows))).toEqual({ picks: ["a1", "b1", "c"], spare: "d" });
  expect(shortlist(rows, checked(rows), { picks: ["d", "b1", "c"], passedGroups: [shortlistGroup(rows[0])] }))
    .toEqual({ picks: ["d", "b1", "c"], spare: null });
  expect(shortlist(rows, { ...checked(rows), a1: { ...yes, eligible: false, reason: "live_intent" } }).picks)
    .toEqual(["a2", "b1", "c"]);
});

it("preserves the person's remaining picks but never carries missing or newly blocked items forward", () => {
  const rows = [photo("b"), photo("c", { has_thumbnail: false }), photo("d"), photo("e")];
  const edits = { picks: ["a", "b", "c"], passedGroups: ["d"] };
  const changed = { ...checked(rows), b: { ...yes, eligible: false, reason: "source_off" } };
  expect(shortlist(rows, changed, edits)).toEqual({ picks: ["c"], spare: "e" });
  expect(shortlist(rows, changed, { ...edits, picks: [] }).picks).toEqual([]);
});

it("describes only distinctions still present in the visible picks", () => {
  const a = photo("a"), b = photo("b", { media_kind: "video" });
  const c = photo("c", { category: "Art" });
  expect(pickDetail(a, [a, b, c])).toBeNull();
  expect(pickDetail(b, [a, b, c])).toBe("The only video in these picks.");
  expect(pickDetail(c, [a, b, c])).toBe("The only pick in this category.");
  expect(pickDetail(c, [c])).toBeNull();
  expect(pickDetail(a, [a, photo("d", { source_id: null, category: null })])).toBeNull();
});

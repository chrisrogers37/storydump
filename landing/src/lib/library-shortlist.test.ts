import { describe, expect, it } from "vitest";
import type { LibraryItem } from "./dashboard-payloads";
import { pickDetail, pickReason, shortlist, shortlistGroup } from "./library-shortlist";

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
  expect(pickDetail(b, [a, b, c])).toBe("The only video in these picks");
  expect(pickDetail(c, [a, b, c])).toBe("The only pick in this category");
  expect(pickDetail(c, [c])).toBeNull();
  expect(pickDetail(a, [a, photo("d", { source_id: null, category: null })])).toBeNull();
});

describe("the one line about a pick", () => {
  const post = (original_at: string | null) => photo("post", {
    provenance: { provider: "instagram_past_posts", origin_handle: "example", original_at },
  });
  const why = (item: LibraryItem, use = {}, today = "2026-12-24T15:00:00Z", tz = "UTC") =>
    pickReason(item, [item], { ...yes, ...use }, tz, new Date(today));
  const twoYearsAgo = post("2024-12-26T09:00:00Z");

  it.each([
    ["a recent Story here, as the warning", twoYearsAgo, { last_used_at: "2026-11-20T09:00:00+00:00" }, "Last used here on Nov 20"],
    ["its day coming round, before an older Story", twoYearsAgo, { last_used_at: "2026-04-12T09:00:00+00:00" }, "Around this day, 2 years ago"],
    ["its day coming round, before never", twoYearsAgo, { never_used: true }, "Around this day, 2 years ago"],
    ["its last Story here", photo("a"), { last_used_at: "2026-04-12T09:00:00.123456+00:00" }, "Last used here on Apr 12"],
    ["another year's Story with its year", photo("a"), { last_used_at: "2025-04-12T09:00:00+00:00" }, "Last used here on Apr 12, 2025"],
    ["that it was never used here", photo("a"), { never_used: true }, "Never used here"],
    ["of an old post only what Storydump knows: it went up on this very account", post("2025-06-14T12:00:00Z"), { never_used: true }, "Not used by Storydump yet"],
  ])("says %s", (_, item, use, reason) => {
    expect(why(item, use)).toBe(reason);
  });

  it("calls a Story recent for 90 days", () => {
    const today = "2026-12-24T09:00:00Z";
    expect(why(twoYearsAgo, { last_used_at: "2026-09-25T09:00:00+00:00" }, today)).toBe("Last used here on Sep 25");
    expect(why(twoYearsAgo, { last_used_at: "2026-09-25T08:59:59+00:00" }, today)).toBe("Around this day, 2 years ago");
  });

  it.each([
    ["2025-12-21T00:00:00Z", "Around this day, a year ago"],
    ["2025-12-27T23:59:59Z", "Around this day, a year ago"],
    ["2019-12-24T12:00:00Z", "Around this day, 7 years ago"],
    ["2025-12-20T23:59:59Z", null],
    ["2025-12-28T00:00:00Z", null],
    ["2025-06-24T12:00:00Z", null],
    ["2026-12-23T12:00:00Z", null],
    ["not a time", null],
    [null, null],
  ])("knows whether the day of a post from %s comes round", (original_at, reason) => {
    expect(why(post(original_at))).toBe(reason);
  });

  it("finds the day across New Year, and a leap day in a year without one", () => {
    expect(why(post("2024-12-31T12:00:00Z"), {}, "2027-01-02T12:00:00Z")).toBe("Around this day, 2 years ago");
    expect(why(post("2025-01-01T12:00:00Z"), {}, "2026-12-30T12:00:00Z")).toBe("Around this day, 2 years ago");
    expect(why(post("2024-02-29T12:00:00Z"), {}, "2027-02-27T12:00:00Z")).toBe("Around this day, 3 years ago");
  });

  it("reads every day on the workspace's clock", () => {
    // Still December 27 and April 11 in New York.
    expect(why(post("2025-12-28T02:00:00Z"), {}, undefined, "America/New_York")).toBe("Around this day, a year ago");
    expect(why(photo("a"), { last_used_at: "2026-04-12T02:00:00+00:00" }, undefined, "America/New_York"))
      .toBe("Last used here on Apr 11");
  });

  it("never takes the day a file was imported for the day it was made", () => {
    expect(why(photo("a", { created_at: "2025-12-24T12:00:00Z" }))).toBeNull();
  });

  it("falls back to what sets a pick apart, and to nothing where the record can't say", () => {
    const film = photo("film", { media_kind: "video" }), a = photo("a");
    const now = new Date("2026-12-24T15:00:00Z");
    expect(pickReason(film, [film, a, photo("b")], yes, "UTC", now)).toBe("The only video in these picks");
    expect(pickReason(film, [film, a], { ...yes, never_used: true }, "UTC", now)).toBe("Never used here");
    expect(pickReason(a, [film, a, photo("b")], { ...yes, never_used: false }, "UTC", now)).toBeNull();
    expect(pickReason(a, [a], undefined, "UTC", now)).toBeNull();
  });
});

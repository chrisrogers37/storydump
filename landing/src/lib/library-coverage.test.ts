import { expect, it } from "vitest";
import type { LibraryOptions, LibrarySource } from "./dashboard-payloads";
import { libraryCoverage } from "./library-coverage";
import { readinessDetail, type ReadinessDestination } from "./readiness";

const photos: LibrarySource = { id: "photos", label: "Photos", provider: "gdrive", status: "connected", coverage: "complete" };
const posts: LibrarySource = {
  id: "posts", label: "Example studio", provider: "instagram_past_posts", status: "connected",
  handle: "example", display_name: "Example studio", coverage: "complete", oldest_observed_at: null,
};
const read = (...sources: LibrarySource[]): LibraryOptions =>
  ({ sources, categories: [], sources_truncated: false, categories_truncated: false });

it.each([
  ["needs_reconnect", "@example's Instagram access needs reconnecting."],
  ["off", "@example's past posts are Off, so nothing new is indexed."],
  ["indexing", "Indexing @example's past posts. Matching posts appear as indexing continues."],
  ["partial", "Past-post coverage is partial for @example."],
])("says why past posts that read %s are not all there, and how far back they go", (coverage, sentence) => {
  expect(libraryCoverage(read({ ...posts, coverage }), {})).toEqual({ summary: null, lines: [sentence] });
  const some = { ...posts, coverage, oldest_observed_at: "2021-03-03T12:00:00+00:00" };
  expect(libraryCoverage(read(some), {}).lines).toEqual([`${sentence} Oldest post indexed so far: March 3, 2021.`]);
});

it("says of a stalled scan what Overview says", () => {
  const overview = readinessDetail({ handle: "example", state: "stalled", leadingExclusion: null } as ReadinessDestination);
  expect(overview).toMatch(/@example.* stalled/);
  expect(libraryCoverage(read({ ...posts, coverage: "stalled" }), {}).lines).toEqual([overview]);
});

it.each([
  ["not_synced", "Photos: No sync has completed yet."],
  ["error", "Photos: Stopped syncing."],
  ["paused", "Photos: Paused."],
  ["partial", "Photos: The last sync skipped part of this folder."],
])("says why a folder that reads %s is not all there", (coverage, sentence) => {
  expect(libraryCoverage(read({ ...photos, coverage }), {})).toEqual({ summary: null, lines: [sentence] });
});

it.each([
  [{}, "Every source was fully indexed when last checked"],
  [{ provider: "gdrive" }, "Every Drive source was fully indexed when last checked"],
  [{ provider: "instagram_past_posts" }, "Every Instagram source was fully indexed when last checked"],
  [{ source: "photos" }, "This source was fully indexed when last checked"],
])("says when every source the filter %j leaves has been read", (filters, summary) => {
  expect(libraryCoverage(read(posts, photos), filters)).toEqual({ summary, lines: [] });
});

it("leaves out what the filter leaves out", () => {
  const options = read({ ...posts, coverage: "off" }, photos);
  expect(libraryCoverage(options, { source: "photos" }).lines).toEqual([]);
  expect(libraryCoverage(options, { provider: "gdrive" }).lines).toEqual([]);
  expect(libraryCoverage(options, { source: "posts" }).lines).toHaveLength(1);
  expect(libraryCoverage(options, {}).lines).toHaveLength(1);
  // A listed source speaks for itself, however many the picker leaves out.
  expect(libraryCoverage({ ...options, sources_truncated: true }, { source: "posts" }))
    .toEqual(libraryCoverage(options, { source: "posts" }));
});

it.each([
  ["the read was late or failed", null, {}],
  ["the picker is cut short", { ...read(photos), sources_truncated: true }, {}],
  ["the API does not say it yet", read({ ...photos, coverage: undefined }), {}],
  ["the API does not know it", read(posts, { ...photos, coverage: null }), {}],
  ["the API says something this page has no words for", read(photos, { ...posts, coverage: "other" }), {}],
  ["the chosen source is not in the picker", read(photos), { source: "gone" }],
])("claims nothing when %s", (_, options, filters) => {
  expect(libraryCoverage(options, filters)).toEqual({ summary: "Coverage unknown", lines: [] });
});

it("still names the sources it knows of when it does not know them all", () => {
  const options = read({ ...photos, coverage: "error" }, { ...posts, coverage: null });
  expect(libraryCoverage(options, {})).toEqual({ summary: "Coverage unknown", lines: ["Photos: Stopped syncing."] });
});

it("says nothing when no source is connected", () => {
  expect(libraryCoverage(read(), {})).toEqual({ summary: null, lines: [] });
  expect(libraryCoverage(read(photos), { provider: "instagram_past_posts" })).toEqual({ summary: null, lines: [] });
});

it("names three sources, those with trouble first, and counts the rest", () => {
  const instagram = (handle: string, coverage: string) => ({ ...posts, id: handle, handle, coverage });
  const lost = { ...photos, coverage: "error" };
  const five = [instagram("a", "off"), instagram("b", "indexing"), lost, instagram("c", "stalled"), instagram("d", "needs_reconnect")];
  const named = ["@d's Instagram access needs reconnecting.", expect.stringMatching(/@c.* stalled/), "Photos: Stopped syncing."];
  expect(libraryCoverage(read(...five), {}).lines).toEqual([...named, "2 more sources may not be fully indexed."]);
  expect(libraryCoverage(read(...five.slice(1), posts), {}).lines).toEqual([...named, "1 more source may not be fully indexed."]);
});

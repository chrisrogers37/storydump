// @vitest-environment jsdom

/** A photo of the Library, opened from its card. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createLibraryPreviewBudget, loadLibraryPreview } from "@/lib/library-previews";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import { LibrarySelection } from "./library-selection";
import { MediaCard } from "./media-card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/library-previews", async (load) => ({
  ...(await load<typeof import("@/lib/library-previews")>()),
  loadLibraryPreview: vi.fn(),
}));

const LOADED = "data:image/jpeg;base64,AAAA";
const beach: LibraryItem = {
  id: "item-1", source_id: "source-1", file_name: "beach.jpg", media_kind: "image", mime_type: "image/jpeg",
  file_size: 500, category: "Trips", has_thumbnail: true, thumbnail_version: "v1", link_url: null, auto_approve: false,
  state: "available", times_posted: 0, created_at: "2026-01-01T10:00:00Z", provenance: null,
};
const oldPost: LibraryItem = {
  ...beach, file_name: "Instagram post",
  provenance: { provider: "instagram_past_posts", origin_handle: "example_creator", original_at: "2020-10-01T12:00:00Z" },
};

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.mocked(loadLibraryPreview).mockReset().mockResolvedValue(LOADED);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const nameOf = (button: Element) => button.getAttribute("aria-label") ?? button.textContent;
const find = (name: string) => [...host.querySelectorAll("button")].find((button) => nameOf(button) === name);
const press = (name: string) => act(async () => find(name)!.click());

/** The card, its photo asked for as a person does where nothing watches the scrolling. */
async function show(item: LibraryItem) {
  await act(async () => root.render(
    <LibrarySelection value={() => true}>
      <MediaCard item={item} workspaceId="ws-1" tz="UTC" apiPublishing={false} onSchedule={() => {}}
        previewBudget={createLibraryPreviewBudget()} />
    </LibrarySelection>,
  ));
  await press(`Show preview of ${item.file_name}`);
}

async function open(item: LibraryItem) {
  await show(item);
  await press(`View ${item.file_name}`);
  const dialogs = document.querySelectorAll<HTMLElement>('[role="dialog"]');
  expect(dialogs).toHaveLength(1);
  return dialogs[0];
}
const described = (dialog: HTMLElement) => document.getElementById(dialog.getAttribute("aria-describedby")!)?.textContent;

it("opens whole, with the picture its card has, and asks for no other", async () => {
  const viewer = await open(beach);
  expect(document.getElementById(viewer.getAttribute("aria-labelledby")!)?.textContent).toBe("beach.jpg");
  expect(described(viewer)).toBe("Trips");
  const [photo, ...others] = viewer.querySelectorAll("img");
  expect(others).toEqual([]);
  expect([photo.src, photo.alt]).toEqual([LOADED, "beach.jpg"]);
  expect(photo.closest('[class*="object-contain"]')).not.toBeNull();
  expect(loadLibraryPreview).toHaveBeenCalledTimes(1);
  expect([...viewer.querySelectorAll("button")].map(nameOf)).toEqual(["Save", "Close"]);
});

it("says what it is when it isn't the photo itself, and where an old post is from", async () => {
  expect((await open(beach)).textContent).toContain("Small preview.");
  act(() => root.unmount());
  root = createRoot(host);
  expect((await open({ ...beach, media_kind: "video" })).textContent).toContain("Still from the video.");
  act(() => root.unmount());
  root = createRoot(host);
  const old = await open(oldPost);
  expect(described(old)).toBe("From @example_creator · Instagram, posted Oct 1, 2020");
  expect(old.textContent).not.toContain("preview");
});

it("has nothing to open until its picture is there", async () => {
  vi.mocked(loadLibraryPreview).mockRejectedValue(new Error("Preview unavailable"));
  await show(beach);
  expect(find("Retry preview of beach.jpg")).toBeDefined();
  expect(find("View beach.jpg")).toBeUndefined();
});

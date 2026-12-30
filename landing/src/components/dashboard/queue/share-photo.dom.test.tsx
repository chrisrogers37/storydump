// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actionsFor, type Intent } from "@/lib/intents";
import { storyFile } from "@/lib/story-file";
import { QueueView } from "./queue-view";

vi.mock("@/lib/story-file", () => ({ storyFile: vi.fn() }));

const oldPhoto: Intent = {
  id: "story-example", state: "awaiting_approval", ig_account_id: "ig-example",
  media_item_id: "older-photo", schedule_slot_at: "2027-11-07T06:30:00Z",
  approval_mode: "manual", approval_rule: null, published_via: "api", publish_step: null,
  cancel_requested: false, ig_permalink: null, entered_state_at: "2027-11-07T06:31:00Z",
  created_at: "2027-11-07T06:30:00Z", origin: "cadence", scheduled_by_user_id: null,
  scheduled_by: null, tz: "UTC", miss_reason: null, repeat: null,
  file_name: "Instagram post", media_kind: "image", has_thumbnail: true, thumbnail_version: "generation.2",
  provenance: {
    provider: "instagram_past_posts", origin_handle: "example_creator", original_at: "2020-10-01T12:00:00Z",
  },
  caption: null, category: null, link_url: null, account_handle: "example_creator", account_display_name: null,
};
/** In review, where nothing can have posted it. */
const notPosted: Intent = {
  ...oldPhoto, state: "review_required", publish_step: "publish_called", not_posted_line: "Not posted: Instagram refused the file.",
};
const FILE = new File(["picture"], "story.jpg", { type: "image/jpeg" });
/** How both lines about saving it end: the one in the row, and the one under the opened photo. */
const SAVE = "the photo to save it.";

let host: HTMLDivElement;
let root: Root;
const send = vi.fn();
const share = vi.fn<(data: ShareData) => Promise<void>>();

/** What the device is: its pointer, and whether its browser hands a photo to other apps. */
function device({ touch = true, shares = true as boolean | "nothing" } = {}) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: coarse)" && touch }));
  Object.defineProperties(navigator, {
    share: { value: shares === "nothing" ? undefined : share, configurable: true },
    canShare: {
      value: shares === "nothing" ? undefined : ({ files }: ShareData) => shares && files?.[0].type === "image/jpeg",
      configurable: true,
    },
  });
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(1080);
  vi.mocked(storyFile).mockReset().mockReturnValue(FILE);
  share.mockReset().mockResolvedValue();
  send.mockReset();
  device();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  Reflect.deleteProperty(navigator, "share");
  Reflect.deleteProperty(navigator, "canShare");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function render(row: Intent, api = false) {
  act(() => root.render(
    <QueueView intents={[row]} workspaceId="ws-example" tz="UTC" truncatedAt={null} pending={null}
      actionsOf={(intent) => actionsFor(intent, api)} reviewSettings={{ apiPublishingEnabled: api, dryRun: false }}
      noteFor={() => null} onAction={send} />,
  ));
}

const button = (name: string, scope: ParentNode) =>
  [...scope.querySelectorAll<HTMLButtonElement>("button")].find((one) => (one.getAttribute("aria-label") ?? one.textContent) === name);
const press = (name: string, scope: ParentNode) => act(async () => button(name, scope)!.click());

/** The row, or its opened photo a second after opening, when its buttons take taps. */
async function look(where: string, row: Intent, api = false): Promise<HTMLElement> {
  render(row, api);
  if (where === "the row") return host;
  await press(`View ${row.file_name}`, host);
  const now = performance.now();
  vi.spyOn(performance, "now").mockReturnValue(now + 1_000);
  return document.querySelector<HTMLElement>('[role="dialog"]')!;
}

describe.each(["the row", "the opened photo"])("Share in %s", (where) => {
  it("hands over the photo and nothing else, within the tap", async () => {
    const place = await look(where, oldPhoto);
    expect(place.textContent).not.toContain(SAVE);
    act(() => button("Share", place)!.click());
    // Nothing was awaited: a browser refuses a sheet that comes too long after its tap.
    expect(share.mock.calls).toEqual([[{ files: [FILE], title: "" }]]);
    expect(vi.mocked(storyFile).mock.calls).toEqual([[place.querySelector("img")]]);
    await act(async () => {});
    expect(send).not.toHaveBeenCalled();
  });

  it("has the picture ready before the tap counts, from the finger's touch on", async () => {
    const place = await look(where, oldPhoto);
    act(() => { button("Share", place)!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true })); });
    expect(storyFile).toHaveBeenCalledTimes(1);
    expect(share).not.toHaveBeenCalled();
    await press("Share", place);
    expect(storyFile).toHaveBeenCalledTimes(1);
    expect(share).toHaveBeenCalledTimes(1);
  });

  it("points to Posted myself afterwards, which stands there", async () => {
    const place = await look(where, oldPhoto);
    const line = place.querySelector('[role="status"]')!;
    expect(line.textContent).toBe("");
    await press("Share", place);
    // The same element: a screen reader hears a change in a line that was there before.
    expect(place.querySelector('[role="status"]')).toBe(line);
    expect(line.textContent).toBe("If you posted it, choose Posted myself.");
    await press("Posted myself", place);
    expect(send.mock.calls).toEqual([[oldPhoto, "mark_posted"]]);
  });

  it("says I posted it myself for a Story in review that nothing can have posted", async () => {
    const place = await look(where, notPosted);
    await press("Share", place);
    expect(place.querySelector('[role="status"]')?.textContent).toBe("If you posted it, choose I posted it myself.");
    await press("I posted it myself", place);
    expect(send.mock.calls).toEqual([[notPosted, "resolve_posted"]]);
  });

  it.each([["waiting", oldPhoto], ["in review", notPosted]])("stands there for a Story %s whose link a person adds, with direct publishing on too", async (_, row) => {
    const place = await look(where, { ...row, link_url: "https://example.com/" }, true);
    expect(button("Share", place)).toBeDefined();
  });

  it.each([
    ["was closed", "AbortError", ["status: If you posted it, choose Posted myself."]],
    ["is open already", "InvalidStateError", []],
    ["was refused", "NotAllowedError", [expect.stringMatching(/^alert: That didn’t work\..+ the photo to save it\.$/)]],
  ])("says what to do when the sheet %s", async (_, name, lines) => {
    share.mockRejectedValue(new DOMException("", name));
    const place = await look(where, oldPhoto);
    await press("Share", place);
    expect([...place.querySelectorAll('[role="status"], [role="alert"]')].filter((line) => line.textContent)
      .map((line) => `${line.role}: ${line.textContent}`)).toEqual(lines);
  });

  it.each([
    ["hasn't loaded", () => vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(0)],
    ["can't be drawn", () => vi.mocked(storyFile).mockImplementation(() => { throw new Error("no picture"); })],
  ])("opens no sheet for a photo that %s, and says how to save it", async (_, broken) => {
    broken();
    const place = await look(where, oldPhoto);
    await press("Share", place);
    expect(share).not.toHaveBeenCalled();
    const alert = place.querySelector('[role="alert"]')?.textContent;
    expect(alert).toContain("That didn’t work.");
    expect(alert).toContain(SAVE);
  });

  it.each([
    ["a computer, even one that can share", { touch: false }],
    ["a phone whose browser shares no photos", { shares: false }],
    ["a phone whose browser shares nothing", { shares: "nothing" as const }],
  ])("leaves today's line on %s", async (_, kind) => {
    device(kind);
    const place = await look(where, oldPhoto);
    expect(button("Share", place)).toBeUndefined();
    expect(place.textContent).toContain(SAVE);
  });

  it.each([
    ["Approve can post", oldPhoto, true],
    ["Post again can post", notPosted, true],
    ["may be on Instagram already", { ...notPosted, not_posted_line: null }, false],
    ["the switch stopped after its approval", { ...notPosted, not_posted_line: null, stopped_by_switch: true }, false],
    ["is on its way", { ...oldPhoto, state: "publishing" }, false],
    ["is planned for later", { ...oldPhoto, state: "scheduled", origin: "planned" }, false],
    ["is a video, of which there is only a still", { ...oldPhoto, media_kind: "video" }, false],
    ["is from Drive, of which there is only a small preview", { ...oldPhoto, provenance: null }, false],
  ] as const)("is not there for a Story that %s", async (_, row, api) => {
    const place = await look(where, row, api);
    expect(place.querySelector("img")).not.toBeNull();
    expect(button("Share", place)).toBeUndefined();
    expect(place.textContent).not.toContain(SAVE);
  });
});

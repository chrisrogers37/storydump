// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actionsFor, type Intent } from "@/lib/intents";
import { QueueView } from "./queue-view";

const WORKSPACE = "ws-example";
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
const oldVideo: Intent = { ...oldPhoto, media_kind: "video" };
const drivePhoto: Intent = {
  ...oldPhoto, file_name: "beach.jpg", drive_file_ref: "1AbC_dEf-2", drive_folder_name: "Trips",
  thumbnail_version: "0123456789abcdef", provenance: null,
};

let host: HTMLDivElement;
let root: Root;
const send = vi.fn();
/** A box that shows its picture whole. */
const WHOLE = '[class*="object-contain"]';
/** The page's clock. In the moment after opening, the buttons under a photo take no tap. */
let clock: number;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  send.mockReset();
  clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function render(row: Intent, { api = false, pending = null as string | null, workspaceId = WORKSPACE as string | null } = {}) {
  act(() => root.render(
    <QueueView intents={[row]} workspaceId={workspaceId} tz="UTC" truncatedAt={null} pending={pending}
      actionsOf={(intent) => actionsFor(intent, api)} reviewSettings={{ apiPublishingEnabled: api, dryRun: false }}
      noteFor={() => null} onAction={send} />,
  ));
}

const dialogs = () => [...document.querySelectorAll<HTMLElement>('[role="dialog"]')];
const nameOf = (button: Element) => button.getAttribute("aria-label") ?? button.textContent;
const buttons = (scope: ParentNode) => [...scope.querySelectorAll<HTMLButtonElement>("button")];
const press = (name: string, scope: ParentNode) =>
  act(() => buttons(scope).find((button) => nameOf(button) === name)!.click());
/** The Story's buttons in *scope*, in order, each with its look. */
const levers = (scope: ParentNode) =>
  buttons(scope).filter((button) => button.dataset.slot !== "dialog-close" && !button.hasAttribute("aria-label"))
    .map((button) => `${button.textContent}: ${button.dataset.variant}`);

/** Opens the row's photo and looks at it for a second. */
function open(row: Intent, settings?: Parameters<typeof render>[1]): HTMLElement {
  render(row, settings);
  press(`View ${row.file_name}`, host);
  expect(dialogs()).toHaveLength(1);
  clock += 1_000;
  return dialogs()[0];
}

describe("the photo of a Queue row", () => {
  it.each([["an old Instagram photo", oldPhoto], ["a Drive photo", drivePhoto]])("opens %s whole", (_, row) => {
    const viewer = open(row);
    const [inRow, ...others] = host.querySelectorAll("img");
    const [whole, ...more] = viewer.querySelectorAll("img");
    expect([others, more]).toEqual([[], []]);
    expect(inRow.closest(WHOLE)).toBeNull();
    expect(whole.closest(WHOLE)).not.toBeNull();
    expect(whole.getAttribute("src")).toBe(inRow.getAttribute("src"));
    expect(viewer.textContent).toContain(`${row.file_name}example_creator`);
  });

  it("takes the focus itself on opening, so a key still down presses no button", () => {
    const viewer = open(oldPhoto);
    expect(document.activeElement).toBe(viewer);
  });

  it("stays open under a double click, whose second press lands beside the dialog", async () => {
    render(oldPhoto);
    press("View Instagram post", host);
    // Radix watches the page around a dialog from the next task on.
    await act(() => new Promise<void>((done) => { setTimeout(done); }));
    const beside = () => act(() => {
      document.querySelector('[data-slot="dialog-overlay"]')!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    });
    beside();
    expect(dialogs()).toHaveLength(1);
    clock += 400;
    beside();
    expect(dialogs()).toEqual([]);
  });

  it.each([
    ["there is no picture", { ...oldPhoto, has_thumbnail: false, thumbnail_version: null }, WORKSPACE],
    ["there is no workspace, as in the sample", oldPhoto, null],
  ])("has nothing to open when %s", (_, row, workspaceId) => {
    render(row, { workspaceId });
    expect(buttons(host).map(nameOf)).toEqual(["Posted myself", "Skip", "Reject"]);
  });
});

describe("the Story's buttons under its photo", () => {
  it("are the row's own", () => {
    const byHand = ["Posted myself: default", "Skip: outline", "Reject: destructive"];
    expect(levers(open(oldPhoto))).toEqual(byHand);
    expect(levers(host)).toEqual(byHand);
  });

  it("make Posted myself an outline beside Approve, in the row too", () => {
    const viewer = open(oldPhoto, { api: true });
    expect(levers(viewer)).toEqual(["Posted myself: outline", "Skip: outline", "Reject: destructive", "Approve: default"]);
    expect(levers(host)).toEqual(["Approve: default", "Posted myself: outline", "Skip: outline", "Reject: destructive"]);
  });

  it("wait while another one is in flight", () => {
    const viewer = open(oldPhoto, { api: true, pending: "another-story" });
    expect(buttons(viewer).filter((button) => button.disabled)).toHaveLength(4);
  });

  it.each([
    ["is on its way", { ...oldPhoto, state: "publishing" }],
    ["is planned for later", { ...oldPhoto, state: "scheduled", origin: "planned" }],
  ] as const)("are none when the Story %s", (_, row) => {
    const viewer = open(row, { api: true });
    expect(levers(viewer)).toEqual([]);
    expect(viewer.querySelector('[data-slot="dialog-footer"]')).toBeNull();
  });

  it("take no tap in the moment after opening, so a double tap on the photo sends nothing", () => {
    render(oldPhoto, { api: true });
    press("View Instagram post", host);
    const [viewer] = dialogs();
    for (const name of ["Approve", "Posted myself", "Skip", "Reject"]) press(name, viewer);
    expect(send).not.toHaveBeenCalled();
    expect(dialogs()).toEqual([viewer]);
    clock += 400;
    press("Approve", viewer);
    expect(send.mock.calls).toEqual([[oldPhoto, "approve"]]);
  });

  it("send one tap and close the photo", () => {
    press("Skip", open(oldPhoto));
    expect(send.mock.calls).toEqual([[oldPhoto, "skip"]]);
    expect(dialogs()).toEqual([]);
  });

  it("ask before Reject: Keep it goes back to the photo, Reject sends once and closes both", () => {
    const viewer = open(oldPhoto);
    press("Reject", viewer);
    expect(dialogs()).toHaveLength(2);
    press("Keep it", dialogs()[1]);
    expect(dialogs()).toEqual([viewer]);
    expect(send).not.toHaveBeenCalled();
    press("Reject", viewer);
    press("Reject", dialogs()[1]);
    expect(send.mock.calls).toEqual([[oldPhoto, "reject"]]);
    expect(dialogs()).toEqual([]);
  });
});

describe("the words around the photo", () => {
  const HELP = "Open the photo to save it.";
  const HOW = "Touch and hold the photo to save it.";

  it("say how to save an old Instagram photo that is posted by hand", () => {
    const viewer = open(oldPhoto);
    expect(host.textContent).toContain(HELP);
    expect(viewer.textContent).toContain(HOW);
    act(() => { viewer.querySelector("img")!.dispatchEvent(new Event("error")); });
    expect(viewer.textContent).toContain("Instagram preview unavailable");
    expect(viewer.textContent).not.toContain(HOW);
  });

  it.each([
    ["a Story that Approve can post", oldPhoto, true, ""],
    ["an old video", oldVideo, false, "Still from the video."],
    ["a Drive photo", drivePhoto, false, "Small preview."],
  ])("promise no file to save for %s", (_, row, api, instead) => {
    const viewer = open(row, { api });
    expect(host.textContent).not.toContain(HELP);
    expect(viewer.textContent).not.toContain(HOW);
    expect(viewer.textContent).toContain(instead);
  });

  const WHERE = "The full file is ";

  it.each([
    ["photo", drivePhoto], ["video", { ...drivePhoto, file_name: "waves.mp4", media_kind: "video" }],
  ])("say where the file of a Drive %s is, in the row and under the picture", (_, row) => {
    const viewer = open(row);
    for (const place of [host, viewer]) {
      expect(place.textContent).toContain(`${WHERE}${row.file_name}, in the Google Drive folder Trips. Open it in Google Drive`);
      const link = place.querySelector<HTMLAnchorElement>('a[href^="https://drive.google.com/"]')!;
      expect(link.getAttribute("href")).toBe("https://drive.google.com/file/d/1AbC_dEf-2/view");
      expect([link.target, link.rel]).toEqual(["_blank", "noopener noreferrer"]);
    }
  });

  it("keep that line in the row of a Drive photo whose preview didn't come", () => {
    render({ ...drivePhoto, has_thumbnail: false, thumbnail_version: null });
    expect(host.textContent).toContain(`${WHERE}beach.jpg, in the Google Drive folder Trips.`);
  });

  it("name no folder that has no name", () => {
    render({ ...drivePhoto, drive_folder_name: null });
    expect(host.textContent).toContain(`${WHERE}beach.jpg, in the connected Google Drive folder.`);
  });

  it.each([
    ["a Drive photo that Approve can post", drivePhoto, true],
    ["an old Instagram photo", oldPhoto, false],
    ["an old video", oldVideo, false],
    ["a Drive photo without its id", { ...drivePhoto, drive_file_ref: undefined }, false],
  ])("name no Drive file for %s", (_, row, api) => {
    const viewer = open(row, { api });
    expect(host.textContent + viewer.textContent!).not.toContain(WHERE);
  });

  it("say where an old video is", () => {
    render(oldVideo);
    expect(host.textContent).toContain("Find the original video in Instagram and post it as a Story, then choose Posted myself.");
    render(oldPhoto);
    expect(host.textContent).toContain("Post it in Instagram, then choose Posted myself.");
  });

  it("say nothing about a picture that didn't come", () => {
    const viewer = open(drivePhoto);
    act(() => { viewer.querySelector("img")!.dispatchEvent(new Event("error")); });
    expect(viewer.textContent).not.toContain("Small preview.");
  });
});

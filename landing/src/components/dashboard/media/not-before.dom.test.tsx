// @vitest-environment jsdom

/** Not before: set in the photo opened from its card, shown and removed on the card too. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createLibraryPreviewBudget, loadLibraryPreview } from "@/lib/library-previews";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import { LibrarySelection } from "./library-selection";
import { MediaCard } from "./media-card";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/lib/library-previews", async (load) => ({
  ...(await load<typeof import("@/lib/library-previews")>()),
  loadLibraryPreview: vi.fn(),
}));

const coat: LibraryItem = {
  id: "22222222-2222-4222-8222-222222222222", source_id: "source-1", file_name: "coat.jpg", media_kind: "image",
  mime_type: "image/jpeg", file_size: 500, category: "Fashion", has_thumbnail: true, thumbnail_version: "v1",
  link_url: null, auto_approve: false, state: "available", times_posted: 0, created_at: "2027-01-01T10:00:00Z", provenance: null, marks: [],
};
const TZ = "America/New_York";
const dated = (until: string): LibraryItem => ({ ...coat, marks: [{ kind: "seasonal", until }] });
const winter = dated("2027-12-01T05:00:00+00:00");

let host: HTMLDivElement;
let root: Root;
const answer = vi.fn();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2027-07-15T02:00:00Z") });
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", answer.mockReset().mockImplementation(async () => Response.json({ outcome: "executed", data: {} })));
  vi.mocked(loadLibraryPreview).mockReset().mockResolvedValue("data:image/jpeg;base64,AAAA");
  refresh.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const nameOf = (button: Element) => button.getAttribute("aria-label") ?? button.textContent;
const buttons = (within: ParentNode) => [...within.querySelectorAll("button")];
const find = (name: string, within: ParentNode = host) => buttons(within).find((button) => nameOf(button) === name);
const press = (name: string, within?: ParentNode) => act(async () => find(name, within)!.click());
const photo = () => document.querySelector<HTMLElement>('[role="dialog"]');
const field = () => photo()!.querySelector<HTMLInputElement>('input[type="date"]');
const said = () => photo()!.querySelector('[role="alert"]')?.textContent;
const sent = () => answer.mock.calls.map(([url, init]) => [new URL(url, "https://x.test").pathname.split("/").at(-1), JSON.parse(init.body)]);
const type = (value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field(), value);
  field()!.dispatchEvent(new Event("input", { bubbles: true }));
});

const render = (item: LibraryItem, suggestionActions?: React.ReactNode) => act(async () => root.render(
  <LibrarySelection value={() => true}>
    <MediaCard item={item} workspaceId="11111111-1111-4111-8111-111111111111" tz={TZ} apiPublishing={false}
      onSchedule={() => {}} previewBudget={createLibraryPreviewBudget()} suggestionActions={suggestionActions} />
  </LibrarySelection>,
));
async function open(item: LibraryItem, suggestionActions?: React.ReactNode) {
  await render(item, suggestionActions);
  await press("Show preview of coat.jpg");
  await press("View coat.jpg");
  // The moment after opening takes no tap.
  await act(async () => { await new Promise((done) => setTimeout(done, 450)); });
}

it("is set with one day and Save: sent once, the photo closes, the card is read again", async () => {
  await open(coat);
  expect(find("Remove date", photo()!)).toBeUndefined();
  expect(find("Save", photo()!)!.disabled).toBe(true);
  await type("2027-12-01");
  await press("Save", photo()!);
  expect(sent()).toEqual([["set_item_not_before", { submission_id: expect.any(String), media_item_id: coat.id, not_before: "2027-12-01" }]]);
  expect(photo()).toBeNull();
  expect(refresh).toHaveBeenCalledOnce();
});

it("offers the days from tomorrow on, by the workspace's calendar, as far as a Story can be planned", async () => {
  // Still July 14 there.
  await open(coat);
  expect([field()!.min, field()!.max, field()!.value]).toEqual(["2027-07-15", "2028-07-13", ""]);
  const label = photo()!.querySelector(`label[for="${field()!.id}"]`);
  expect(label?.textContent).toBe("Not before");
  expect(document.getElementById(field()!.getAttribute("aria-describedby")!)?.textContent)
    .toBe("Storydump won't pick it before that day, on any account. You can still plan it yourself for a day from then on.");
});

it("doesn't promise a plan by hand for a rejected photo", async () => {
  await open({ ...coat, marks: [{ kind: "reject", until: null }] });
  expect(document.getElementById(field()!.getAttribute("aria-describedby")!)?.textContent)
    .toBe("Storydump won't pick it before that day, on any account.");
});

it("stands on the card with the button that removes it, and only while there is one", async () => {
  await render(coat);
  expect(host.textContent).not.toContain("Not before");
  await render(winter);
  expect(host.textContent).toContain("Not before Dec 1");
  expect(find("Schedule coat.jpg")).toBeDefined();
  await press("Remove date from coat.jpg");
  expect(sent()).toEqual([["set_item_not_before", { submission_id: expect.any(String), media_item_id: coat.id, not_before: null }]]);
  expect(refresh).toHaveBeenCalledOnce();
});

it("hands the focus on when its line goes", async () => {
  await render(winter);
  const remove = find("Remove date from coat.jpg")!;
  remove.focus();
  await press("Remove date from coat.jpg");
  await render(coat);
  expect(nameOf(document.activeElement!)).toBe("Schedule coat.jpg");
});

it("hands the focus to Allow again on a rejected photo, which has no Schedule…", async () => {
  const rejected = { kind: "reject" as const, until: null };
  await render({ ...winter, marks: [rejected, ...winter.marks!] });
  find("Remove date from coat.jpg")!.focus();
  await press("Remove date from coat.jpg");
  await render({ ...coat, marks: [rejected] });
  expect(nameOf(document.activeElement!)).toBe("Allow coat.jpg again");
});

it("can be changed and removed in the opened photo too", async () => {
  await open(winter);
  expect(field()!.value).toBe("2027-12-01");
  expect(find("Save", photo()!)!.disabled).toBe(true);
  await type("2027-11-01");
  expect(find("Save", photo()!)!.disabled).toBe(false);
  await press("Remove date", photo()!);
  expect(sent().map(([, body]) => body.not_before)).toEqual([null]);
  expect(photo()).toBeNull();
});

it("stays open with the reason when it is refused, and with the day still in the field", async () => {
  answer.mockImplementation(async () => Response.json(
    { error: "illegal_transition", facts: { existing: { state: "awaiting_approval", origin: "cadence" } } }, { status: 409 }));
  await open(coat);
  await type("2027-12-01");
  await press("Save", photo()!);
  expect(said()).toBe("It's in the Queue now. Skip it there first.");
  expect(field()!.value).toBe("2027-12-01");
  expect(field()!.getAttribute("aria-describedby")!.split(" ")).toHaveLength(2);
});

it("waits for the answer: no second tap, and the photo doesn't close under it", async () => {
  let finish!: (response: Response) => void;
  answer.mockImplementation(() => new Promise<Response>((done) => { finish = done; }));
  await open(winter);
  await press("Remove date", photo()!);
  await press("Remove date", photo()!);
  await press("Close", photo()!);
  expect(photo()).not.toBeNull();
  expect(answer).toHaveBeenCalledOnce();
  await act(async () => finish(Response.json({ outcome: "executed", data: {} })));
  expect(photo()).toBeNull();
});

it("is not asked about among the suggestions, where the photo only opens", async () => {
  await open(coat, <button type="button">Another one</button>);
  expect(field()).toBeNull();
  expect(buttons(photo()!).map(nameOf)).toEqual(["Close"]);
});

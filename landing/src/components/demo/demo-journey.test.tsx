// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { renderToString } from "react-dom/server";
import { createRoot, hydrateRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { demoFor, exampleAsset, examples, type CreatorExample } from "@/lib/demo/creator-examples";
import { DemoQueue } from "./demo-queue";
import { DemoShell } from "./demo-shell";
import { FeedReviewExample } from "./feed-review-example";

const route = vi.hoisted(() => ({ pending: "", pathname: "/demo/queue" }));
vi.mock("next/navigation", () => ({
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(route.pending || window.location.search),
}));
vi.mock("@/lib/posthog", () => ({ capture: vi.fn() }));
import { capture } from "@/lib/posthog";

let host: HTMLDivElement;
let root: Root;
const request = vi.fn();
/** A photo that isn't the homepage's. */
const other = examples[1];

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", request.mockRejectedValue(new Error("Network in sample")));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  route.pending = "";
  route.pathname = "/demo/queue";
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
  expect(request).not.toHaveBeenCalled();
  expect(capture).not.toHaveBeenCalled();
});

const render = async (page: ReactNode) => {
  await act(async () => root.render(<DemoShell>{page}</DemoShell>));
};

function buttons(label: string, within: ParentNode = host) {
  return [...within.querySelectorAll("button")].filter(
    (button) => (button.getAttribute("aria-label") ?? button.textContent).trim() === label,
  );
}

/** The page's clock: a second for each press, since the Queue takes no tap right after a row's buttons went. */
let clock = 0;

async function press(label: string, within?: ParentNode) {
  const button = buttons(label, within)[0];
  expect(button, label).toBeDefined();
  vi.spyOn(performance, "now").mockReturnValue(clock += 1_000);
  await act(async () => button.click());
}

const invitation = () => host.querySelector('section[role="status"]');
const example = () => host.querySelector('section[aria-labelledby="sample-review"]')!;
const frames = () => [...example().querySelectorAll("img")].map((img) => img.src);
const walls = () => [host.querySelector("header")!, example()].map((el) => (el as HTMLElement).style.getPropertyValue("--wall"));
/** The colour a phone browser gives its own bar. */
const bar = () => document.head.querySelector('meta[name="theme-color"]')?.getAttribute("content");

it("retains keyboard focus on Exit as the sample takes over the static header", async () => {
  await act(async () => root.unmount());
  const page = <DemoShell><FeedReviewExample overview /></DemoShell>;
  host.innerHTML = renderToString(page);
  const exit = host.querySelector<HTMLAnchorElement>('header a[href="/"]')!;
  exit.focus();
  expect(document.activeElement).toBe(exit);
  await act(async () => { root = hydrateRoot(host, page); });
  expect(document.activeElement).toBe(exit);
  expect(host.querySelectorAll("header button:enabled")).toHaveLength(2);
});

it.each(examples.slice(1))("keeps the selected $id image while reviewing", async (photo) => {
  window.history.replaceState(null, "", `/demo?example=${photo.id}`);
  await render(<FeedReviewExample overview />);
  window.history.replaceState(null, "", "/demo/queue");
  await render(<DemoQueue />);
  await press("Use this photo");
  const url = new URL(exampleAsset(photo), location.origin).href;
  expect(frames()).toEqual([url, url]);
});

it("stands the header and the example on the photo's wall, and leaves the Calendar white", async () => {
  window.history.replaceState(null, "", `/demo/queue?example=${other.id}`);
  await render(<DemoQueue />);
  expect([...walls(), bar()]).toEqual([other.wall, other.wall, other.wall]);
  expect(example().querySelector("h1")?.textContent).toBe("Queue");

  route.pathname = "/demo/calendar";
  await render(<p>The Calendar</p>);
  expect(host.querySelector(".surface-wall")).toBeNull();
  expect(bar()).toBeUndefined();
});

it("puts the one yes in the pill beside the quiet no", async () => {
  await render(<DemoQueue />);
  expect([...example().querySelectorAll("button")].map((button) => button.textContent)).toEqual(["Skip for now", "Use this photo"]);
  await press("Skip for now");
  expect([...example().querySelectorAll("button")].map((button) => button.textContent)).toEqual(["Review again"]);
});

it("brings the next photo with Review again, everywhere at once, and the opening one with Reset", async () => {
  const shown = () => [
    new URL(frames()[0]).pathname, ...walls(), bar(),
    host.querySelector('nav a[aria-current="page"]')?.getAttribute("href"),
  ];
  const all = (photo: CreatorExample) => [exampleAsset(photo), photo.wall, photo.wall, photo.wall, demoFor(photo, "/demo/queue")];
  // After the last photo comes the first.
  const last = examples[examples.length - 1];
  window.history.replaceState(null, "", `/demo/queue?example=${last.id}`);
  await render(<DemoQueue />);
  for (const photo of [last, examples[0]]) {
    await press("Skip for now");
    expect(shown()).toEqual(all(photo));
    await press("Review again");
    expect(document.activeElement?.textContent).toBe("Use this photo for a Story?");
  }
  expect(shown()).toEqual(all(examples[1]));
  await press("Reset sample");
  expect(shown()).toEqual(all(last));
});

it("uses the destination query before a client transition updates the address bar", async () => {
  route.pending = `?example=${other.id}`;
  await render(<FeedReviewExample overview />);
  expect(new URL(frames()[0]).pathname).toBe(exampleAsset(other));
});

it("opens the chosen example in a fresh Queue tab without carrying decisions", async () => {
  window.history.replaceState(null, "", `/demo?example=${other.id}`);
  await render(<FeedReviewExample overview />);
  const href = example().querySelector("a")!.getAttribute("href")!;
  const nav = [...host.querySelectorAll("aside nav a")];
  expect(nav.map(a => a.getAttribute("href"))).toEqual([
    `/demo?example=${other.id}`, href, `/demo/calendar?example=${other.id}`,
  ]);
  await render(<DemoQueue />);
  expect(host.textContent).not.toContain("Preview unavailable");
  await press("Use this photo");
  await act(async () => root.render(null));
  window.history.replaceState(null, "", href);
  await render(<DemoQueue />);
  expect(new URL(frames()[0]).pathname).toBe(exampleAsset(other));
  expect(host.querySelector('nav a[aria-current="page"]')?.textContent).toBe("Queue");
  expect(buttons("Use this photo")).toHaveLength(1);
});

it("uses a local default for any unknown example", async () => {
  window.history.replaceState(null, "", "/demo?example=../other");
  await render(<FeedReviewExample overview />);
  expect(new URL(frames()[0]).pathname).toBe(exampleAsset(examples[0]));
});

it("explains when scheduled suggestions need Drive without requiring Telegram", async () => {
  await render(<DemoQueue />);
  expect(host.textContent).toMatch(
    /past posts are off or unavailable.+scheduled suggestions need an enabled Drive folder with eligible media/i,
  );
  expect(host.textContent).toContain("Telegram is optional.");
});

it("explains direct publishing without offering it and forgets practice decisions on a fresh visit", async () => {
  await render(<DemoQueue />);
  await press("Use this photo");
  expect(example().textContent).toMatch(/live workspace.+direct publishing.+Approve asks.+API/);
  expect(example().textContent).toMatch(/rule.+without a tap/i);
  expect(buttons("Approve")).toHaveLength(0);
  expect(buttons("Post now")).toHaveLength(0);
  await press("Posted myself");
  expect(buttons("Posted myself")).toHaveLength(5);

  await act(async () => root.render(null));
  await render(<DemoQueue />);
  expect(buttons("Use this photo")).toHaveLength(1);
  expect(buttons("Posted myself")).toHaveLength(6);
  expect(host.textContent).not.toContain("Sample only.");
});

it("carries one illustration into a local manual handoff and retains it across navigation", async () => {
  await render(<FeedReviewExample overview />);
  const source = frames()[0];
  expect(source.startsWith("data:image/") || new URL(source).origin === location.origin).toBe(true);
  expect(frames()).toEqual([source, source]);
  expect(example().querySelector("a")?.getAttribute("href")).toBe("/demo/queue");
  expect(example().textContent).toContain("6 months ago");
  expect(example().textContent).toContain("Story preview");
  expect(example().querySelector("[data-story-frame]")?.textContent).toBe("");
  expect(example().textContent).toContain("Feed sync runs separately");
  expect(example().textContent).toContain("Sometimes it finds none");

  await render(<DemoQueue />);
  expect(frames()).toEqual([source, source]);
  expect(example().textContent).toContain("Simulation");
  expect(example().textContent).toContain("You create and post the Story in Instagram");
  expect(example().querySelector("a, form")).toBeNull();
  await press("Use this photo");
  expect(document.activeElement?.textContent).toBe("You post it in Instagram");
  expect(example().textContent).toContain("Nothing was sent");
  expect(example().textContent).toMatch(/share your Story in Instagram.*Posted myself.*record it/);
  await render(<FeedReviewExample overview />);
  expect(example().textContent).toContain("See your choice in Queue");
  await render(<DemoQueue />);
  expect(example().textContent).toContain("Nothing was sent");
  await press("Review again");
  await press("Skip for now");
  expect(example().textContent).toContain("could suggest it again");
  expect(buttons("Posted myself")).toHaveLength(6);
  expect(invitation()).toBeNull();
  await press("Reset sample");
  expect(buttons("Use this photo")).toHaveLength(1);
});

it("counts only practice decisions, keeps the close dismissed and resets the whole visit", async () => {
  await render(<DemoQueue />);
  await press("Use this photo");
  await press("Posted myself");
  expect(document.activeElement?.textContent).toContain("Sample only");
  await press("Skip");
  expect(invitation()).toBeNull();
  await press("Reject");
  const dialog = () => document.querySelector('[role="dialog"]')!;
  expect(dialog().textContent).toContain("across this workspace");
  await press("Keep it", dialog());
  expect(buttons("Reject")).toHaveLength(4);
  await press("Reject");
  await press("Reject", dialog());
  expect(invitation()?.textContent).toContain("small batches");
  expect(invitation()?.textContent).toContain("Got a link to join? Open it to sign in.");
  expect([...invitation()!.querySelectorAll("a")].map((a) => a.getAttribute("href")))
    .toEqual(["/#waitlist", "/login"]);
  await press("Close sample invitation");
  await render(<FeedReviewExample overview />);
  await render(<DemoQueue />);
  await press("Skip");
  expect(invitation()).toBeNull();
  await press("Reset sample");
  expect(buttons("Posted myself")).toHaveLength(6);
  expect(buttons("Use this photo")).toHaveLength(1);
  for (let n = 0; n < 3; n++) await press("Skip");
  expect(invitation()).not.toBeNull();
});

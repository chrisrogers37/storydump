// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { renderToString } from "react-dom/server";
import { createRoot, hydrateRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DemoQueue } from "./demo-queue";
import { DemoShell } from "./demo-shell";
import { FeedReviewExample } from "./feed-review-example";

const route = vi.hoisted(() => ({ pending: "" }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/demo/queue",
  useSearchParams: () => new URLSearchParams(route.pending || window.location.search),
}));
vi.mock("@/lib/posthog", () => ({ capture: vi.fn() }));
import { capture } from "@/lib/posthog";

let host: HTMLDivElement;
let root: Root;
const request = vi.fn();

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

it.each(["art", "photography", "strings", "fashion"])("keeps the selected %s image while reviewing", async (id) => {
  window.history.replaceState(null, "", `/demo?example=${id}`);
  await render(<FeedReviewExample overview />);
  window.history.replaceState(null, "", "/demo/queue");
  await render(<DemoQueue />);
  await press("Use this photo");
  const url = new URL(`/examples/${id}.webp`, location.origin).href;
  expect(frames()).toEqual([url, url]);
});

it("uses the destination query before a client transition updates the address bar", async () => {
  route.pending = "?example=art";
  await render(<FeedReviewExample overview />);
  expect(new URL(frames()[0]).pathname).toBe("/examples/art.webp");
});

it("opens the chosen example in a fresh Queue tab without carrying decisions", async () => {
  window.history.replaceState(null, "", "/demo?example=art");
  await render(<FeedReviewExample overview />);
  const href = example().querySelector("a")!.getAttribute("href")!;
  const nav = [...host.querySelectorAll("aside nav a")];
  expect(nav.map(a => a.getAttribute("href"))).toEqual([
    "/demo?example=art", href, "/demo/calendar?example=art",
  ]);
  await render(<DemoQueue />);
  expect(host.textContent).not.toContain("Preview unavailable");
  await press("Use this photo");
  await act(async () => root.render(null));
  window.history.replaceState(null, "", href);
  await render(<DemoQueue />);
  expect(new URL(frames()[0]).pathname).toBe("/examples/art.webp");
  expect(host.querySelector('nav a[aria-current="page"]')?.textContent).toBe("Queue");
  expect(buttons("Use this photo")).toHaveLength(1);
});

it("uses a local default for any unknown example", async () => {
  window.history.replaceState(null, "", "/demo?example=../other");
  await render(<FeedReviewExample overview />);
  expect(new URL(frames()[0]).pathname).toBe("/examples/dj.webp");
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

// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Reading, SourceProgress } from "@/lib/overview-reading";
import { LiveNotice, LiveOverview, OldestIndexed, type OverviewView } from "./live-overview";

const { askProgress } = vi.hoisted(() => ({ askProgress: vi.fn<(id: string, signal: AbortSignal) => Promise<SourceProgress[] | null>>() }));
vi.mock("@/lib/overview-reading", async (load) => ({ ...(await load<typeof import("@/lib/overview-reading")>()), askProgress }));

const START = "2026-12-25T12:00:00Z";
const YOUNG = "2026-12-01T00:00:00Z";
const OLD = "2026-01-01T00:00:00Z";
const READING: Reading = { sourceId: "posts", accountId: "a", oldest: null, matchFrom: "2026-09-26T12:00:00Z" };
const NONE = "Oldest post indexed so far: none yet.";
const UPDATES = "This page updates itself while past posts are being indexed.";
const PAUSED = "This page has stopped updating itself. Reload it to see how far indexing is.";
const FAILED = "This page couldn’t update itself, so it may be out of date.";

const refresh = vi.fn<(id: string) => Promise<OverviewView | null>>();
let host: HTMLDivElement;
let root: Root;
let visibility: DocumentVisibilityState;

const page = (words: string, buttons: ReactNode = <button>Open Queue</button>) => (
  <div>
    <p>{words}</p>
    <p><OldestIndexed accountId="a" line={NONE} /></p>
    {buttons}
    <LiveNotice />
  </div>
);
const heard = (key: string, text: string) => ({ a: { key, text } });
const MATCHED: OverviewView = {
  content: page("12 possible matches"), reading: [{ ...READING, oldest: OLD, matchFrom: null }],
  heard: heard("ready true", "12 matching posts."),
};
const DONE: OverviewView = { content: page("40 possible matches"), reading: [], heard: heard("ready false", "40 matching posts.") };

const progress = (coverage: string, oldest: string | null = null) => [{ id: "posts", coverage, oldest }];
const pass = (seconds: number) => act(async () => { await vi.advanceTimersByTimeAsync(seconds * 1000); });
/** What is in view: without the words that only keep room for others. */
const text = () => {
  const shown = host.cloneNode(true) as HTMLElement;
  for (const each of shown.querySelectorAll(".invisible")) each.remove();
  return shown.textContent!;
};
/** The sentence under the panel that is in view, and whether its button is. */
const notice = () => {
  const box = host.querySelector("[data-live-notice]");
  if (!box) return null;
  return {
    says: [...box.querySelectorAll("span")].filter((each) => !each.classList.contains("invisible")).map((each) => each.textContent),
    button: !box.querySelector("button")!.classList.contains("invisible"),
  };
};
const said = () => host.querySelector('[role="status"]')!.textContent;

async function show(reading: Reading[] = [READING], content = page("Indexing")) {
  await act(async () => root.render(
    <LiveOverview workspaceId="ws" refresh={refresh} reading={reading} heard={heard("indexing true", "Indexing.")}>{content}</LiveOverview>,
  ));
}
async function turn(to: DocumentVisibilityState) {
  visibility = to;
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); await vi.advanceTimersByTimeAsync(0); });
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date(START) });
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  askProgress.mockReset().mockResolvedValue(progress("indexing"));
  refresh.mockReset().mockResolvedValue(null);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("while past posts are being indexed", () => {
  it("moves the line that says how far back, without reading the page again", async () => {
    await show();
    expect(text()).toContain(NONE);
    askProgress.mockResolvedValue(progress("indexing", YOUNG));
    await pass(5);
    expect(text()).toContain("Oldest post indexed so far: December 1, 2026.");
    expect(text()).not.toContain(NONE);
    expect(refresh).not.toHaveBeenCalled();
    expect(said()).toBe("");
    expect(notice()).toEqual({ says: [UPDATES], button: false });
  });

  it("keeps room for the widest date from the start, so that a new one moves nothing below it", async () => {
    await show();
    const widest = [...host.querySelectorAll("p > .grid > .invisible")].map((each) => each.textContent);
    expect(widest).toEqual(["Oldest post indexed so far: September 30, 2020."]);
    await show([], page("Indexed"));
    expect(host.querySelector("p > .grid")).toBeNull();
  });

  it("shows the first match, and says it once", async () => {
    await show();
    askProgress.mockResolvedValue(progress("indexing", OLD));
    refresh.mockResolvedValue(MATCHED);
    await pass(5);
    expect(text()).toContain("12 possible matches");
    expect(said()).toBe("12 matching posts.");
    expect(refresh).toHaveBeenCalledExactlyOnceWith("ws");
    // From now on an older post is only a date in the line.
    askProgress.mockResolvedValue(progress("indexing", "2025-01-01T00:00:00Z"));
    await pass(300);
    expect(refresh).toHaveBeenCalledOnce();
    expect(text()).toContain("Oldest post indexed so far: January 1, 2025.");
    expect(notice()).toEqual({ says: [UPDATES], button: false });
  });

  it("looks for a first match once a minute at most, and says nothing while there is none", async () => {
    await show();
    askProgress.mockResolvedValue(progress("indexing", OLD));
    const at: number[] = [];
    refresh.mockImplementation(async () => {
      at.push((Date.now() - Date.parse(START)) / 1000);
      return { content: page("Indexing"), reading: [{ ...READING, oldest: OLD }], heard: heard("indexing true", "Indexing. So far, 3 items are left out.") };
    });
    await pass(14 * 60);
    expect(at[0]).toBe(5);
    expect(at.length).toBeGreaterThan(10);
    expect(at.slice(1).every((each, i) => each - at[i] >= 60)).toBe(true);
    expect(said()).toBe("");
  });

  it("asks less often the longer it takes, and stops after 15 minutes with a button when it never ends", async () => {
    await show();
    const asked: number[] = [];
    askProgress.mockImplementation(async () => {
      asked.push((Date.now() - Date.parse(START)) / 1000);
      return progress("indexing", YOUNG);
    });
    await pass(15 * 60 - 1);
    expect(notice()).toEqual({ says: [UPDATES], button: false });
    await pass(1);
    expect(asked.slice(0, 6)).toEqual([5, 15, 30, 60, 120, 180]);
    expect(asked.at(-1)).toBe(900);
    expect(notice()).toEqual({ says: [PAUSED], button: true });
    const reload = vi.fn();
    vi.stubGlobal("location", { reload });
    await act(async () => host.querySelector<HTMLElement>("[data-live-notice] button")!.click());
    expect(reload).toHaveBeenCalledOnce();
    expect(said()).toBe(PAUSED);
    await pass(60 * 60);
    expect(asked).toHaveLength(18);
  });

  it.each([
    ["done", "complete", "40 matching posts."],
    ["stuck", "stalled", "Indexing has stalled."],
    ["in need of reconnecting", "needs_reconnect", "Access needs reconnecting."],
  ])("reads the page again when it is %s, says so once and asks no more", async (_, coverage, words) => {
    await show();
    askProgress.mockResolvedValue(progress(coverage, YOUNG));
    refresh.mockResolvedValue({ ...DONE, heard: heard(coverage, words) });
    await pass(5);
    expect(text()).toContain("40 possible matches");
    expect(said()).toBe(words);
    expect(notice()).toBeNull();
    await pass(60 * 60);
    expect(askProgress).toHaveBeenCalledOnce();
    expect(refresh).toHaveBeenCalledOnce();
  });

  it("asks nothing when nothing is being indexed", async () => {
    await show([]);
    await pass(60 * 60);
    await turn("hidden");
    await turn("visible");
    expect(askProgress).not.toHaveBeenCalled();
    expect(notice()).toBeNull();
  });
});

describe("in the background", () => {
  it("asks nothing while the tab is hidden, and at once on the way back", async () => {
    await show();
    await turn("hidden");
    await pass(60 * 60);
    expect(askProgress).not.toHaveBeenCalled();
    expect(notice()).toEqual({ says: [UPDATES], button: false });
    await turn("visible");
    expect(askProgress).toHaveBeenCalledOnce();
  });

  it("starts with nothing in a tab opened in the background", async () => {
    visibility = "hidden";
    await show();
    await pass(60);
    expect(askProgress).not.toHaveBeenCalled();
    await turn("visible");
    expect(askProgress).toHaveBeenCalledOnce();
  });

  it("does not ask twice within five seconds, however often one switches", async () => {
    await show();
    await pass(5);
    for (let i = 0; i < 10; i += 1) {
      await turn("hidden");
      await turn("visible");
    }
    expect(askProgress).toHaveBeenCalledOnce();
    await pass(5);
    expect(askProgress).toHaveBeenCalledTimes(2);
  });

  it("counts the time in view, not the questions, for somebody who switches back and forth", async () => {
    await show();
    // 14 minutes in view, in pieces of 20 seconds, each with as long elsewhere.
    for (let i = 0; i < 42; i += 1) {
      await pass(20);
      await turn("hidden");
      await pass(20);
      await turn("visible");
    }
    expect(notice()!.says).toEqual([UPDATES]);
    await pass(60);
    expect(notice()!.says).toEqual([PAUSED]);
  });

  it("asks once more on the way back after it has paused", async () => {
    await show();
    await pass(15 * 60);
    expect(notice()!.says).toEqual([PAUSED]);
    await turn("hidden");
    await pass(60);
    const before = askProgress.mock.calls.length;
    askProgress.mockResolvedValue(progress("complete", OLD));
    refresh.mockResolvedValue(DONE);
    await turn("visible");
    expect(askProgress).toHaveBeenCalledTimes(before + 1);
    expect(text()).toContain("40 possible matches");
    expect(said()).toBe("40 matching posts.");
    expect(notice()).toBeNull();
  });

  it("shows a first match on the way back after it has paused, and stays paused", async () => {
    await show();
    await pass(15 * 60);
    await turn("hidden");
    await pass(60);
    askProgress.mockResolvedValue(progress("indexing", OLD));
    refresh.mockResolvedValue(MATCHED);
    await turn("visible");
    expect(text()).toContain("12 possible matches");
    expect(said()).toBe("12 matching posts.");
    expect(notice()).toEqual({ says: [PAUSED], button: true });
  });

  it("neither reads the page again nor asks on when the tab was hidden before the answer came", async () => {
    await show();
    askProgress.mockImplementation(async () => {
      visibility = "hidden";
      return progress("complete", OLD);
    });
    await pass(60 * 60);
    expect(refresh).not.toHaveBeenCalled();
    expect(askProgress).toHaveBeenCalledOnce();
  });
});

describe("when it fails", () => {
  it.each([
    ["a read of it failed", () => refresh.mockResolvedValue(null)],
    ["the connection was lost", () => refresh.mockRejectedValue(new TypeError("Failed to fetch"))],
  ])("keeps the page that is there, with a sentence and a button, when %s", async (_, fail) => {
    await show();
    askProgress.mockResolvedValue(progress("complete", OLD));
    fail();
    const button = host.querySelector("button");
    await pass(5);
    expect(text()).toContain("Indexing");
    expect(host.querySelector("button")).toBe(button);
    expect(notice()).toEqual({ says: [FAILED], button: true });
    expect(said()).toBe(FAILED);
    await pass(60 * 60);
    expect(refresh).toHaveBeenCalledOnce();
    expect(askProgress).toHaveBeenCalledOnce();
  });

  const back = async () => { await turn("hidden"); await pass(10); await turn("visible"); };
  const online = async () => { await act(async () => { window.dispatchEvent(new Event("online")); await vi.advanceTimersByTimeAsync(0); }); };

  it.each([["back in the tab", back], ["back online", online]])("tries again %s, and goes on where it gets an answer", async (_, again) => {
    await show();
    askProgress.mockResolvedValue(null);
    await pass(60);
    expect(notice()).toEqual({ says: [FAILED], button: true });
    const asked = askProgress.mock.calls.length;
    // Still nothing: it stays as it is, and is not said twice.
    await again();
    expect(askProgress).toHaveBeenCalledTimes(asked + 1);
    await pass(5 * 60);
    expect(askProgress).toHaveBeenCalledTimes(asked + 1);
    expect(notice()).toEqual({ says: [FAILED], button: true });
    askProgress.mockResolvedValue(progress("indexing", YOUNG));
    await again();
    expect(text()).toContain("Oldest post indexed so far: December 1, 2026.");
    expect(notice()).toEqual({ says: [UPDATES], button: false });
    expect(said()).toBe(UPDATES);
    await pass(60);
    expect(askProgress.mock.calls.length).toBeGreaterThan(asked + 2);
  });

  it("reads the page again back in the tab when that is what failed", async () => {
    await show();
    askProgress.mockResolvedValue(progress("complete", OLD));
    await pass(5);
    expect(notice()!.says).toEqual([FAILED]);
    refresh.mockResolvedValue(DONE);
    await back();
    expect(text()).toContain("40 possible matches");
    expect(said()).toBe("40 matching posts.");
    expect(notice()).toBeNull();
  });

  it("lets a question or two go unanswered, and stops at the third in a row", async () => {
    await show();
    askProgress.mockResolvedValueOnce(null).mockResolvedValueOnce(null).mockResolvedValueOnce(progress("indexing")).mockResolvedValue(null);
    await pass(5 + 10 + 15 + 30 + 60);
    expect(notice()!.says).toEqual([UPDATES]);
    await pass(60);
    expect(notice()).toEqual({ says: [FAILED], button: true });
    const asked = askProgress.mock.calls.length;
    await pass(60 * 60);
    expect(askProgress).toHaveBeenCalledTimes(asked);
  });
});

describe("under a finger", () => {
  const click = (label: string, detail = 1) => {
    const button = [...host.querySelectorAll("button")].find((each) => each.textContent === label)!;
    button.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail }));
  };

  it("lets a tap go that comes right after the page changed, but not a key", async () => {
    const opened = vi.fn();
    await show();
    askProgress.mockResolvedValue(progress("complete", OLD));
    refresh.mockResolvedValue({ ...DONE, content: page("40 possible matches", <button onClick={opened}>Open Queue</button>) });
    await pass(5);
    click("Open Queue");
    expect(opened).not.toHaveBeenCalled();
    click("Open Queue", 0);
    expect(opened).toHaveBeenCalledOnce();
    await pass(0.5);
    click("Open Queue");
    expect(opened).toHaveBeenCalledTimes(2);
  });

  it("takes a tap at once when the page was read again and nothing changed", async () => {
    const opened = vi.fn();
    const same = () => page("Indexing", <button onClick={opened}>Open Queue</button>);
    await show([READING], same());
    askProgress.mockResolvedValue(progress("indexing", OLD));
    refresh.mockImplementation(async () => ({ content: same(), reading: [{ ...READING, oldest: OLD }], heard: heard("indexing true", "Indexing.") }));
    // The first time the date is new, a minute later nothing is.
    await pass(60);
    expect(refresh).toHaveBeenCalledTimes(1);
    await pass(60);
    expect(refresh).toHaveBeenCalledTimes(2);
    click("Open Queue");
    expect(opened).toHaveBeenCalledOnce();
  });

  it("leaves the page alone while the person reads on further down", async () => {
    await show();
    askProgress.mockResolvedValue(progress("complete", OLD));
    refresh.mockResolvedValue(DONE);
    const place = vi.spyOn(host.querySelector("[data-live-notice]")!, "getBoundingClientRect").mockReturnValue({ bottom: -1 } as DOMRect);
    await pass(5);
    expect(refresh).not.toHaveBeenCalled();
    place.mockReturnValue({ bottom: 200 } as DOMRect);
    await pass(10);
    expect(text()).toContain("40 possible matches");
  });

  it.each([
    ["on the button that stays", <button key="queue">Open Queue</button>, "Open Queue"],
    ["on the same words when the button is another one", <section key="new"><button>Reconnect</button><button>Open Queue</button></section>, "Open Queue"],
    ["on the page when the button is gone", <button key="other">Reconnect</button>, null],
  ])("keeps the focus %s", async (_, buttons, label) => {
    await show([READING], page("Indexing", <button key="queue">Open Queue</button>));
    host.querySelector("button")!.focus();
    askProgress.mockResolvedValue(progress("complete", OLD));
    refresh.mockResolvedValue({ ...DONE, content: page("Now", buttons) });
    await pass(5);
    expect(text()).toContain("Now");
    if (label) expect(document.activeElement!.textContent).toBe(label);
    else expect(document.activeElement).toBe(host.firstElementChild);
  });

  it("takes no focus that was elsewhere", async () => {
    await show();
    askProgress.mockResolvedValue(progress("complete", OLD));
    refresh.mockResolvedValue(DONE);
    await pass(5);
    expect(document.activeElement).toBe(document.body);
  });
});

it("asks again, from the start, after the server drew a page that had paused", async () => {
  await show();
  await pass(15 * 60);
  expect(notice()).toEqual({ says: [PAUSED], button: true });
  await pass(60 * 60);
  const asked = askProgress.mock.calls.length;
  await show([READING], page("Drawn again"));
  expect(notice()).toEqual({ says: [UPDATES], button: false });
  await pass(5);
  expect(askProgress).toHaveBeenCalledTimes(asked + 1);
  await pass(15 * 60 - 5);
  expect(askProgress).toHaveBeenCalledTimes(asked + 18);
  expect(notice()).toEqual({ says: [PAUSED], button: true });
});

it("forgives a missed question again after the server drew a page that had failed", async () => {
  await show();
  askProgress.mockResolvedValue(null);
  await pass(60);
  expect(notice()!.says).toEqual([FAILED]);
  await show([READING], page("Drawn again"));
  await pass(5);
  expect(notice()).toEqual({ says: [UPDATES], button: false });
});

it("follows a page the server drew again for another reason", async () => {
  await show();
  askProgress.mockResolvedValue(progress("complete", OLD));
  refresh.mockResolvedValue(null);
  await pass(5);
  expect(notice()!.says).toEqual([FAILED]);
  await show([READING], page("Drawn again"));
  expect(text()).toContain("Drawn again");
  expect(notice()).toEqual({ says: [UPDATES], button: false });
  refresh.mockResolvedValue(DONE);
  await pass(5);
  expect(text()).toContain("40 possible matches");
});

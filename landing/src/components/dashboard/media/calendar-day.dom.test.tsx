// @vitest-environment jsdom

import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { CalendarDay, type DayStory } from "./calendar-day";

it("reveals just the selected Story and keeps its Queue link, then clears the mark without stealing focus", () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const scroll = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const story: DayStory = {
    id: "one", ig_account_id: "a1", media_item_id: "photo", state: "scheduled",
    file_name: "same.jpg", schedule_slot_at: "2026-10-20T14:00:00Z", media_kind: "image",
    has_thumbnail: false, thumbnail_version: "v1",
  };
  const draw = (selectedStoryId?: string) => act(() => root.render(
    <>
      <button>Change account</button>
      <CalendarDay
        date="2026-10-20" tz="UTC" workspaceId="ws-1" closeHref="?month=2026-10"
        intents={[story, { ...story, id: "two", media_item_id: "other" }]} selectedStoryId={selectedStoryId}
        predicted={[]} repeating={[]} predictedCut={false} repeatingCut={false} truncatedAt={null}
      />
    </>,
  ));
  const previous = HTMLElement.prototype.scrollIntoView;
  HTMLElement.prototype.scrollIntoView = scroll;
  try {
    draw("two");
    const rows = host.querySelectorAll("li");
    expect(rows[0].textContent).not.toContain("Selected Story");
    const status = rows[1].lastElementChild;
    expect(status?.textContent).toContain("Selected Story");
    expect(status?.textContent).toContain("scheduled");
    expect(rows[1].querySelector("a")?.getAttribute("href")).toBe("/dashboard/queue#story-other-a1");
    expect(document.activeElement).toBe(rows[1]);
    expect(scroll.mock.contexts).toEqual([rows[1]]);
    draw("one");
    expect(document.activeElement).toBe(rows[0]);
    const chooser = host.querySelector("button")!;
    chooser.focus();
    draw();
    expect(host.textContent).not.toContain("Selected Story");
    expect(document.activeElement).toBe(chooser);
  } finally {
    act(() => root.unmount());
    host.remove();
    HTMLElement.prototype.scrollIntoView = previous;
    vi.unstubAllGlobals();
  }
});

/**
 * A SCROLLING <main> CONTAINS WHAT IT SCROLLS.
 *
 * The dashboard frame is one screen tall and only its <main> scrolls. An
 * element absolutely positioned inside <main> takes its nearest positioned
 * ancestor as its containing block; with none, it takes the page. It is then
 * laid out where it falls in <main>'s content but outside <main>'s clip, and
 * the window grows to reach it. On Settings › Publishing the native <select>
 * that Radix renders for a Select inside a <form> (the invite form's role)
 * sat 2,152px down an 877px window: a scrollbar onto blank page below the
 * frame. `sr-only` text far down a page does the same.
 *
 * `relative` on <main> makes it that containing block, so such an element is
 * clipped and scrolled with the content it belongs to. The public demo's
 * shell mirrors the frame and holds the same rule.
 *
 * WHAT THIS CANNOT SEE. It matches text and has no layout. It does not see a
 * page that opens a scroll container of its own without `relative`.
 *
 * AN UNREADABLE SOURCE IS A FAILURE, NEVER A SKIP.
 */

import { readFileSync } from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { describe, expect, it } from "vitest";

const SRC = path.dirname(fileURLToPath(import.meta.url));

/** The frames whose <main> is the one thing that scrolls. */
const FRAMES = ["app/(dashboard)/layout.tsx", "components/demo/demo-shell.tsx"];

/** The class list of a frame's one <main>, read from its source. */
function mainClasses(source: string): string[] {
  const mains = [...source.matchAll(/<main\b[^>]*\bclassName="([^"]*)"/g)];
  expect(mains, "exactly one <main> with a literal className").toHaveLength(1);
  return mains[0][1].split(/\s+/);
}

describe.each(FRAMES)("%s: the scrolling <main> is a containing block", (file) => {
  const source = readFileSync(path.join(SRC, file), "utf8");

  it("is the element that scrolls", () => {
    expect(mainClasses(source)).toContain("overflow-y-auto");
  });

  it("is positioned, so what is absolutely positioned inside it stays inside it", () => {
    expect(mainClasses(source)).toContain("relative");
  });
});

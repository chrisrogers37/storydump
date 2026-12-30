// @vitest-environment jsdom

import { readFileSync } from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { STORY, placed, storyFile } from "./story-file";

const TRANSIT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)), "../../../src/services/target/transit.py",
);

describe("the frame", () => {
  it("is the one Storydump posts", () => {
    const transit = readFileSync(TRANSIT, "utf8");
    expect(transit).toContain(`\nSTORY_WIDTH = ${STORY.width}\n`);
    expect(transit).toContain(`\nSTORY_HEIGHT = ${STORY.height}\n`);
  });

  it.each([
    ["a portrait photo", 1080, 1350, [0, 285, 1080, 1350]],
    ["one larger than the frame", 1440, 1800, [0, 285, 1080, 1350]],
    ["a square", 1080, 1080, [0, 420, 1080, 1080]],
    ["one taller than the frame", 1080, 2160, [60, 0, 960, 1920]],
    ["a small one, which is not enlarged", 640, 800, [220, 560, 640, 800]],
  ])("fits %s whole, in the middle", (_, width, height, box) => {
    expect(placed(width, height)).toEqual(box);
  });

  it.each([[1080, 1350], [2000, 1000], [640, 800], [1080, 2160]])("is covered by the copy behind a %i x %i photo", (width, height) => {
    const [left, top, wide, high] = placed(width, height, true);
    expect(Math.max(left, top)).toBe(0);
    expect(Math.min(wide - STORY.width, high - STORY.height)).toBe(0);
  });
});

describe("storyFile", () => {
  afterEach(() => vi.restoreAllMocks());

  function drawn(url = `data:image/jpeg;base64,${btoa("picture")}`) {
    const calls: unknown[][] = [];
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
      return { drawImage: (...args: unknown[]) => calls.push([this, ...args]) } as never;
    });
    const written = vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue(url);
    return { calls, written };
  }

  const photo = Object.defineProperties(document.createElement("img"), {
    naturalWidth: { value: 1080 }, naturalHeight: { value: 1350 },
  });

  it("is a JPEG whose name says nothing about the workspace", async () => {
    const { written } = drawn();
    const file = storyFile(photo);
    expect([file.name, file.type, await file.text()]).toEqual(["story.jpg", "image/jpeg", "picture"]);
    expect(written.mock.contexts[0]).toMatchObject(STORY);
    expect(written.mock.calls[0][0]).toBe("image/jpeg");
  });

  it("has the photo last, whole, over a copy that covers the frame", () => {
    const { calls, written } = drawn();
    storyFile(photo);
    const frame = written.mock.contexts[0];
    const inFrame = calls.filter(([canvas]) => canvas === frame);
    expect(inFrame).toHaveLength(2);
    expect(inFrame[0].slice(2)).toEqual([0, 0, 1080, 1920]);
    expect(inFrame[0][1]).toBeInstanceOf(HTMLCanvasElement);
    expect(inFrame[1].slice(1)).toEqual([photo, 0, 285, 1080, 1350]);
  });

  it("throws where the browser writes no picture, rather than hand over an empty one", () => {
    drawn("data:,");
    expect(() => storyFile(photo)).toThrow();
  });
});

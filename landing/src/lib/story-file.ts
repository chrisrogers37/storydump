/** The size of the picture Storydump posts: `STORY_WIDTH` and `STORY_HEIGHT` in `transit.py`. */
export const STORY = { width: 1080, height: 1920 } as const;

/**
 * Where a picture lies in the frame, in the middle of it, as left, top, width
 * and height: whole and never enlarged, or, with *cover*, over all of the frame.
 */
export function placed(width: number, height: number, cover = false): [number, number, number, number] {
  const fits = [STORY.width / width, STORY.height / height];
  const scale = cover ? Math.max(...fits) : Math.min(1, ...fits);
  const [wide, high] = [Math.round(width * scale), Math.round(height * scale)];
  return [Math.round((STORY.width - wide) / 2), Math.round((STORY.height - high) / 2), wide, high];
}

function canvas(shrink = 1) {
  const element = document.createElement("canvas");
  element.width = STORY.width / shrink;
  element.height = STORY.height / shrink;
  const context = element.getContext("2d")!;
  context.imageSmoothingQuality = "high";
  return { element, context };
}

/**
 * *photo*, already loaded on the page, as the picture Storydump would post
 * (`transit.story_transformation`): whole, over a blurred copy of itself that
 * fills the rest. Built here and at once: nothing is asked for, kept or awaited.
 */
export function storyFile(photo: HTMLImageElement): File {
  const { naturalWidth, naturalHeight } = photo;
  // Made tiny and large again, for Safari's canvas may have no blur of its own.
  const blur = canvas(40);
  blur.context.drawImage(photo, ...placed(naturalWidth, naturalHeight, true).map((n) => n / 40) as [number, number, number, number]);
  const frame = canvas();
  frame.context.drawImage(blur.element, 0, 0, STORY.width, STORY.height);
  frame.context.drawImage(photo, ...placed(naturalWidth, naturalHeight));
  const [, picture] = frame.element.toDataURL("image/jpeg", 0.95).split(",");
  if (!picture) throw new Error("the browser drew no picture");
  const bytes = Uint8Array.from(atob(picture), (character) => character.charCodeAt(0));
  return new File([bytes], "story.jpg", { type: "image/jpeg" });
}

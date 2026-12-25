"use client";

import { useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Share } from "lucide-react";
import { Button } from "@/components/ui/button";
import { storyFile } from "@/lib/story-file";

/**
 * Whether this is a phone or tablet whose browser hands a photo to other apps. Some
 * computers can too, but have no Instagram app to hand it to.
 */
const canShare = () =>
  navigator.canShare?.({ files: [new File([], "story.jpg", { type: "image/jpeg" })] }) === true &&
  window.matchMedia("(pointer: coarse)").matches;
const subscribe = () => () => {};

/** The photo of the row or the dialog that *button* stands in, as a file; null without one that has loaded. */
function photoBeside(button: HTMLElement): File | null {
  const photo = button.closest('li, [role="dialog"]')?.querySelector("img");
  try {
    return photo?.naturalWidth ? storyFile(photo) : null;
  } catch {
    return null;
  }
}

/**
 * Opens the phone's own share sheet with a Story's photo, for a person who posts
 * it by hand. What Instagram does with it is Instagram's, so no word here
 * promises it.
 */
export function SharePhoto({ posted, children }: {
  /** The button that says a person posted it, in words. */
  posted: string;
  /** How to save the photo: stands here where a browser can't share it, and after a try that failed. */
  children: ReactNode;
}) {
  const possible = useSyncExternalStore(subscribe, canShare, () => false);
  const [went, setWent] = useState<"open" | "failed" | null>(null);
  const ready = useRef<File | null>(null);
  if (!possible) return children;

  const share = async (file: File | null) => {
    ready.current = null;
    if (!file) return setWent("failed");
    try {
      // An empty title and no text: with either, Instagram has offered fewer places for the photo.
      await navigator.share({ files: [file], title: "" });
    } catch (error) {
      const { name } = error as DOMException;
      if (name === "InvalidStateError") return; // A second tap: the sheet is open already.
      if (name !== "AbortError") return setWent("failed");
    }
    // Also when the sheet was closed: a browser may not know what the other app did.
    setWent("open");
  };

  return (
    <div className="mt-1 space-y-1">
      <Button
        type="button"
        size="sm"
        variant="outline"
        // The tap counts for a few seconds from when the finger lifts. A slow phone draws the picture before that.
        onPointerDown={(event) => { ready.current = photoBeside(event.currentTarget); }}
        onClick={(event) => void share(ready.current ?? photoBeside(event.currentTarget))}
      >
        <Share aria-hidden />
        Share
      </Button>
      {/* On the page before its words: a screen reader often misses a line that is added together with them. */}
      <p role="status" className="text-xs text-muted-foreground">
        {went === "open" && `If you posted it, choose ${posted}.`}
      </p>
      {went === "failed" && (
        <div role="alert">
          <p className="text-xs text-destructive">That didn’t work.</p>
          {children}
        </div>
      )}
    </div>
  );
}

"use client";

import { useRef, useState, type ReactNode } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { mediaTile } from "@/components/dashboard/media/media-tile";
import { accountLabel, type Intent, type RowAction, type TapAction } from "@/lib/intents";
import { isPastPostsMedia } from "@/lib/past-posts-media";
import { thumbnailFor } from "@/lib/thumbnails";
import { cn } from "@/lib/utils";

const BESIDE_APPROVE = ["mark_posted", "skip", "reject"] as const;

/**
 * An old Instagram photo that a person posts by hand. It arrives in full size, so
 * it is the one picture to save from here: Drive's is a small preview, and a
 * video's is a still.
 */
export function isPhotoToSave(intent: Intent, actions: RowAction[]): boolean {
  return isPastPostsMedia(intent) && intent.media_kind !== "video" &&
    actions.includes("mark_posted") && !actions.includes("approve");
}

/**
 * A Queue row's picture (`children`), and over it the button that opens it: the
 * photo whole, as large as the dialog allows, with the Story's buttons under
 * it. Without a picture there is nothing to open.
 *
 * Nothing may lie on the opened photo: a phone saves it by touching and holding.
 */
export function StoryViewer({ intent, workspaceId, actions, lever, onAction, children }: {
  intent: Intent;
  workspaceId: string | null;
  /** The row's levers. Approve, Posted myself, Skip and Reject also stand under the photo. */
  actions: RowAction[];
  /** Draws one of them, as in the row. */
  lever: (action: (typeof BESIDE_APPROVE)[number] | "approve", act: (action: TapAction) => void) => ReactNode;
  onAction: (action: TapAction) => void;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [missing, setMissing] = useState(false);
  const shownAt = useRef(0);
  // The second tap of a double tap on the small photo lands on one of the dialog's buttons, or beside it.
  const justOpened = () => performance.now() - shownAt.current < 400;
  const approves = actions.includes("approve");
  const others = BESIDE_APPROVE.filter((action) => actions.includes(action));
  // The row says how a tap went, so the photo goes first.
  const act = (action: TapAction) => {
    setOpen(false);
    onAction(action);
  };
  const caption = intent.media_kind === "video"
    ? "Still from the video."
    : isPastPostsMedia(intent) ? null : "Small preview.";

  return (
    <div className="group/photo relative shrink-0">
      {children}
      {thumbnailFor(intent, workspaceId) && (
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            {/* Away where an Instagram picture failed: its Retry lies under here. */}
            <button
              type="button"
              aria-label={`View ${intent.file_name}`}
              className="pointer-coarse:tap-area absolute inset-0 cursor-zoom-in rounded-md focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:outline-hidden group-has-data-[preview-phase=failed]/photo:hidden"
            />
          </DialogTrigger>
          <DialogContent
            onOpenAutoFocus={(event) => {
              // Not a button, which a key still down from opening would press.
              event.preventDefault();
              (event.currentTarget as HTMLElement).focus();
              shownAt.current = performance.now();
            }}
            onPointerDownOutside={(event) => { if (justOpened()) event.preventDefault(); }}
          >
            <DialogHeader>
              <DialogTitle className="truncate">{intent.file_name}</DialogTitle>
              <DialogDescription className="truncate">{accountLabel(intent)}</DialogDescription>
            </DialogHeader>
            <div>
              {mediaTile({
                media: intent,
                workspaceId,
                // The window's height less what stands around the photo: 4:5 where that fits.
                box: cn(
                  "aspect-4/5 max-h-[calc(100dvh-17rem)] min-h-40 w-full rounded-md [&_img]:object-contain",
                  approves && "max-sm:max-h-[calc(100dvh-20rem)]",
                ),
                glyph: "h-8 w-8",
                badge: false,
                layout: "card",
                onUnavailableChange: setMissing,
              })}
              {!missing && caption && <p className="mt-1 text-xs text-muted-foreground">{caption}</p>}
              {!missing && isPhotoToSave(intent, actions) && (
                <p className="mt-1 hidden text-sm pointer-coarse:block">Touch and hold the photo to save it.</p>
              )}
            </div>
            {others.length > 0 && (
              <DialogFooter onClickCapture={(event) => { if (justOpened()) event.stopPropagation(); }}>
                <div className="flex flex-wrap gap-2 *:grow">{others.map((action) => lever(action, act))}</div>
                {approves && lever("approve", act)}
              </DialogFooter>
            )}
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

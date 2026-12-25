"use client";

import { useRef, useState, type ReactNode } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { mediaTile } from "@/components/dashboard/media/media-tile";
import { isPastPostsMedia } from "@/lib/past-posts-media";
import { thumbnailFor, type ThumbnailMedia } from "@/lib/thumbnails";
import { cn } from "@/lib/utils";

type Photo = {
  media: ThumbnailMedia;
  workspaceId: string | null;
  /** The picture, where the page already has it. Without it, it is asked for. */
  src?: string;
  /** The box, where it differs: a lower `max-h` for what stands under the photo. */
  photoClass?: string;
  /** Stands under the photo, for as long as there is one. */
  note?: ReactNode;
};

/** The photo itself: whole, as large as the dialog allows, and what it is when it isn't the file. */
function LargePhoto({ media, workspaceId, src, photoClass, note }: Photo) {
  const [missing, setMissing] = useState(false);
  // The window's height less what stands around the photo: 4:5 where that fits.
  const box = cn(
    "aspect-4/5 max-h-[calc(100dvh-17rem)] min-h-40 w-full rounded-md [&_img]:object-contain",
    photoClass,
  );
  const shown = !missing && (src ?? thumbnailFor(media, workspaceId)) !== null;
  const caption = media.media_kind === "video"
    ? "Still from the video."
    : isPastPostsMedia(media) ? null : "Small preview.";
  return (
    <div>
      {src ? (
        <div className={cn("overflow-hidden bg-muted", box)}>
          {/* A plain img: the picture is in the page already. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt={media.file_name} className="h-full w-full" />
        </div>
      ) : mediaTile({
        media, workspaceId, box, glyph: "h-8 w-8", badge: false, layout: "card", onUnavailableChange: setMissing,
      })}
      {shown && caption && <p className="mt-1 text-xs text-muted-foreground">{caption}</p>}
      {shown && note}
    </div>
  );
}

/**
 * The button that lies over a small photo, and the photo it opens: whole, with
 * whose it is above it and `children`, its buttons, under it. The Queue's rows
 * and the Library's cards open theirs with it.
 *
 * Nothing may lie on the opened photo: a phone saves it by touching and holding.
 */
export function PhotoViewer({ by, buttonClass, open, onOpenChange, children, ...photo }: Photo & {
  /** The line under the name: the account, or where the photo is from. */
  by: string;
  buttonClass?: string;
  /** For a caller that closes it itself. Without them it opens and closes on its own. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  children?: ReactNode;
}) {
  const shownAt = useRef(0);
  // The second tap of a double tap on the small photo lands on one of the dialog's buttons, or beside it.
  const justOpened = () => performance.now() - shownAt.current < 400;
  const { file_name } = photo.media;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <button
          type="button"
          aria-label={`View ${file_name}`}
          className={cn(
            "absolute inset-0 cursor-zoom-in focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-hidden",
            buttonClass,
          )}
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
        onClickCapture={(event) => { if (justOpened()) event.stopPropagation(); }}
      >
        <DialogHeader>
          <DialogTitle className="truncate">{file_name}</DialogTitle>
          <DialogDescription className="truncate">{by}</DialogDescription>
        </DialogHeader>
        <LargePhoto {...photo} />
        {children}
      </DialogContent>
    </Dialog>
  );
}

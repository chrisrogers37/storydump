"use client";

import { useState, type ReactNode } from "react";
import { DialogFooter } from "@/components/ui/dialog";
import { PhotoViewer } from "@/components/dashboard/media/photo-viewer";
import { accountLabel, type Intent, type RowAction, type TapAction } from "@/lib/intents";
import { isPastPostsMedia } from "@/lib/past-posts-media";
import { thumbnailFor } from "@/lib/thumbnails";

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
 * A Queue row's picture (`children`), and over it the button that opens it
 * (`PhotoViewer`), with the Story's buttons under the photo. Without a picture
 * there is nothing to open.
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
  const approves = actions.includes("approve");
  const others = BESIDE_APPROVE.filter((action) => actions.includes(action));
  // The row says how a tap went, so the photo goes first.
  const act = (action: TapAction) => {
    setOpen(false);
    onAction(action);
  };

  return (
    <div className="group/photo relative shrink-0">
      {children}
      {thumbnailFor(intent, workspaceId) && (
        <PhotoViewer
          media={intent}
          workspaceId={workspaceId}
          by={accountLabel(intent)}
          open={open}
          onOpenChange={setOpen}
          // Away where an Instagram picture failed: its Retry lies under here.
          buttonClass="pointer-coarse:tap-area rounded-md focus-visible:ring-offset-2 group-has-data-[preview-phase=failed]/photo:hidden"
          photoClass={approves ? "max-sm:max-h-[calc(100dvh-20rem)]" : undefined}
          note={isPhotoToSave(intent, actions) && (
            <p className="mt-1 hidden text-sm pointer-coarse:block">Touch and hold the photo to save it.</p>
          )}
        >
          {others.length > 0 && (
            <DialogFooter>
              <div className="flex flex-wrap gap-2 *:grow">{others.map((action) => lever(action, act))}</div>
              {approves && lever("approve", act)}
            </DialogFooter>
          )}
        </PhotoViewer>
      )}
    </div>
  );
}

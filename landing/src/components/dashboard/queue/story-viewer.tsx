"use client";

import { useState, type ReactNode } from "react";
import { DialogFooter } from "@/components/ui/dialog";
import { PhotoViewer } from "@/components/dashboard/media/photo-viewer";
import { DriveFile } from "@/components/dashboard/queue/drive-file";
import { SharePhoto } from "@/components/dashboard/queue/share-photo";
import { accountLabel, actionLabel, type Intent, type RowAction, type TapAction } from "@/lib/intents";
import { isPastPostsMedia } from "@/lib/past-posts-media";
import { thumbnailFor } from "@/lib/thumbnails";

const BESIDE_APPROVE = ["mark_posted", "skip", "reject"] as const;

/**
 * Where a person posts the Story: the button that says it was posted, in words.
 * Null where the Queue offers Approve or Post again, which a Story with a link
 * never has.
 */
function byHand(intent: Intent, actions: RowAction[]): string | null {
  if (actions.includes("approve") || actions.includes("retry")) return null;
  if (actions.includes("mark_posted")) return actionLabel("mark_posted", intent);
  return actions.includes("resolve_posted") && intent.not_posted_line ? actionLabel("resolve_posted", intent) : null;
}

/**
 * The same button, for a photo that a person takes from here to post it. An old
 * Instagram photo is the one picture to take, for it arrives in full size: Drive's
 * is a small preview, and a video's is a still.
 */
export function postedByHand(intent: Intent, actions: RowAction[]): string | null {
  return isPastPostsMedia(intent) && intent.media_kind !== "video" ? byHand(intent, actions) : null;
}

/** And where the file is, for a Drive item that a person posts. */
export function driveFile(intent: Intent, actions: RowAction[]): ReactNode {
  return intent.drive_file_ref && byHand(intent, actions) !== null
    ? <DriveFile name={intent.file_name} folder={intent.drive_folder_name} fileRef={intent.drive_file_ref} /> : null;
}

/**
 * A Queue row's picture (`children`), and over it the button that opens it
 * (`PhotoViewer`), with the Story's buttons under the photo. Without a picture
 * there is nothing to open.
 */
export function StoryViewer({ intent, workspaceId, actions, lever, onAction, children }: {
  intent: Intent;
  workspaceId: string | null;
  /** The row's levers. Approve, Posted myself, Skip and Reject also stand under the photo, and what `postedByHand` names. */
  actions: RowAction[];
  /** Draws one of them, as in the row. */
  lever: (action: (typeof BESIDE_APPROVE)[number] | "approve" | "resolve_posted", act: (action: TapAction) => void) => ReactNode;
  onAction: (action: TapAction) => void;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const approves = actions.includes("approve");
  const posted = postedByHand(intent, actions);
  const others = posted !== null && actions.includes("resolve_posted")
    ? ["resolve_posted" as const]
    : BESIDE_APPROVE.filter((action) => actions.includes(action));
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
          note={posted !== null ? (
            <SharePhoto posted={posted}>
              <p className="mt-1 hidden text-sm pointer-coarse:block">Touch and hold the photo to save it.</p>
            </SharePhoto>
          ) : driveFile(intent, actions)}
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

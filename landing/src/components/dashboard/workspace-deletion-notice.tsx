"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { restoreDeadlineCopy } from "@/lib/workspace-deletion";
import { leaveLibrary } from "./media/library-history";

const RESTORE_HREF = "/dashboard/settings?tab=workspace";

/**
 * What every page of a workspace being deleted says first, drawn by the page
 * scope. The card with Restore adds what the delete does.
 *
 * Deleting cancels each Story that still waits, but one the worker has taken
 * up is finished (`offboarding.drain`): the one exception to "nothing new".
 * Only an owner can restore, so only an owner is shown the way, except on the
 * Workspace tab, which has the button itself.
 */
export function WorkspaceDeletionNotice({ role, deadline }: {
  role: WorkspaceContext["role"];
  /** `restoreDeadline`'s words. */
  deadline: string | null;
}) {
  const isOwner = role === "owner";
  const onWorkspaceTab = useSearchParams()?.get("tab") === "workspace";
  return (
    <Notice className="space-y-3">
      <p>
        <strong>This workspace is being deleted.</strong> Nothing new is posted, except a Story that was already on
        its way. {isOwner ? "You" : "Its owner"} can restore it {restoreDeadlineCopy(deadline)}.
      </p>
      {isOwner && !onWorkspaceTab && (
        <Button variant="outline" size="sm" asChild>
          <Link href={RESTORE_HREF} onNavigate={leaveLibrary(RESTORE_HREF)}>Open Workspace settings</Link>
        </Button>
      )}
    </Notice>
  );
}

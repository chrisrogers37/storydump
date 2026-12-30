"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { CreateWorkspaceForm } from "./create-workspace-form";

/**
 * The create form under the list of workspaces: folded away for someone here
 * to switch, open for someone with none. The page is read again once a
 * workspace exists, while the form's next step stands in this fold, so an
 * empty list opens it and a list that fills never closes it.
 *
 * Deliberately NOT a card. Given the same border, radius and background as the
 * list above it, this reads as a third workspace whose name has not loaded,
 * or as an empty text field. Both are worse than plain text: the control has
 * to be legible as an action, and the cheapest way to make it one is to stop
 * it looking like the data. Its 44px to tap are padding that takes up no room.
 */
export function NewWorkspace({ hasNone }: { hasNone: boolean }) {
  const [open, setOpen] = useState(false);
  if (hasNone && !open) setOpen(true);
  return (
    <details open={open} className="group">
      <summary className="-my-3 inline-flex cursor-pointer list-none items-center gap-1.5 py-3 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground">
        <Plus className="h-4 w-4 transition-transform group-open:rotate-45" aria-hidden />
        New workspace
      </summary>
      <div className="pt-4">
        <CreateWorkspaceForm refreshOnCreate />
      </div>
    </details>
  );
}

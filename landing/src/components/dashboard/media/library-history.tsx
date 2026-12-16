"use client";

import { useLayoutEffect } from "react";
import { LIBRARY_PATH } from "@/lib/library-query";
import { isSelectedWorkspace } from "@/lib/workspace-selection";

export const LIBRARY_ENTRY_KEY = "storydumpLibrary";

/**
 * Library finishes its first read by replacing the current URL with the
 * snapshot cursor. That replacement can cancel a slower client navigation.
 * Follow the link as a document until the snapshot has marked this entry.
 * Next calls onNavigate only for an ordinary same-tab activation.
 */
export function leaveLibrary(href: string) {
  return (event: { preventDefault: () => void }) => {
    if (window.location.pathname !== LIBRARY_PATH || href === LIBRARY_PATH ||
        window.history.state?.[LIBRARY_ENTRY_KEY]) return;
    event.preventDefault();
    window.location.assign(href);
  };
}

// Same-document Back fires no persisted pageshow. Listen from the dashboard
// layout even when the pathname stays the same, since the router can restore
// a cached Library with different filters as well as return from Calendar.
export function LibraryHistory() {
  useLayoutEffect(() => {
    let reloading = false;
    function restore(event: PopStateEvent) {
      const workspaceId = event.state?.[LIBRARY_ENTRY_KEY]?.workspaceId;
      if (location.pathname !== LIBRARY_PATH || typeof workspaceId !== "string" ||
          !isSelectedWorkspace(document.cookie, workspaceId)) return;

      // The browser has restored the visited URL, including its cursor.
      // Take over only this traversal before Next can reveal the old cards.
      event.stopImmediatePropagation();
      if (reloading) return;
      reloading = true;
      location.reload();
    }
    window.addEventListener("popstate", restore, true);
    return () => window.removeEventListener("popstate", restore, true);
  }, []);
  return null;
}

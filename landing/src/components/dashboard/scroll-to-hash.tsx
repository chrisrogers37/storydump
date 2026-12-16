"use client";

import { useEffect } from "react";
import { APPROVALS_ID, focusSettingsHeading, fragmentTarget, POSTING_MIX_ID } from "@/lib/fragment-scroll";

/** Handles the Settings landmarks on arrival and hash-only Back/Forward. */
export function ScrollToHash({ target }: { target?: string }) {
  useEffect(() => {
    if (target) {
      focusSettingsHeading(target, document);
      return;
    }

    const focusHash = () => {
      const id = fragmentTarget(window.location.hash);
      if (id === POSTING_MIX_ID || id === APPROVALS_ID) focusSettingsHeading(id, document);
    };

    focusHash();
    window.addEventListener("hashchange", focusHash);
    return () => window.removeEventListener("hashchange", focusHash);
  }, [target]);
  return null;
}

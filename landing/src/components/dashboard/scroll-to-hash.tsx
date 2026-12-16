"use client";

import { useContext, useEffect, useRef } from "react";
import { PortalScope } from "@/components/ui/portal-scope";
import { APPROVALS_ID, focusSettingsHeading, fragmentTarget, POSTING_MIX_ID, TELEGRAM_ID } from "@/lib/fragment-scroll";

/** Handles the Settings landmarks on arrival and hash-only Back/Forward. */
export function ScrollToHash({ target }: { target?: string }) {
  const held = useContext(PortalScope)?.held ?? false;
  const focused = useRef<string | null>(null);
  useEffect(() => {
    if (!target) focused.current = null;
    else if (!held && focused.current !== target && focusSettingsHeading(target, document)) focused.current = target;
  }, [target, held]);

  useEffect(() => {
    if (target) return;
    const focusHash = () => {
      const id = fragmentTarget(window.location.hash);
      if (id === POSTING_MIX_ID || id === APPROVALS_ID || id === TELEGRAM_ID) focusSettingsHeading(id, document);
    };

    focusHash();
    window.addEventListener("hashchange", focusHash);
    return () => window.removeEventListener("hashchange", focusHash);
  }, [target]);
  return null;
}

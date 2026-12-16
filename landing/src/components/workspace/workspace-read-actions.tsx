"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { isSelectedWorkspace } from "@/lib/workspace-selection";

function selectionIsCurrent(workspaceId: string) {
  try {
    return isSelectedWorkspace(document.cookie, workspaceId);
  } catch {
    return false;
  }
}

export function WorkspaceReadActions({
  workspaceId, actions, children, navigateInPlace,
}: {
  workspaceId: string;
  actions: readonly { href: string; label: string }[];
  children: ReactNode;
  navigateInPlace?: { href: string; open: () => void };
}) {
  const [stale, setStale] = useState(false);

  useEffect(() => {
    function check() {
      // After a mismatch this render is stale, even if another tab switches back.
      if (!selectionIsCurrent(workspaceId)) setStale(true);
    }
    check();
    window.addEventListener("focus", check);
    window.addEventListener("pageshow", check);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.removeEventListener("focus", check);
      window.removeEventListener("pageshow", check);
      document.removeEventListener("visibilitychange", check);
    };
  }, [workspaceId]);

  if (stale) {
    return (
      <div className="space-y-2">
        <p role="status">We can’t confirm the selected workspace. Choose where you want to continue.</p>
        <Button asChild size="sm"><a href="/workspaces">Choose workspace</a></Button>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {children}
      <div className="flex flex-wrap gap-2">
        {actions.map(({ href, label }, index) => (
          <Button
            key={href}
            type="button"
            size="sm"
            variant={index === 0 ? "default" : "outline"}
            data-mix-leave={navigateInPlace?.href !== href || undefined}
            // Same-tab activation checks the selection again, including after Back.
            onClick={() => {
              if (!selectionIsCurrent(workspaceId)) setStale(true);
              else if (navigateInPlace?.href === href) navigateInPlace.open();
              else window.location.assign(href);
            }}
            className="h-auto max-w-full whitespace-normal py-1.5 text-left"
          >
            {label}
          </Button>
        ))}
      </div>
    </div>
  );
}

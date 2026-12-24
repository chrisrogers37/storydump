"use client";

import Link from "next/link";
import { ChevronDown, ChevronsUpDown, CircleUserRound } from "lucide-react";
import type { SessionUser } from "@/lib/session";
import { workspaceRoleLabels, type WorkspaceContext } from "@/lib/workspace-context";
import { SignInSessions } from "./settings/sign-in-sessions-card";
import { SignOutButton } from "@/components/auth/sign-out-button";

// WebKit can blur the summary without focusing the button being pressed.
// Dismiss on an outside press or focus so that click can still reach the button.
function dismissOutside(menu: HTMLDetailsElement | null) {
  if (!menu) return;
  function dismiss(event: Event) {
    if (menu?.open && event.target instanceof Node && !menu.contains(event.target)) menu.open = false;
  }
  document.addEventListener("pointerdown", dismiss, true);
  document.addEventListener("focusin", dismiss, true);
  return () => {
    document.removeEventListener("pointerdown", dismiss, true);
    document.removeEventListener("focusin", dismiss, true);
  };
}

export function DashboardHeader({ user, workspace }: {
  user: Pick<SessionUser, "displayName" | "email" | "isOps"> | null;
  workspace?: WorkspaceContext | null;
}) {
  return (
    <header className="relative z-10 flex min-h-14 shrink-0 items-center justify-between gap-2 border-b bg-card px-3 py-2 sm:px-4 lg:min-h-16 lg:px-9">
      <div className="flex min-w-0 items-center gap-2">
        {/* Leave the document so Back runs the page guards or the persisted
            pageshow check, even if the chooser missed its final session read. */}
        <a
          href="/workspaces"
          aria-label={workspace ? `Switch workspace, current workspace ${workspace.name}, role ${workspaceRoleLabels[workspace.role]}` : undefined}
          className="flex min-w-0 items-center gap-2.5 rounded-lg py-0.5 text-sm font-semibold hover:underline focus-visible:ring-2 focus-visible:ring-ring"
        >
          {workspace ? (
            <>
              <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-xl bg-tap/15 text-base font-bold text-tap-ink">
                {Array.from(workspace.name.trim())[0]?.toUpperCase()}
              </span>
              <span className="min-w-0">
                <span className="block wrap-anywhere leading-tight">{workspace.name}</span>
                <span className="block text-xs font-normal text-muted-foreground">{workspaceRoleLabels[workspace.role]}</span>
              </span>
              <ChevronsUpDown className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            </>
          ) : "Switch workspace"}
        </a>
      </div>

      <details
        ref={dismissOutside}
        className="relative shrink-0"
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !event.currentTarget.open) return;
          event.preventDefault();
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus();
        }}
      >
        <summary className="flex cursor-pointer list-none items-center gap-1 rounded-md px-2 py-2 text-sm font-medium focus-visible:ring-2 focus-visible:ring-ring">
          <CircleUserRound className="size-5 sm:mr-1" aria-hidden />
          <span className="sr-only sm:not-sr-only">Account</span>
          <ChevronDown className="size-3.5" aria-hidden />
        </summary>
        <div className="absolute right-0 z-20 mt-2 flex max-h-[75dvh] w-72 max-w-[90vw] flex-col gap-4 overflow-y-auto rounded-xl border bg-card p-4 text-sm shadow-md">
          {user && (
            <p className="wrap-anywhere text-muted-foreground">
              {user.displayName && <span className="block text-foreground">{user.displayName}</span>}
              {user.email}
            </p>
          )}
          {user?.isOps && <Link href="/ops" className="font-medium hover:underline">Operator area</Link>}
          {user && <SignInSessions />}
          <SignOutButton className="text-left text-muted-foreground hover:text-foreground" />
        </div>
      </details>
    </header>
  );
}

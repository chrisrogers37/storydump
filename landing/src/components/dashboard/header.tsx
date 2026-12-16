"use client";

import Link from "next/link";
import { ChevronDown } from "lucide-react";
import type { SessionUser } from "@/lib/session";
import { workspaceRoleLabels, type WorkspaceContext } from "@/lib/workspace-context";
import { NavDrawer } from "@/components/dashboard/nav-drawer";
import { SignOutButton } from "@/components/auth/sign-out-button";

export function DashboardHeader({ user, workspace }: {
  user: Pick<SessionUser, "displayName" | "email" | "isOps"> | null;
  workspace?: WorkspaceContext | null;
}) {
  return (
    <header className="relative z-10 flex min-h-14 shrink-0 items-center justify-between gap-2 border-b bg-card px-3 py-2 sm:px-4 lg:px-6">
      <div className="flex min-w-0 items-center gap-2">
        <NavDrawer workspace={workspace ?? undefined} />
        {/* Leave the document so Back runs the page guards or the persisted
            pageshow check, even if the chooser missed its final session read. */}
        <a
          href="/workspaces"
          aria-label={workspace ? `Switch workspace, current workspace ${workspace.name}, role ${workspaceRoleLabels[workspace.role]}` : undefined}
          className="min-w-0 rounded-md text-sm font-medium hover:underline focus-visible:ring-2 focus-visible:ring-ring"
        >
          {workspace ? (
            <>
              <span className="line-clamp-2 wrap-anywhere leading-tight">{workspace.name}</span>
              <span className="block text-xs text-muted-foreground">{workspaceRoleLabels[workspace.role]}</span>
            </>
          ) : "Switch workspace"}
        </a>
      </div>

      <details
        className="relative shrink-0"
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !event.currentTarget.open) return;
          event.preventDefault();
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus();
        }}
      >
        <summary className="flex cursor-pointer list-none items-center gap-1 rounded-md px-2 py-2 text-sm font-medium focus-visible:ring-2 focus-visible:ring-ring">
          Account <ChevronDown className="h-3.5 w-3.5" aria-hidden />
        </summary>
        <div className="absolute right-0 z-20 mt-2 flex w-48 flex-col gap-3 rounded-md border bg-card p-3 text-sm shadow-md">
          {user && <span className="wrap-anywhere text-muted-foreground">{user.displayName || user.email}</span>}
          {user?.isOps && <Link href="/ops" className="font-medium hover:underline">Operator area</Link>}
          <SignOutButton className="text-left text-muted-foreground hover:text-foreground" />
        </div>
      </details>
    </header>
  );
}

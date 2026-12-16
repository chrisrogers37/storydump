"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { notifyWorkspaceSelection, selectVerifiedWorkspace, watchWorkspaceSession } from "@/lib/workspace-context-client";
import { workspaceRoleLabels, workspaceStateLabels } from "@/lib/workspace-context";
import type { Workspace } from "@/lib/workspaces";

export function WorkspaceList({ workspaces, activeId, userId }: {
  workspaces: Workspace[];
  activeId: string | null;
  userId: string;
}) {
  const router = useRouter();
  const [selecting, setSelecting] = useState<string | null>(null);
  const [error, setError] = useState(false);
  const [refreshing, startRefresh] = useTransition();
  const inFlight = useRef<AbortController | null>(null);
  const watcher = useRef<ReturnType<typeof watchWorkspaceSession> | null>(null);

  useEffect(() => {
    const subscription = watchWorkspaceSession((source) => {
      if (source === "focus" && inFlight.current) return;
      // Back or another tab can supersede a selection still being verified.
      inFlight.current?.abort();
      inFlight.current = null;
      setSelecting(null);
      startRefresh(() => {
        setError(false);
        router.refresh();
      });
    });
    watcher.current = subscription;
    return () => {
      inFlight.current?.abort();
      watcher.current = null;
      subscription.close();
    };
  }, [router]);

  async function select(id: string) {
    if (inFlight.current) return;
    const attempt = new AbortController();
    inFlight.current = attempt;
    setSelecting(id);
    setError(false);
    const verified = await selectVerifiedWorkspace(id, userId, {
      signal: attempt.signal,
      onSelected() {
        notifyWorkspaceSelection(watcher.current);
        // A POST already sent can finish after Back refreshed this list.
        if (watcher.current && attempt.signal.aborted) router.refresh();
      },
    });
    if (attempt.signal.aborted) return;
    if (verified) {
      // The fresh dashboard reads its own membership. No old task follows.
      window.location.assign(new URL("/dashboard", window.location.origin));
      return;
    }
    setError(true);
    setSelecting(null);
    inFlight.current = null;
  }

  const nameCounts = new Map<string, number>();
  const normalized = (name: string) => name.trim().toLowerCase().replace(/\s+/g, " ");
  for (const { name } of workspaces) {
    const key = normalized(name);
    nameCounts.set(key, (nameCounts.get(key) ?? 0) + 1);
  }

  return (
    <div className="space-y-3">
      <ul className="divide-y rounded-lg border bg-card shadow-sm">
        {workspaces.map((workspace) => {
          const role = workspaceRoleLabels[workspace.role];
          const state = workspaceStateLabels[workspace.state];
          const current = !selecting && !error && !refreshing && workspace.id === activeId;
          const duplicate = (nameCounts.get(normalized(workspace.name)) ?? 0) > 1;
          const labels = (
            <>
              <span className="min-w-0 wrap-anywhere font-medium">{workspace.name}</span>
              <span className="shrink-0 text-sm text-muted-foreground">{role}</span>
              {workspace.state !== "active" && <span className="shrink-0 text-sm text-muted-foreground">{state}</span>}
              {current && <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs">Current</span>}
            </>
          );
          const action = {
            opening: selecting === workspace.id,
            disabled: selecting !== null,
            onOpen: () => void select(workspace.id),
          };
          return (
            <li key={workspace.id}>
              {duplicate ? (
                <details className="space-y-2 p-4">
                  <summary className="cursor-pointer space-x-2" aria-label={`Inspect ${workspace.name}, ${role}, ${state}${current ? ", current workspace" : ""}`}>
                    {labels}
                  </summary>
                  <p className="text-sm text-muted-foreground">More than one workspace has this name. Check the reference before opening.</p>
                  <p className="wrap-anywhere font-mono text-xs text-muted-foreground">Workspace reference {workspace.id}</p>
                  <WorkspaceOpenButton
                    {...action}
                    className="inline-flex items-center gap-2 rounded px-1 text-sm font-medium underline disabled:opacity-60"
                    label={`Open ${workspace.name}, ${role}, reference ${workspace.id}`}
                  >
                    Open this workspace
                  </WorkspaceOpenButton>
                </details>
              ) : (
                <WorkspaceOpenButton
                  {...action}
                  className="flex w-full flex-wrap items-center gap-2 p-4 text-left hover:bg-muted/50 disabled:opacity-60"
                  label={`Open ${workspace.name}, ${role}, ${state}${current ? ", current workspace" : ""}`}
                >
                  {labels}
                </WorkspaceOpenButton>
              )}
            </li>
          );
        })}
      </ul>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          We couldn’t verify that selection. <a href="/workspaces" className="underline">Reload your workspaces</a> and try again.
        </p>
      )}
    </div>
  );
}

function WorkspaceOpenButton({ opening, disabled, onOpen, className, label, children }: {
  opening: boolean;
  disabled: boolean;
  onOpen: () => void;
  className: string;
  label: string;
  children: ReactNode;
}) {
  return (
    <button type="button" onClick={onOpen} disabled={disabled}
      aria-label={label} aria-busy={opening || undefined} className={className}>
      {children}
      {opening && <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden />}
    </button>
  );
}

"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { readWorkspaceSession, watchWorkspaceSession } from "@/lib/workspace-context-client";
import {
  resolveWorkspaceContext, sameWorkspace, sameWorkspaceContext, workspaceEditorKey, workspaceRoleLabels,
  type WorkspaceContext,
} from "@/lib/workspace-context";
import type { SessionUser } from "@/lib/session";
import { PortalScope } from "@/components/ui/portal-scope";
import { DashboardHeader } from "./header";

type Status = "ready" | "checking" | "unavailable" | "changed" | "signed_out" | { renamedTo: string };

const ViewContext = createContext<{
  scope: WorkspaceContext;
  status: Status;
  pageMismatch: boolean;
  setPageMismatch: (mismatch: boolean) => void;
  retry: () => void;
} | null>(null);

export function WorkspaceContextBoundary({ scope, children }: {
  scope: WorkspaceContext;
  children: ReactNode;
}) {
  const [status, setStatus] = useState<Status>("ready");
  const [pageMismatch, setPageMismatch] = useState(false);
  const check = useRef<() => void>(() => {});

  // Keep both the drawer and page held until the shell receives this name.
  // A later independent rename must not be compared with an old target.
  if (typeof status === "object" && status.renamedTo === scope.name) setStatus("ready");

  // A server refresh can replace the props object during a check. Compare
  // against the latest display facts without cancelling the in-flight read.
  const currentScope = useEffectEvent(() => scope);

  useEffect(() => {
    let controller: AbortController | null = null;
    let ended = false;
    let changed = false;
    let recheck = false;

    const validate = async (switchObserved = false) => {
      if (ended || changed) return;
      if (controller) {
        // Even without BroadcastChannel, the selection could have changed
        // since this read started. Coalesce newer signals into one more read.
        recheck = true;
        return;
      }
      if (!switchObserved && document.visibilityState === "hidden") return;
      controller = new AbortController();
      setStatus("checking");
      const expected = currentScope();
      const request = controller;
      const timeout = window.setTimeout(() => request.abort(), 8000);
      const response = await readWorkspaceSession(request.signal);
      window.clearTimeout(timeout);
      controller = null;
      if (ended) return;
      if (recheck || !sameWorkspaceContext(expected, currentScope())) {
        recheck = false;
        void validate(true);
        return;
      }
      if (!switchObserved && document.visibilityState === "hidden") return;
      if (!response.ok) {
        setStatus("unavailable");
        return;
      }
      if (response.data.user === null) {
        changed = true;
        setStatus("signed_out");
        return;
      }
      const app = resolveWorkspaceContext(response.data.user);
      if (app.kind === "unavailable") {
        setStatus("unavailable");
      } else if (app.kind === "ready" && workspaceEditorKey(app.context) === workspaceEditorKey(expected)) {
        setStatus(app.context.name === expected.name ? "ready" : { renamedTo: app.context.name });
      } else {
        changed = true;
        setStatus("changed");
      }
    };

    check.current = () => void validate();
    const watcher = watchWorkspaceSession((source) => void validate(source === "selection"));
    return () => {
      ended = true;
      controller?.abort();
      check.current = () => {};
      watcher.close();
    };
  }, []);

  return (
    <ViewContext.Provider value={{ scope, status, pageMismatch, setPageMismatch, retry: () => check.current() }}>
      <PortalScope.Provider value={{
        held: status !== "ready" || pageMismatch,
        label: `${scope.name} · ${workspaceRoleLabels[scope.role]}`,
      }}>
        {children}
      </PortalScope.Provider>
    </ViewContext.Provider>
  );
}

export function ScopedDashboardHeader({ user }: { user: SessionUser }) {
  const view = useContext(ViewContext);
  const scope = view?.status === "ready" && !view.pageMismatch ? view.scope : null;
  return <DashboardHeader user={scope ? user : null} workspace={scope} />;
}

export function WorkspacePageScope({ scope, children }: {
  scope: WorkspaceContext;
  children: ReactNode;
}) {
  const view = useContext(ViewContext);
  const router = useRouter();
  const refreshed = useRef(false);
  const renamed = typeof view?.status === "object";
  const mismatch = !!view && (renamed || !sameWorkspaceContext(view.scope, scope));
  const samePlace = !!view && sameWorkspace(view.scope, scope);
  const canRefresh = (view?.status === "ready" || renamed) && mismatch && samePlace;
  const setPageMismatch = view?.setPageMismatch;
  useLayoutEffect(() => {
    if (!setPageMismatch || !mismatch) return;
    setPageMismatch(true);
    return () => setPageMismatch(false);
  }, [mismatch, setPageMismatch]);

  useEffect(() => {
    if (canRefresh && !refreshed.current) {
      refreshed.current = true;
      router.refresh();
    }
    if (!mismatch) refreshed.current = false;
  }, [canRefresh, mismatch, router]);

  if (!view || view.status === "signed_out") {
    return <WorkspaceContextNotice heading="Sign in again to open this workspace" href="/login" label="Sign in" />;
  }
  if (workspaceEditorKey(view.scope) !== workspaceEditorKey(scope) || view.status === "changed") {
    return (
      <WorkspaceContextNotice
        heading="Your workspace or role changed"
        detail="Choose the workspace you want to open. If you followed a saved link, reopen it after choosing."
        href="/workspaces"
        label="Choose workspace"
      />
    );
  }
  // A name-only mismatch still hides the page until the shell catches up.
  const held = mismatch || view.status !== "ready";
  return (
    <>
      {held && (
        <WorkspaceContextNotice
          heading={view.status === "checking" || canRefresh ? "Checking workspace access…" : "Workspace access is temporarily unavailable"}
          href="/workspaces"
          label="Choose workspace"
          retry={view.status === "unavailable" ? view.retry : undefined}
        />
      )}
      <div hidden={held} inert={held} className="space-y-4">
        {/* The persistent workspace switcher already shows this above the page. */}
        <p className="sr-only">
          {scope.name} · {workspaceRoleLabels[scope.role]}
        </p>
        {children}
      </div>
    </>
  );
}

function WorkspaceContextNotice({ heading, detail, label, href, retry }: {
  heading: string;
  detail?: string;
  label: string;
  href: string;
  retry?: () => void;
}) {
  // Match the header switcher. Back must recheck a restored dashboard.
  const Destination = href === "/workspaces" ? "a" : Link;
  return (
    <section className="space-y-3 rounded-lg border bg-card p-4">
      <div role="status">
        <h1 className="page-title text-xl">{heading}</h1>
        {detail && <p className="mt-2 text-sm text-muted-foreground">{detail}</p>}
      </div>
      <div className="flex flex-wrap gap-4 text-sm">
        {retry && (
          <button type="button" onClick={retry} className="font-medium underline">Try again</button>
        )}
        <Destination href={href} className="font-medium underline">{label}</Destination>
      </div>
    </section>
  );
}

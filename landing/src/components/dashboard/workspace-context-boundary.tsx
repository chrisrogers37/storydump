"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { readWorkspaceSession, watchWorkspaceSession } from "@/lib/workspace-context-client";
import { selectionIsCurrent } from "@/lib/workspace-selection";
import {
  resolveWorkspaceContext, sameWorkspace, sameWorkspaceContext, workspaceEditorKey, workspaceRoleLabels,
  type WorkspaceContext,
} from "@/lib/workspace-context";
import type { SessionUser } from "@/lib/session";
import { PortalScope } from "@/components/ui/portal-scope";
import { BeingDeleted } from "./being-deleted";
import { DashboardHeader } from "./header";
import { WorkspaceDeletionNotice } from "./workspace-deletion-notice";

type Status = "ready" | "rechecking" | "checking" | "unavailable" | "changed" | "signed_out" | { renamedTo: string };

/** A recheck of the same workspace holds edits without collapsing the view. */
const showsLayout = (status: Status) => status === "ready" || status === "rechecking";

const ViewContext = createContext<{
  scope: WorkspaceContext;
  restoreDeadline: string | null;
  status: Status;
  pageMismatch: boolean;
  setPageMismatch: (mismatch: boolean) => void;
  finishRefresh: (result: "ready" | "changed") => void;
  retry: () => void;
} | null>(null);

export function WorkspaceContextBoundary({ scope, restoreDeadline = null, children }: {
  scope: WorkspaceContext;
  /** Of a workspace being deleted: `restoreDeadline`'s words. */
  restoreDeadline?: string | null;
  children: ReactNode;
}) {
  const [status, setStatus] = useState<Status>("ready");
  const [pageMismatch, setPageMismatch] = useState(false);
  const check = useRef<() => void>(() => {});

  // A server refresh can replace the props object during a check. Compare
  // against the latest display facts without cancelling the in-flight read.
  const currentScope = useEffectEvent(() => scope);

  useEffect(() => {
    let controller: AbortController | null = null;
    let ended = false;
    let changed = false;
    let recheck = false;

    const validate = async (mode: "focus" | "blocking" | "trailing") => {
      if (ended || changed) return;
      if (mode === "focus" && document.visibilityState === "hidden") return;
      const expected = currentScope();
      // A switch or history restore must hide stale content immediately,
      // even when an earlier focus check is still in flight.
      const keepLayout = mode !== "blocking" && selectionIsCurrent(expected.workspaceId);
      // The inert page loses focus anyway. Blur first so the browser doesn't
      // scroll an offscreen editor back into view as the window regains focus.
      const active = document.activeElement;
      if (mode === "focus" && keepLayout && active instanceof HTMLElement && active.closest("main")) {
        active.blur();
      }
      setStatus(previous => keepLayout && showsLayout(previous)
        ? "rechecking" : "checking");
      if (controller) {
        // Even without BroadcastChannel, the selection could have changed
        // since this read started. Coalesce newer signals into one more read.
        recheck = true;
        return;
      }
      controller = new AbortController();
      const request = controller;
      const timeout = window.setTimeout(() => request.abort(), 8000);
      const response = await readWorkspaceSession(request.signal);
      window.clearTimeout(timeout);
      controller = null;
      if (ended) return;
      const app = response.ok ? resolveWorkspaceContext(response.data.user) : null;
      if (recheck || !sameWorkspaceContext(expected, currentScope())) {
        recheck = false;
        // An outdated response cannot release a hold. If it no longer
        // confirms this exact view, hide the view during the trailing read.
        const same = app?.kind === "ready" && sameWorkspaceContext(app.context, currentScope());
        void validate(same ? "trailing" : "blocking");
        return;
      }
      if (response.ok && response.data.user === null) {
        changed = true;
        setStatus("signed_out");
      } else if (!app || app.kind === "unavailable") {
        setStatus("unavailable");
      } else if (
        app.kind === "ready" &&
        workspaceEditorKey(app.context) === workspaceEditorKey(expected) &&
        // Another tab can change the cookie during this read without a broadcast.
        selectionIsCurrent(expected.workspaceId)
      ) {
        setStatus(app.context.name === expected.name ? "ready" : { renamedTo: app.context.name });
      } else {
        changed = true;
        setStatus("changed");
      }
    };

    check.current = () => void validate("blocking");
    const watcher = watchWorkspaceSession((source) => void validate(source === "focus" ? "focus" : "blocking"));
    return () => {
      ended = true;
      controller?.abort();
      check.current = () => {};
      watcher.close();
    };
  }, []);

  return (
    <ViewContext.Provider value={{ scope, restoreDeadline, status, pageMismatch, setPageMismatch, finishRefresh: setStatus, retry: () => check.current() }}>
      <PortalScope.Provider value={{
        held: status !== "ready" || pageMismatch,
        rechecking: status === "rechecking" && !pageMismatch,
        label: `${scope.name} · ${workspaceRoleLabels[scope.role]}`,
      }}>
        {children}
      </PortalScope.Provider>
    </ViewContext.Provider>
  );
}

export function ScopedDashboardHeader({ user }: { user: SessionUser }) {
  const view = useContext(ViewContext);
  const shown = view && !view.pageMismatch ? view : null;
  return (
    <DashboardHeader
      user={shown?.status === "ready" ? user : null}
      workspace={shown && showsLayout(shown.status) ? shown.scope : null}
    />
  );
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
  const checking = view?.status === "checking" || view?.status === "rechecking";
  const setPageMismatch = view?.setPageMismatch;
  // A focus read may already have verified the new shell. The page can arrive
  // later, so check the selection again whenever the two segments converge.
  useLayoutEffect(() => {
    if (!view || !sameWorkspaceContext(view.scope, scope)) return;
    const verifiedName = typeof view.status === "object" && view.status.renamedTo === scope.name;
    if (verifiedName || (view.pageMismatch && view.status === "ready")) {
      view.finishRefresh(selectionIsCurrent(scope.workspaceId) ? "ready" : "changed");
    }
  }, [scope, view]);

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
  // Collapsing the page resets the scroll container. An ordinary return
  // keeps its geometry while controls and portals wait for the session.
  const hidden = mismatch || view.pageMismatch || !showsLayout(view.status);
  const held = hidden || view.status !== "ready";
  const beingDeleted = scope.state === "offboarding";
  return (
    <>
      {hidden && (
        <WorkspaceContextNotice
          heading={checking || canRefresh ? "Checking workspace access…" : "Workspace access is temporarily unavailable"}
          href="/workspaces"
          label="Choose workspace"
          retry={view.status === "unavailable" ? view.retry : undefined}
        />
      )}
      <div hidden={hidden} inert={held} className="space-y-4">
        {/* The persistent workspace switcher already shows this above the page. */}
        <p className="sr-only">
          {scope.name} · {workspaceRoleLabels[scope.role]}
        </p>
        {beingDeleted && (
          <WorkspaceDeletionNotice role={scope.role} deadline={view.restoreDeadline} />
        )}
        <BeingDeleted.Provider value={beingDeleted}>{children}</BeingDeleted.Provider>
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

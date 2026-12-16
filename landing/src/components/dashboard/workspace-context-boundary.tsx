"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { readWorkspaceSession, workspaceSelectionChannel } from "@/lib/workspace-context-client";
import {
  resolveWorkspaceContext, sameWorkspace, sameWorkspaceContext, workspaceRoleLabels,
  type WorkspaceContext,
} from "@/lib/workspace-context";
import type { SessionUser } from "@/lib/session";
import { DashboardHeader } from "./header";

type Status = "ready" | "checking" | "unavailable" | "changed" | "signed_out";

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

  useEffect(() => {
    let controller: AbortController | null = null;
    let ended = false;
    let changed = false;
    let recheck = false;
    const channel = workspaceSelectionChannel();

    const validate = async (switchObserved = false) => {
      if (ended || changed) return;
      if (controller) {
        recheck ||= switchObserved;
        return;
      }
      if (!switchObserved && document.visibilityState === "hidden") return;
      controller = new AbortController();
      setStatus("checking");
      const request = controller;
      const timeout = window.setTimeout(() => request.abort(), 8000);
      const response = await readWorkspaceSession(request.signal);
      window.clearTimeout(timeout);
      controller = null;
      if (ended) return;
      if (recheck) {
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
      } else if (app.kind === "ready" && sameWorkspaceContext(app.context, scope)) {
        setStatus("ready");
      } else {
        changed = true;
        setStatus("changed");
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") void validate();
    };
    const onRestore = (event: PageTransitionEvent) => {
      if (event.persisted) void validate();
    };
    const onFocus = () => void validate();
    const onSelection = () => void validate(true);
    check.current = onFocus;
    channel?.addEventListener("message", onSelection);
    window.addEventListener("focus", onFocus);
    window.addEventListener("pageshow", onRestore);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      ended = true;
      controller?.abort();
      check.current = () => {};
      channel?.close();
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("pageshow", onRestore);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [scope]);

  return (
    <ViewContext.Provider value={{ scope, status, pageMismatch, setPageMismatch, retry: () => check.current() }}>
      {children}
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
  const mismatch = !!view && !sameWorkspaceContext(view.scope, scope);
  const samePlace = !!view && sameWorkspace(view.scope, scope);
  const canRefresh = view?.status === "ready" && mismatch && samePlace;
  const setPageMismatch = view?.setPageMismatch;
  useEffect(() => {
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
  if (mismatch || view.status === "changed") {
    return (
      <WorkspaceContextNotice
        heading="Your workspace or role changed"
        detail="Choose the workspace you want to open. If you followed a saved link, reopen it after choosing."
        href="/workspaces"
        label="Choose workspace"
      />
    );
  }
  const held = view.status !== "ready";
  return (
    <>
      {held && (
        <WorkspaceContextNotice
          heading={view.status === "checking" ? "Checking workspace access…" : "Workspace access is temporarily unavailable"}
          href="/workspaces"
          label="Choose workspace"
          retry={view.status === "unavailable" ? view.retry : undefined}
        />
      )}
      <div hidden={held} inert={held} className="space-y-4">
        <p className="wrap-anywhere text-sm text-muted-foreground">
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
        <Link href={href} className="font-medium underline">{label}</Link>
      </div>
    </section>
  );
}

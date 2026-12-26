"use client";

import { useContext, useEffect, useLayoutEffect, useRef, useState, useTransition, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { useSettingsResumeFocus } from "@/components/dashboard/settings/editor-read-state";
import { Button } from "@/components/ui/button";
import { PortalScope } from "@/components/ui/portal-scope";
import { resolveWorkspaceContext, workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { readWorkspaceSession } from "@/lib/workspace-context-client";
import { selectionIsCurrent } from "@/lib/workspace-selection";

// One map per layout, so the two are read side by side. `rest` is the look of
// every action but the main one.
const layouts = {
  /** Beside each other, in a panel among others. */
  row: { actions: "flex flex-wrap gap-2", size: "sm", rest: "outline", button: "h-auto max-w-full whitespace-normal py-1.5 text-left" },
  /** Under each other across a card that is one step. */
  step: { actions: "grid gap-2", size: "xl", rest: "ghost", button: undefined },
} as const;

export function WorkspaceReadActions({
  workspaceId, actions, lead, children, navigateInPlace, retry = false, resumeSettings, layout = "row",
}: {
  workspaceId: string;
  actions: readonly { href: string; label: string }[];
  /**
   * The first words of a panel longer than a phone's screen, with the main
   * action right under them. From `lg` on that action stands with the others
   * at the end.
   */
  lead?: ReactNode;
  children: ReactNode;
  navigateInPlace?: { href: string; open: () => void };
  retry?: boolean;
  resumeSettings?: WorkspaceContext;
  layout?: keyof typeof layouts;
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

  function checkSelection() {
    if (selectionIsCurrent(workspaceId)) return true;
    setStale(true);
    return false;
  }

  if (stale) {
    return (
      <div className="space-y-2">
        <p role="status">We can’t confirm the selected workspace. Choose where you want to continue.</p>
        <Button asChild size="sm"><a href="/workspaces">Choose workspace</a></Button>
      </div>
    );
  }

  const look = layouts[layout];
  // The main one comes first.
  const buttons = [
    resumeSettings && (
      <ResumeSettings key="resume" scope={resumeSettings} check={checkSelection} onScopeChange={() => setStale(true)} />
    ),
    retry && <RetryRead key="retry" check={checkSelection} primary={!resumeSettings} />,
    ...actions.map(({ href, label }, index) => (
      <Button
        key={href}
        type="button"
        size={look.size}
        variant={index === 0 && !retry && !resumeSettings ? "default" : look.rest}
        data-mix-leave={navigateInPlace?.href !== href || undefined}
        // Same-tab activation checks the selection again, including after Back.
        onClick={() => {
          if (!checkSelection()) return;
          if (navigateInPlace?.href === href) navigateInPlace.open();
          else window.location.assign(href);
        }}
        className={look.button}
      >
        {label}
      </Button>
    )),
  ].filter(Boolean);

  if (lead) {
    const [main, ...others] = buttons;
    // Two texts among the buttons of one row: 12px between a text and a button,
    // and from `lg` on 4px between the texts, which read as one there.
    return (
      <div className={look.actions}>
        <div className="mb-1 w-full space-y-3 lg:-order-1">{lead}</div>
        {main}
        <div className="my-1 w-full space-y-3 lg:-order-1 lg:-mt-2">{children}</div>
        {others}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {children}
      <div className={look.actions}>{buttons}</div>
    </div>
  );
}

function RetryRead({ check, primary }: { check: () => boolean; primary: boolean }) {
  const router = useRouter();
  const [refreshing, startRefresh] = useTransition();
  return (
    <Button type="button" size="sm" variant={primary ? "default" : "outline"} disabled={refreshing} onClick={() => {
      if (check()) startRefresh(() => router.refresh());
    }}>
      {refreshing ? "Checking status…" : "Retry status"}
    </Button>
  );
}

/** Strip the receipt on the same route, without leaving the mounted editor. */
function ResumeSettings({ scope, check, onScopeChange }: {
  scope: WorkspaceContext;
  check: () => boolean;
  onScopeChange: () => void;
}) {
  const router = useRouter();
  const held = useContext(PortalScope)?.held === true;
  const requestResumeFocus = useSettingsResumeFocus();
  const editorKey = workspaceEditorKey(scope);
  const view = useRef<symbol | null>(null);
  const verifying = useRef(false);
  const [pending, startResume] = useTransition();
  const [unavailable, setUnavailable] = useState(false);

  useLayoutEffect(() => {
    view.current = held ? null : Symbol();
    return () => { view.current = null; };
  }, [editorKey, held]);

  function resume() {
    const expected = view.current;
    if (!expected || pending || verifying.current || !check()) return;
    const previousFocus = document.activeElement;
    verifying.current = true;
    setUnavailable(false);
    startResume(async () => {
      try {
        const reply = await readWorkspaceSession();
        if (view.current !== expected || !check()) return;
        const current = reply.ok ? resolveWorkspaceContext(reply.data.user) : null;
        if (reply.ok && reply.data.user === null) {
          onScopeChange();
        } else if (!current || current.kind === "unavailable") {
          setUnavailable(true);
        } else if (current.kind !== "ready" || workspaceEditorKey(current.context) !== editorKey) {
          onScopeChange();
        } else {
          requestResumeFocus?.(previousFocus);
          router.replace("/dashboard/settings", { scroll: false });
        }
      } finally {
        verifying.current = false;
      }
    });
  }

  return (
    <>
      <Button type="button" size="sm" disabled={held || pending} onClick={resume}>
        {pending ? "Checking workspace…" : "Continue to Settings"}
      </Button>
      {unavailable && <p role="status" className="basis-full">We couldn’t verify your workspace. Try again.</p>}
    </>
  );
}

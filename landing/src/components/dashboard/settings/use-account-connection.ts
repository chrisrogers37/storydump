"use client";

import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { PortalScope } from "@/components/ui/portal-scope";
import {
  beginConnect, confirmConnect, connectRefusalCopy, hasConnectionChange,
  type ConnectRead, type ConnectStatus, type ConnectTarget,
} from "@/lib/connect-choice";
import { onReturnAfterHandoff } from "@/lib/handoff-return";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import type { ConnectChoiceState } from "./connect-choice-dialog";

type Prompt = ConnectChoiceState & { target: ConnectTarget; current: ConnectStatus };
type Issue =
  | { kind: "retry"; label: "Retry status" | "Retry choices"; message: string; target: ConnectTarget; prior?: Prompt }
  | { kind: "checking" }
  | { kind: "returned"; changed: boolean }
  | { kind: "return_retry"; attempt: Prompt }
  | { kind: "workspace" };

export const CHECK_CONNECTION_ACCOUNTS_COPY = "Check Instagram accounts under Settings › Connections in the workspace where you started.";
const MODE_CHANGED = "Publishing settings changed. Review the current settings before continuing.";

export function useAccountConnection(workspaceId: string) {
  const [choice, setChoice] = useState<Prompt | null>(null);
  const [issue, setIssue] = useState<Issue | null>(null);
  const [loadingAction, setLoadingAction] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const restoreOpener = useRef(false);
  const stopListening = useRef<(() => void) | null>(null);
  const control = useRef({ mounted: true, scopeLost: false, busy: false });

  // The dashboard keeps Settings mounted during a workspace check. A
  // Continue click is valid only until the next committed hold, even if
  // access has already returned by the time an old request finishes.
  const held = useContext(PortalScope)?.held ?? false;
  const readyView = useRef<symbol | null>(null);
  useLayoutEffect(() => {
    readyView.current = held ? null : Symbol();
    return () => { readyView.current = null; };
  }, [held]);

  const checkScope = useCallback(() => {
    const active = control.current;
    if (!active.mounted || active.scopeLost) return false;
    let sameWorkspace = false;
    try {
      sameWorkspace = isSelectedWorkspace(document.cookie, workspaceId);
    } catch {
      // A blocked or unreadable cookie is unknown selection.
    }
    if (sameWorkspace) return true;
    active.scopeLost = true;
    active.busy = false;
    stopListening.current?.();
    setLoadingAction(null);
    setChoice(null);
    setIssue({ kind: "workspace" });
    return false;
  }, [workspaceId]);

  useEffect(() => {
    const active = control.current;
    active.mounted = true;
    const checkVisible = () => {
      if (document.visibilityState === "visible") checkScope();
    };
    checkScope();
    window.addEventListener("focus", checkVisible);
    window.addEventListener("pageshow", checkVisible);
    document.addEventListener("visibilitychange", checkVisible);
    return () => {
      active.mounted = false;
      stopListening.current?.();
      window.removeEventListener("focus", checkVisible);
      window.removeEventListener("pageshow", checkVisible);
      document.removeEventListener("visibilitychange", checkVisible);
    };
  }, [checkScope]);

  useLayoutEffect(() => {
    if (issue !== null || !restoreOpener.current) return;
    restoreOpener.current = false;
    if (opener.current?.isConnected) opener.current.focus();
  }, [issue]);

  function release() {
    control.current.busy = false;
    setLoadingAction(null);
  }

  function offer(target: ConnectTarget, fresh: ConnectRead, prior?: Prompt, notice?: string) {
    if (fresh.kind === "refused" || !fresh.current) {
      setChoice(null);
      setIssue({
        kind: "retry",
        label: fresh.kind === "refused" ? "Retry choices" : "Retry status",
        message: fresh.kind === "refused"
          ? connectRefusalCopy(fresh.error, fresh.status)
          : "We couldn’t confirm the current publishing settings or Instagram accounts. Retry status before continuing.",
        target,
        prior,
      });
      return;
    }
    const { preview, current } = fresh;
    if (target.accountId !== null && current.accounts.find(({ id }) => id === target.accountId)?.credential === "active") {
      setChoice(null);
      setIssue({ kind: "returned", changed: true });
      return;
    }
    const keepHistory = prior?.preview.pastPostsAvailable && preview.pastPostsAvailable &&
      prior.preview.entry === preview.entry && preview.entry !== "reconnect";
    setIssue(null);
    setChoice({
      target, current, preview,
      useHistory: keepHistory ? prior.useHistory : preview.defaultOn,
      busy: false,
      notice: fresh.notice ?? (prior && prior.current.mode !== current.mode ? MODE_CHANGED : notice ?? null),
      error: null,
    });
  }

  async function open(target: ConnectTarget, button?: HTMLElement, prior?: Prompt) {
    if (!readyView.current || !checkScope() || control.current.busy) return;
    if (button) opener.current = button;
    control.current.busy = true;
    setLoadingAction(target.accountId === null ? "connect-new" : `connect-${target.accountId}`);
    const fresh = await beginConnect(target);
    if (!checkScope()) return;
    release();
    offer(target, fresh, prior);
  }

  async function recover(attempt: Prompt) {
    if (!checkScope()) return;
    control.current.busy = true;
    setChoice(null);
    setIssue({ kind: "checking" });
    const fresh = await beginConnect(attempt.target);
    if (!checkScope()) return;
    release();
    setIssue(fresh.kind === "ask" && fresh.current ? {
      kind: "returned",
      changed: hasConnectionChange(attempt.current, fresh.current, attempt.target.accountId),
    } : { kind: "return_retry", attempt });
  }

  async function continueToInstagram() {
    const view = readyView.current;
    if (!view || !choice || choice.busy || !checkScope() || control.current.busy) return;
    const asked = choice;
    control.current.busy = true;
    setChoice({ ...asked, notice: null, error: null, busy: true });
    const fresh = await beginConnect(asked.target);
    if (!checkScope()) return;
    if (view !== readyView.current) {
      release();
      setChoice(null);
      setIssue({
        kind: "retry", label: "Retry choices", target: asked.target, prior: asked,
        message: "Connection paused. Review your connection choices again.",
      });
      return;
    }
    if (fresh.kind === "refused" || !fresh.current) {
      release();
      offer(asked.target, fresh, asked);
      return;
    }

    if (hasConnectionChange(asked.current, fresh.current, asked.target.accountId)) {
      release();
      setChoice(null);
      setIssue({ kind: "returned", changed: true });
      return;
    }

    const changedMode = fresh.current.mode !== asked.current.mode;
    if (changedMode || JSON.stringify(fresh.preview) !== JSON.stringify(asked.preview)) {
      release();
      offer(asked.target, fresh, asked, "Connection choices changed. Review them before continuing.");
      return;
    }

    const attempt = { ...asked, current: fresh.current };
    const step = await confirmConnect(asked.target, fresh.preview, asked.useHistory);
    if (!checkScope()) return;
    if (view !== readyView.current) {
      // The start request went out. Offer only a status read, never a
      // second start or navigation using a response from before the hold.
      release();
      setChoice(null);
      setIssue({ kind: "return_retry", attempt });
      return;
    }
    if (step.kind === "redirect") {
      stopListening.current?.();
      stopListening.current = onReturnAfterHandoff(() => void recover(attempt));
      try {
        window.location.assign(step.url);
      } catch {
        stopListening.current?.();
        await recover(attempt);
      }
      return;
    }
    if (step.kind === "refused" &&
        (step.status === 0 || step.status >= 500 || step.error === "malformed_authorization_url")) {
      await recover(attempt);
      return;
    }
    release();
    if (step.kind === "ask") offer(asked.target, step, asked);
    else if (step.kind === "refresh_failed") offer(asked.target, step.refusal, asked);
    else setChoice({ ...asked, busy: false, error: connectRefusalCopy(step.error, step.status) });
  }

  function retry() {
    if (!readyView.current) return;
    if (issue?.kind === "retry") void open(issue.target, undefined, issue.prior);
    if (issue?.kind === "return_retry" && !control.current.busy) void recover(issue.attempt);
  }

  return {
    choice,
    issue,
    loadingAction,
    opener,
    checkScope,
    open,
    retry,
    retryOpenerRef: (accountId: ConnectTarget["accountId"]) => {
      if (issue?.kind !== "retry" || issue.target.accountId !== accountId) return;
      // Accounts can remount during a retry. Keep the matching live button
      // as the return target when the issue clears and enables it again.
      return (button: HTMLButtonElement | null) => {
        if (button) opener.current = button;
      };
    },
    cancelRetry: () => {
      if (issue?.kind !== "retry" || control.current.busy) return;
      restoreOpener.current = true;
      setIssue(null);
    },
    continueToInstagram,
    cancel: () => { if (!control.current.busy) setChoice(null); },
    toggle: (on: boolean) => setChoice((previous) =>
      previous && !previous.busy ? { ...previous, useHistory: on } : previous
    ),
  };
}

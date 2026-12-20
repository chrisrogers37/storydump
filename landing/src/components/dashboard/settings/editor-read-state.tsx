"use client";

import { createContext, useCallback, useContext, useLayoutEffect, useRef, useState, useTransition, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { PortalScope } from "@/components/ui/portal-scope";
import { REPLAYED_ERROR, type SubmitResult } from "@/lib/command-client";
import { readWorkspaceSession } from "@/lib/workspace-context-client";
import { resolveWorkspaceContext, workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { isSelectedWorkspace } from "@/lib/workspace-selection";

type Value = string | number | boolean | null;
type Check = { draft?: symbol; sessionValue?: (user: unknown) => Value | undefined };
type Receipt = {
  expected: Value;
  phase: "sending" | "accepted" | "unconfirmed";
  check: Check | undefined;
  readFrom: { revision: string; sessionValue?: Value } | null;
  resolution?: "confirmed" | "review";
};
type ReadState = {
  revision: string;
  held: boolean;
  refreshing: boolean;
  receipts: Partial<Record<string, Receipt>>;
  submit: (key: string, expected: Value, send: () => Promise<SubmitResult>, check?: Check) => Promise<SubmitResult | null>;
  reconcile: (key: string, receipt: Receipt, matches: boolean) => void;
  retire: (key: string, receipt: Receipt) => void;
  retry: (key: string) => Promise<void>;
  requestResumeFocus: (previousFocus: Element | null) => void;
  isResuming: () => boolean;
};
const EditorReads = createContext<ReadState | null>(null);

export function SettingsEditorReads({ scope, revision, ready, fromReceipt = false, fallback, children }: {
  scope: WorkspaceContext;
  revision: string;
  ready: boolean;
  fromReceipt?: boolean;
  fallback: ReactNode;
  children: ReactNode;
}) {
  const router = useRouter();
  const portal = useContext(PortalScope);
  const scopeHeld = portal?.held === true;
  const held = !ready || scopeHeld;
  const editorKey = workspaceEditorKey(scope);
  const [loaded, setLoaded] = useState(ready);
  if (ready && !loaded) setLoaded(true);

  const [receipts, setReceipts] = useState<ReadState["receipts"]>({});
  const [refreshing, startRefresh] = useTransition();
  const currentReceipts = useRef<ReadState["receipts"]>({});
  const current = useRef<{ editorKey: string; revision: string; held: boolean } | null>(null);
  const verifying = useRef(new Set<string>());
  useLayoutEffect(() => {
    current.current = { editorKey, revision, held };
    return () => { current.current = null; };
  }, [editorKey, revision, held]);

  const editor = useRef<HTMLDivElement>(null);
  const resumeFocus = useRef<{ editorKey: string; sourceUrl: string; previousFocus: Element | null } | null>(null);
  function requestResumeFocus(previousFocus: Element | null) {
    resumeFocus.current = { editorKey, sourceUrl: window.location.href, previousFocus };
  }
  const isResuming = useCallback(() => resumeFocus.current !== null, []);

  useLayoutEffect(() => {
    const request = resumeFocus.current;
    if (!request) return;
    const { href, pathname, search, hash } = window.location;
    const atDestination = pathname === "/dashboard/settings" && !search && !hash;
    if (scopeHeld || request.editorKey !== editorKey ||
        !isSelectedWorkspace(document.cookie, scope.workspaceId) ||
        (!atDestination && href !== request.sourceUrl)) {
      resumeFocus.current = null;
      return;
    }
    // Wait for the replacement server snapshot and its usable editor.
    if (fromReceipt || !ready) return;
    resumeFocus.current = null;

    if (!atDestination) return;
    const active = document.activeElement;
    if (active && active !== document.body && active !== request.previousFocus) return;
    const tab = editor.current?.querySelector<HTMLButtonElement>('button[role="tab"][aria-selected="true"]:enabled');
    if (tab && !tab.closest("[hidden], [inert]")) tab.focus();
  }, [editorKey, fromReceipt, ready, revision, scopeHeld, scope.workspaceId]);

  function remember(key: string, value: Receipt | undefined) {
    currentReceipts.current = { ...currentReceipts.current, [key]: value };
    setReceipts(currentReceipts.current);
  }

  function retire(key: string, receipt: Receipt) {
    if (currentReceipts.current[key] === receipt) remember(key, undefined);
  }

  function reconcile(key: string, receipt: Receipt, matches: boolean) {
    if (currentReceipts.current[key] !== receipt) return;
    if (receipt.resolution === "confirmed" && !matches) retire(key, receipt);
    if (!receipt.resolution) {
      remember(key, { ...receipt, resolution: receipt.phase === "accepted" && matches ? "confirmed" : "review" });
    }
  }

  async function retry(key: string) {
    const receipt = currentReceipts.current[key];
    if (!receipt || receipt.phase === "sending" || receipt.resolution || verifying.current.has(key) || current.current?.editorKey !== editorKey) return;
    verifying.current.add(key);
    const reply = await readWorkspaceSession();
    verifying.current.delete(key);
    const latest = current.current;
    if (latest?.editorKey !== editorKey || currentReceipts.current[key] !== receipt || !reply.ok) return;
    const session = resolveWorkspaceContext(reply.data.user);
    if (session.kind !== "ready" || workspaceEditorKey(session.context) !== editorKey) return;
    const sessionValue = receipt.check?.sessionValue?.(reply.data.user);
    if (receipt.check?.sessionValue && sessionValue === undefined) return;
    startRefresh(() => {
      remember(key, { ...receipt, readFrom: { revision: latest.revision, sessionValue } });
      router.refresh();
    });
  }

  async function submit(key: string, expected: Value, send: () => Promise<SubmitResult>, check?: Check) {
    const latest = current.current;
    if (!latest || latest.editorKey !== editorKey || latest.revision !== revision || latest.held) return null;
    const previous = currentReceipts.current[key];
    if (previous && (!previous.readFrom || previous.readFrom.revision === revision)) return null;

    const sending: Receipt = { phase: "sending", expected, check, readFrom: null };
    remember(key, sending);
    const result: SubmitResult = await send().catch(() => ({
      ok: false as const, error: "unreachable", status: 0,
    }));
    if (current.current?.editorKey !== editorKey || currentReceipts.current[key] !== sending) return null;
    if (!result.ok && (result.error === REPLAYED_ERROR ||
        (result.status >= 400 && result.status < 500 && result.status !== 408))) {
      remember(key, undefined);
      return result;
    }
    remember(key, {
      ...sending,
      phase: result.ok && result.data.outcome === "executed" ? "accepted" : "unconfirmed",
    });
    void retry(key);
    return null;
  }

  const unresolved = Object.values(receipts).filter((receipt) => receipt && !receipt.resolution);
  return (
    <EditorReads.Provider value={{ revision, held, refreshing, receipts, retry, submit, reconcile, retire, requestResumeFocus, isResuming }}>
      {!ready && fallback}
      {!ready && unresolved.some((receipt) => receipt?.phase === "accepted") && (
        <p role="status" className="text-sm text-muted-foreground">{ACCEPTED_UNCONFIRMED}</p>
      )}
      {!ready && unresolved.some((receipt) => receipt?.phase === "unconfirmed") && (
        <p role="status" className="text-sm text-muted-foreground">{UNKNOWN_OUTCOME}</p>
      )}
      <PortalScope.Provider value={portal ? { ...portal, held } : null}>
        <div ref={editor} hidden={!ready} inert={!ready}>{loaded && children}</div>
      </PortalScope.Provider>
    </EditorReads.Provider>
  );
}

export function useSettingsResumeFocus() {
  return useContext(EditorReads)?.requestResumeFocus;
}

export function useSettingsResumeCheck() {
  return useContext(EditorReads)?.isResuming;
}

const ACCEPTED_UNCONFIRMED = "The change was accepted but the saved value isn’t confirmed yet.";
const UNKNOWN_OUTCOME = "We couldn’t confirm whether the change went through.";

/** `undefined` is unread. A deliberate stored null can be a valid value. */
export function useSettingsWrite(key: string, saved: Value | undefined) {
  const context = useContext(EditorReads);
  const receipt = context?.receipts[key];
  const rechecking = useContext(PortalScope)?.rechecking === true;
  const hasValue = saved !== undefined && !context?.refreshing;
  const readable = hasValue && !context?.held;
  const checked = !!receipt?.readFrom && receipt.readFrom.revision !== context?.revision && readable &&
    (!receipt.check?.sessionValue || saved === receipt.readFrom.sessionValue);
  const matches = saved === receipt?.expected;
  // Keep an existing confirmation in place during a focus check. Only a
  // readable value can settle a receipt or retire a draft.
  const confirmed = hasValue && (!context?.held || rechecking) && receipt?.resolution === "confirmed" && matches;
  const waiting = !!receipt && !receipt.resolution;
  const needsCheck = !context || waiting || saved === undefined;
  const blocked = needsCheck || context.held;

  useLayoutEffect(() => {
    if (receipt && (checked || (readable && receipt.resolution === "confirmed" && !matches))) {
      context?.reconcile(key, receipt, matches);
    }
  }, [checked, context, key, matches, readable, receipt]);

  return {
    blocked,
    needsCheck,
    sending: receipt?.phase === "sending",
    confirmed,
    confirmedDraft: readable && confirmed ? receipt?.check?.draft : undefined,
    reviewDraft: receipt?.resolution === "review" ? receipt.check?.draft : undefined,
    message: !receipt || receipt.phase === "sending" ? null
      : waiting ? receipt.phase === "accepted" ? ACCEPTED_UNCONFIRMED : UNKNOWN_OUTCOME
      : confirmed ? "Saved."
      : receipt.resolution === "review" ? "Read the current saved setting before making another change." : null,
    retry: waiting && receipt.phase !== "sending" ? () => void context?.retry(key) : null,
    retireConfirmation: () => {
      if (receipt?.resolution === "confirmed") context?.retire(key, receipt);
    },
    submit: (value: Value, send: () => Promise<SubmitResult>, check?: Check) =>
      blocked ? Promise.resolve(null) : context.submit(key, value, send, check),
  };
}

export function SettingWriteStatus({ write }: { write: ReturnType<typeof useSettingsWrite> }) {
  if (!write.message) return null;
  return (
    <div className="space-y-1">
      <p role="status" className="text-sm text-muted-foreground">{write.message}</p>
      {write.retry && <Button type="button" variant="link" size="sm" onClick={write.retry}>Check saved value</Button>}
    </div>
  );
}

/** Keep an edit against its last confirmed base. A newer or unread base
 * requires an explicit review even when the original value later returns. */
export function useSettingDraft(saved: string | undefined, baseline: string | undefined, write?: ReturnType<typeof useSettingsWrite>) {
  const [draft, setDraft] = useState<{ text: string; base: string | null; id: symbol } | null>(null);
  if (draft && draft.id === write?.confirmedDraft) {
    setDraft(null);
  } else if (draft && draft.base !== null && (draft.base !== baseline || draft.id === write?.reviewDraft)) {
    setDraft({ ...draft, base: null });
  }
  return {
    value: draft?.text ?? saved ?? "",
    review: draft?.base === null,
    submission: draft ? { draft: draft.id } : undefined,
    edit: (text: string) => {
      write?.retireConfirmation();
      setDraft({ text, base: draft ? draft.base : baseline ?? null, id: Symbol() });
    },
    reviewAgainst: () => { if (draft && baseline !== undefined) setDraft({ ...draft, base: baseline, id: Symbol() }); },
    reload: () => { write?.retireConfirmation(); setDraft(null); },
  };
}

export function ReviewSetting({ saved, disabled, review, reload }: {
  saved: string;
  disabled: boolean;
  review: () => void;
  reload: () => void;
}) {
  return (
    <div className="space-y-2">
      <p role="status" className="text-sm text-muted-foreground">Current saved value: {saved}. Review your draft before saving.</p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={reload}>Use saved value</Button>
        <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={review}>Keep my edits</Button>
      </div>
    </div>
  );
}

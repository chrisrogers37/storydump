"use client";

import { createContext, useContext, useLayoutEffect, useReducer, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { PortalScope } from "@/components/ui/portal-scope";
import {
  checkLegacyDraft, legacyDraftDirty, legacyMatchesWrite, mixRefusalCopy, openLegacyDraft, parseLegacyMix,
  readCategoryMix, rebaseLegacyDraft, sameLegacyRatios, saveCategoryMix,
  type CategoryMixResponse, type LegacyDraft, type MixWrite,
} from "@/lib/category-mix";
import {
  awaitingReload, INITIAL_FLOW, isMixConflict, mixFlowReducer, mixWriteUnconfirmed,
  type MixFlowEvent,
} from "@/lib/source-mix-flow";
import { previewSourceMix, putSourceMix, type MixAction, type SourceMix } from "@/lib/source-mix";
import { readWorkspaceSession } from "@/lib/workspace-context-client";
import { resolveWorkspaceContext, workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { MixDepartureGuard } from "./mix-departure";
import { SourcePolicyEditors } from "./source-policy-editors";

type LegacyState = {
  draft: LegacyDraft | null;
  hold: string | null;
  attempt: { after: string; rows: MixWrite[] } | null;
  review: boolean;
  error: string | null;
  notice: string | null;
};

const EMPTY_LEGACY: LegacyState = { draft: null, hold: null, attempt: null, review: false, error: null, notice: null };
const UNKNOWN_SAVE = "We couldn’t confirm whether the mix saved. Check the saved mix before making another change.";
const STORAGE_DISCLOSURE = "Unsaved mix edits stay in this open Settings page. Reloading, closing the tab or using browser Back can lose them.";

type MixOperation = { kind: "request" | "confirm_change" | "save_draft" };
type DraftEdit = Extract<MixFlowEvent, { type: "draft_opened" | "draft_edited" | "draft_rebased" | "draft_discarded" }>;

/** The mix routes have workspace gates. FastAPI's tenant error deliberately
 * hides the reason; the BFF preserves its status fallback. Other named 403/404
 * responses, including cross_site, are distinct refusals. */
function mixScopeRefused({ status, error }: { status: number; error: string }): boolean {
  return status === 401 || (status === 403 && error === "http_403") || (status === 404 && error === "http_404");
}

type ReadProps = {
  readId: string;
  scope: WorkspaceContext;
  editable: boolean;
  source: SourceMix | null;
  receiptRevision?: number | null;
  legacy: CategoryMixResponse | null;
  children: ReactNode;
};

export function MixDrafts({ scope, ...props }: ReadProps) {
  return <ScopedMixDrafts key={workspaceEditorKey(scope)} scope={scope} {...props} />;
}

function useMixDraftState({ readId, scope, editable, source, receiptRevision, legacy }: Omit<ReadProps, "children">) {
  const router = useRouter();
  const portal = useContext(PortalScope);
  const [unverifiedRead, setUnverifiedRead] = useState<string | null>(null);
  const [inactiveRead, setInactiveRead] = useState<string | null>(null);
  const held = portal?.held === true || unverifiedRead === readId;
  const protocol = source ? 2 : legacy ? 1 : null;
  // A return to the same page pauses writes without invalidating the displayed rows.
  const readAvailable = protocol !== null && unverifiedRead !== readId && (!portal?.held || portal.rechecking === true);
  const [flow, dispatch] = useReducer(mixFlowReducer, INITIAL_FLOW);
  const [policyScope, setPolicyScope] = useState(0);
  const [weights, setWeights] = useState(EMPTY_LEGACY);
  const [activeOperation, setActiveOperation] = useState<MixOperation | null>(null);
  const busy = activeOperation !== null;
  // A receipt can prove a newer revision even if the mix GET failed.
  // It can retire advice, but cannot authorize or rebase an edit.
  const receiptRead = held ? 0 : receiptRevision ?? 0;
  const [observed, setObserved] = useState({
    readId, protocol, lastProtocol: protocol, editable, held, readAvailable, revision: !held && source ? source.revision : 0,
    receiptRevision: receiptRead,
  });
  const operation = useRef<MixOperation | null>(null);
  const current = useRef<{ readId: string; usable: boolean } | null>(null);
  const usable = editable && !held && protocol !== null;
  const workspaceId = scope.workspaceId;

  useLayoutEffect(() => {
    current.current = { readId, usable };
    return () => { current.current = null; };
  }, [readId, usable]);

  const latestRevision = Math.max(observed.revision, flow.local?.revision ?? 0, flow.conflictRevision ?? 0);
  const behind = !!source && source.revision < latestRevision;
  // Record each committed server snapshot or workspace hold once. Render
  // reconciliation keeps an outdated draft out of the interactive frame.
  if (observed.readId !== readId || observed.held !== held || observed.readAvailable !== readAvailable ||
      observed.editable !== editable || observed.protocol !== protocol) {
    setObserved({
      readId, protocol, editable, held, readAvailable,
      lastProtocol: usable ? protocol : observed.lastProtocol,
      // A verified read also advances the revision for a read-only member.
      revision: !held && source ? Math.max(observed.revision, source.revision) : observed.revision,
      receiptRevision: Math.max(observed.receiptRevision, receiptRead),
    });
    if (!editable) {
      setWeights(EMPTY_LEGACY);
      dispatch({ type: "discard" });
    } else if (!usable) {
      // A same-selection check can keep an idle preview. A failed check,
      // a switch or an interrupted operation must still invalidate it.
      if (!readAvailable || busy) dispatch({ type: "read_unavailable" });
    } else {
      const formatChanged = observed.lastProtocol !== null && observed.lastProtocol !== protocol;
      if (formatChanged) {
        dispatch({ type: "review_required" });
        dispatch({ type: "read_unavailable" });
      }
      if (source && !behind && flow.unconfirmed && flow.readAfter !== readId) {
        dispatch({ type: "saved_read", mix: source });
      }
      if (legacy && weights.attempt && weights.attempt.after !== readId && weights.draft) {
        const matched = legacyMatchesWrite(weights.draft.base, legacy, weights.attempt.rows);
        setWeights(matched ? { ...EMPTY_LEGACY, notice: "The saved posting mix now matches the changes you requested." }
          : { ...weights, attempt: null, hold: null, review: true, notice: null });
      } else if (weights.draft && (formatChanged || (legacy && !sameLegacyRatios(weights.draft.base, legacy)))) {
        setWeights({ ...weights, review: true, hold: weights.hold === readId ? readId : null });
      } else if (legacy && weights.hold && weights.hold !== readId) {
        setWeights({ ...weights, hold: null });
      }
    }
  }

  function retireScope() {
    if (!current.current) return;
    setWeights(EMPTY_LEGACY);
    dispatch({ type: "scope_lost" });
    setObserved((previous) => ({ ...previous, lastProtocol: null, revision: 0, receiptRevision: 0 }));
    setPolicyScope((previous) => previous + 1);
    setUnverifiedRead(current.current.readId);
  }

  async function verify(snapshot = current.current) {
    const reply = await readWorkspaceSession();
    if (!snapshot || current.current !== snapshot) return false;
    if (reply.ok) {
      // The session endpoint uses an explicit null to confirm sign-out.
      // A missing user or failed read only makes the current scope unknown.
      const user = reply.data.user;
      const verified = resolveWorkspaceContext(user);
      if (verified.kind === "ready" && workspaceEditorKey(verified.context) === workspaceEditorKey(scope)) return true;
      if (user === null || verified.kind !== "unavailable") {
        retireScope();
        return false;
      }
    }
    setUnverifiedRead(snapshot.readId);
    return false;
  }

  async function reload() {
    if (await verify()) router.refresh();
  }

  function retireOnScopeRefusal(refusal: { status: number; error: string }) {
    if (!mixScopeRefused(refusal)) return false;
    retireScope();
    void reload();
    return true;
  }

  async function run(work: (stillCurrent: () => boolean) => Promise<void>, {
    kind = "request", before,
  }: { kind?: MixOperation["kind"]; before?: () => void } = {}) {
    const snapshot = current.current;
    if (!snapshot?.usable || snapshot.readId !== readId || operation.current) return;
    const active = { kind };
    // A committed hold or new read replaces the snapshot, even if the
    // workspace becomes ready again with the same page read id.
    const stillCurrent = () => current.current === snapshot && operation.current === active;
    operation.current = active;
    setActiveOperation(active);
    before?.();
    try {
      if (await verify(snapshot) && stillCurrent()) await work(stillCurrent);
    } finally {
      operation.current = null;
      if (current.current) setActiveOperation(null);
    }
  }

  async function runV2(action: MixAction, intent: "preview" | "write", start: MixFlowEvent) {
    if (!source || awaitingReload(flow, source) || flow.unconfirmed) return;
    let started = false;
    const kind = start.type === "change_confirmed" ? "confirm_change"
      : start.type === "draft_save_started" ? "save_draft" : "request";
    await run(async () => {
      dispatch(start);
      started = true;
      const preview = intent === "preview" && action.action !== "save_custom";
      const result = preview ? await previewSourceMix(workspaceId, action) : await putSourceMix(workspaceId, action);
      if (!current.current || (!result.ok && retireOnScopeRefusal(result))) return;
      if (!result.ok && result.error === "past_posts_not_activated") setInactiveRead(current.current.readId);
      if (preview) {
        dispatch({ type: "preview_answered", action, result });
        if (!result.ok && (isMixConflict(result) || mixWriteUnconfirmed(result.status, result.error))) void reload();
        return;
      }
      dispatch({ type: "save_answered", action, result, readId: current.current.readId });
      if (result.ok || isMixConflict(result) || mixWriteUnconfirmed(result.status, result.error)) void reload();
    }, { kind });
    if (!started && current.current) void reload();
  }

  const foreignDraft = (protocol === 2 && legacyDraftDirty(weights.draft)) ||
    (protocol === 1 && !!(flow.draft || flow.unconfirmed || flow.pending?.phase === "saving"));
  const v1Review = !!(weights.draft && legacy && (weights.review || !sameLegacyRatios(weights.draft.base, legacy)));
  const v1Waiting = !!(weights.attempt || weights.hold);

  function updateLegacy(edit: (draft: LegacyDraft) => LegacyDraft) {
    if (!legacy || !usable || v1Waiting || v1Review || operation.current || foreignDraft) return;
    setWeights((state) => ({ ...EMPTY_LEGACY, draft: edit(state.draft ?? openLegacyDraft(legacy)) }));
  }

  function reviewLegacy() {
    if (!legacy || !usable || v1Waiting || operation.current || foreignDraft || !weights.draft) return;
    setWeights({ ...EMPTY_LEGACY, draft: rebaseLegacyDraft(weights.draft, legacy) });
  }

  async function saveLegacy() {
    const draft = weights.draft;
    if (!legacy || !draft || !legacyDraftDirty(draft) || foreignDraft || v1Waiting || v1Review) return;
    const checked = checkLegacyDraft(draft);
    if (!checked.ok) return;
    await run(async (stillCurrent) => {
      const result = await readCategoryMix(workspaceId, AbortSignal.timeout(8000));
      if (!current.current || (!result.ok && retireOnScopeRefusal(result)) || !stillCurrent()) return;
      const fresh = result.ok ? parseLegacyMix(result.data) : null;
      if (!fresh || !sameLegacyRatios(draft.base, fresh)) {
        setWeights((state) => ({ ...state, hold: readId, review: state.review || fresh !== null,
          notice: "Check the current saved weights before trying again." }));
        void reload();
        return;
      }
      // The API has no revision precondition for v1. Another write can occur
      // after the comparison. A fresh scope check or GET cannot make it atomic.
      const saved = await saveCategoryMix(workspaceId, checked.rows);
      if (!current.current || (!saved.ok && retireOnScopeRefusal(saved))) return;
      if (saved.ok && legacyMatchesWrite(fresh, saved, checked.rows)) {
        setWeights({ ...EMPTY_LEGACY, hold: current.current.readId,
          notice: "Posting mix saved. It applies from the next posting slot." });
        void reload();
      } else if (saved.ok || mixWriteUnconfirmed(saved.status)) {
        const after = current.current.readId;
        setWeights((state) => ({ ...state, attempt: { after, rows: checked.rows }, notice: UNKNOWN_SAVE, error: null }));
        void reload();
      } else if (saved.error === "mix_protocol_required" || saved.error === "invalid_mix_unknown_source") {
        setWeights((state) => ({ ...state, hold: current.current!.readId, review: true,
          notice: "Check the current saved weights before trying again." }));
        void reload();
      } else {
        setWeights((state) => ({ ...state, error: mixRefusalCopy(saved.error, saved.status) }));
      }
    }, { before: () => setWeights((state) => ({ ...state, error: null, notice: null })) });
  }

  function editDraft(event: DraftEdit) {
    if (!current.current?.usable || operation.current) return;
    dispatch(event);
  }

  function cancelChange() {
    // The DOM can still show an enabled Cancel in the same event batch as
    // Confirm. Keep the pending preview available to reconcile the PUT.
    if (operation.current?.kind === "confirm_change") return;
    dispatch({ type: "change_cancelled" });
  }

  function discard() {
    if (operation.current) return;
    setWeights(EMPTY_LEGACY);
    dispatch({ type: "discard" });
  }

  return {
    flow, editDraft, weights, updateLegacy, reviewLegacy, saveLegacy, runV2, reload, discard, cancelChange,
    readId, adviceRevision: Math.max(latestRevision, observed.receiptRevision), activationUnavailable: inactiveRead === readId,
    confirmingChange: activeOperation?.kind === "confirm_change",
    savingDraft: activeOperation?.kind === "save_draft",
    foreignDraft, behind, held, usable, busy, policyScope, v1Review, v1Waiting, readAvailable,
    dirty: editable && (busy || legacyDraftDirty(weights.draft) || !!(flow.draft || flow.pending || flow.unconfirmed)),
  };
}

const MixDraftContext = createContext<ReturnType<typeof useMixDraftState> | null>(null);

function ScopedMixDrafts({ children, ...props }: ReadProps) {
  const draft = useMixDraftState(props);
  const unconfirmed = !!(draft.flow.unconfirmed || draft.weights.attempt);
  return (
    <MixDraftContext.Provider value={draft}>
      <MixDepartureGuard dirty={draft.dirty} busy={draft.busy} scopeHeld={draft.held} discard={draft.discard}>
        {draft.dirty && (
          <p className="text-sm text-muted-foreground" role="status">
            {draft.readAvailable ? null : unconfirmed ? `${UNKNOWN_SAVE} ` : "The saved posting mix is unavailable. Your work is held here. "}
            {STORAGE_DISCLOSURE}
          </p>
        )}
        <SourcePolicyEditors scopeVersion={draft.policyScope} source={draft.held || draft.behind ? null : props.source}>
          {children}
        </SourcePolicyEditors>
      </MixDepartureGuard>
    </MixDraftContext.Provider>
  );
}

/** A receipt can outlive the mix read it arrived with. A preview alone changes nothing. */
export function useMixReadEvidence() {
  const owner = useContext(MixDraftContext);
  // Discarding a draft cannot verify a lost save. Keep advice paused for
  // this Settings read, even when the user discards and switches tabs.
  const [uncertainRead, setUncertainRead] = useState<string | null>(null);
  if (!owner) return null;
  if (owner.flow.unconfirmed && uncertainRead !== owner.readId) setUncertainRead(owner.readId);
  return {
    latestRevision: owner.adviceRevision,
    activationUnavailable: owner.activationUnavailable,
    uncertain: owner.held || owner.confirmingChange || owner.savingDraft || uncertainRead === owner.readId,
  };
}

export function useMixDrafts() {
  const context = useContext(MixDraftContext);
  if (!context) throw new Error("Mix editor needs a verified draft owner");
  return context;
}

export function MixProtocolChanged({ discard, busy }: { discard: () => void; busy: boolean }) {
  return (
    <div role="status" className="space-y-2">
      <p>The workspace’s posting-mix format changed. Edits in the previous format can’t be applied here.</p>
      <Button type="button" variant="outline" onClick={discard} disabled={busy}>Discard previous mix edits</Button>
    </div>
  );
}

"use client";

import { createContext, useContext, useState, type ReactNode } from "react";
import { INITIAL_POLICY_FLOW, type PolicyFlow } from "@/lib/source-policy";
import { isInstagram, type SourceMix } from "@/lib/source-mix";

type PolicyEditor = { open: boolean; flow: PolicyFlow };
type PolicyEntry = { id: symbol; editor: PolicyEditor };
type UpdatePolicy = (edit: (editor: PolicyEditor) => PolicyEditor) => void;

const INITIAL_EDITOR: PolicyEditor = { open: false, flow: INITIAL_POLICY_FLOW };
const Editors = createContext<{
  entries: ReadonlyMap<string, PolicyEntry>;
  update: (sourceId: string, id: symbol, edit: Parameters<UpdatePolicy>[0]) => void;
} | null>(null);

/** Keep the policy's own revision and typed draft above temporary mix views.
 * Only a complete, verified source read can drop an entry for a removed source. */
export function SourcePolicyEditors({ source, scopeVersion, children }: {
  source: SourceMix | null;
  scopeVersion: number;
  children: ReactNode;
}) {
  const [observed, setObserved] = useState({ source: null as SourceMix | null, scopeVersion });
  const [entries, setEntries] = useState<ReadonlyMap<string, PolicyEntry>>(new Map());

  const changedScope = observed.scopeVersion !== scopeVersion;
  if (changedScope || (source && source !== observed.source)) {
    setObserved({ source, scopeVersion });
    setEntries(new Map(source?.rows.filter(isInstagram).map((row) => [
      row.sourceId, (!changedScope && entries.get(row.sourceId)) || { id: Symbol(), editor: INITIAL_EDITOR },
    ])));
  }

  function update(sourceId: string, id: symbol, edit: Parameters<UpdatePolicy>[0]) {
    setEntries((current) => {
      const entry = current.get(sourceId);
      // Ignore a late reply after this source was removed, even if its id has
      // since returned. A transient hold keeps the same entry and receipt.
      if (!entry || entry.id !== id) return current;
      const next = new Map(current);
      next.set(sourceId, { ...entry, editor: edit(entry.editor) });
      return next;
    });
  }

  return <Editors.Provider value={{ entries, update }}>{children}</Editors.Provider>;
}

export function usePolicyEditor(sourceId: string): [PolicyEditor, UpdatePolicy] {
  const owner = useContext(Editors);
  const [local, setLocal] = useState(INITIAL_EDITOR);
  if (!owner) return [local, setLocal];
  const entry = owner.entries.get(sourceId);
  if (!entry) return [INITIAL_EDITOR, () => {}];
  return [entry.editor, (edit) => owner.update(sourceId, entry.id, edit)];
}

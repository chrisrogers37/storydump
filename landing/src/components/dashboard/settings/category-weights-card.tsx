"use client";

import { SourceCode } from "./source-code";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import {
  cardRows, checkLegacyDraft, evenSplit, legacyDraftDirty, openLegacyDraft,
  type CategoryMixResponse, type LegacyDraft, type WeightMode,
} from "@/lib/category-mix";
import { MixProtocolChanged, useMixDrafts } from "./mix-drafts";

export function CategoryWeightsCard({ data, editable }: {
  workspaceId: string;
  data: CategoryMixResponse | null;
  editable: boolean;
}) {
  const owner = useMixDrafts();
  const { weights } = owner;
  if (owner.foreignDraft) return <MixProtocolChanged discard={owner.discard} busy={owner.busy} />;
  if (data === null || !owner.readAvailable || owner.v1Waiting) {
    return (
      <Card><CardContent className="space-y-2">
        <p role="status" className="text-sm text-muted-foreground">
          {weights.notice ?? "The mix could not be loaded just now. Check the saved mix before editing."}
        </p>
        <Button type="button" variant="outline" onClick={() => void owner.reload()}>Check saved mix</Button>
      </CardContent></Card>
    );
  }

  const rows = cardRows(data);
  const draft = weights.draft ?? openLegacyDraft(data);
  const check = checkLegacyDraft(draft);
  const dirty = legacyDraftDirty(weights.draft);
  const disabled = !editable || !owner.usable || owner.busy || owner.v1Review;

  function update(sourceId: string, value: LegacyDraft["values"][string]) {
    owner.updateLegacy((previous) => ({ ...previous, values: { ...previous.values, [sourceId]: value } }));
  }

  function setAll(mode: WeightMode) {
    const parts = evenSplit(rows.length);
    owner.updateLegacy((previous) => ({ ...previous, values: Object.fromEntries(rows.map((row, i) =>
      [row.sourceId, { mode, text: String(mode === "automatic" ? 0 : parts[i]) }],
    )) }));
  }

  return (
    <Card>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Each connected folder is a group. Give folders a share of posts, or
          leave them Automatic and they post in proportion to their files. Off
          keeps a folder synced but never posts from it. Subfolders are just
          structure — to weight two subfolders, connect them as folders. Rename
          folders freely; the weight follows the folder.
        </p>
        {weights.error && <Notice tone="error">{weights.error}</Notice>}
        {weights.notice && <Notice>{weights.notice}</Notice>}
        {owner.v1Review && weights.draft ? (
          <LegacyReview saved={data} draft={weights.draft} onKeep={owner.reviewLegacy}
            onDiscard={owner.discard} disabled={!editable || owner.busy} />
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No folders connected yet. {editable
              ? "Connect a Google Drive folder under Settings › Connections."
              : "Ask an owner or admin to connect a Google Drive folder."}
          </p>
        ) : (
          <>
            <ul className="divide-y">
              {rows.map((row) => {
                const value = draft.values[row.sourceId];
                return (
                  <li key={row.sourceId} className="flex flex-wrap items-center justify-between gap-3 py-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{row.name}</p>
                      <p className="text-xs text-muted-foreground">
                        {row.mediaCount} {row.mediaCount === 1 ? "file" : "files"}
                        {row.state !== "active" ? " · sync paused" : ""}
                        {!dirty ? ` · posts about ${row.effective}%` : ""}<SourceCode id={row.sourceId} />
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <select className="h-9 rounded-md border bg-background px-2 text-sm" value={value.mode} disabled={disabled}
                        onChange={(e) => update(row.sourceId, { mode: e.target.value as WeightMode, text: value.text })}
                        aria-label={`${row.name} weighting`}>
                        <option value="automatic">Automatic</option>
                        <option value="explicit">Weight</option>
                        <option value="off">Off</option>
                      </select>
                      {value.mode === "explicit" && (
                        <>
                          <Input type="text" inputMode="decimal" value={value.text} disabled={disabled} className="w-24"
                            onChange={(event) => update(row.sourceId, { ...value, text: event.target.value })}
                            aria-label={`${row.name} percent`} />
                          <span className="text-sm text-muted-foreground">%</span>
                        </>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
            {editable && (
              <div className="space-y-2">
                <p className="text-sm text-muted-foreground">{!check.ok
                  ? check.error === "sum_not_100" ? `Your weights total ${check.total}%. They must add up to 100%.`
                    : check.error === "all_off" ? "At least one folder has to post." : "Enter percentages between 0 and 100."
                  : dirty ? "Unsaved weights" : "Current saved weights"}</p>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setAll("automatic")}>Automatic for all</Button>
                  <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setAll("explicit")}>Split evenly</Button>
                  {dirty && <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={owner.discard}>Discard edits</Button>}
                  <Button type="button" size="sm" onClick={() => void owner.saveLegacy()} disabled={disabled || !check.ok || !dirty}>
                    {owner.busy ? "Checking saved weights…" : "Save mix"}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function LegacyReview({ saved, draft, onKeep, onDiscard, disabled }: {
  saved: CategoryMixResponse;
  draft: LegacyDraft;
  onKeep: () => void;
  onDiscard: () => void;
  disabled: boolean;
}) {
  const before = new Map(draft.base.rows.map((row) => [row.source_id, row]));
  const current = new Map(saved.rows.map((row) => [row.source_id, row]));
  return (
    <div className="space-y-2">
      <p role="status">Review your unsaved weights beside the current saved weights.</p>
      <ul className="space-y-1 text-sm">
        {[...new Set([...current.keys(), ...before.keys()])].map((id) => {
          const row = current.get(id);
          const old = before.get(id);
          const value = old && draft.values[id];
          const savedRatio = row?.ratio;
          const savedWeight = savedRatio === null ? "Automatic" : savedRatio === 0 ? "Off"
            : savedRatio === undefined ? "—" : `${Number((savedRatio * 100).toFixed(4))}%`;
          const change = !row ? "removed" : !old ? "added" : old.ratio !== row.ratio ? "weight changed" : "same weight";
          return (
            <li key={id}>
              {row?.name ?? old?.name}: yours {value ? value.mode === "explicit" ? `${value.text}%` : value.mode === "off" ? "Off" : "Automatic" : "—"}
              {" · "}saved {savedWeight} · {change}
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" onClick={onKeep} disabled={disabled}>Use my weights on the current mix</Button>
        <Button type="button" size="sm" variant="outline" onClick={onDiscard} disabled={disabled}>Discard my weights</Button>
      </div>
    </div>
  );
}

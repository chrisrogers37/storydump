"use client";

import { Repeat2 } from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { settingsRefusalCopy, submitSettingsChange } from "@/lib/command-client";
import { readTtl } from "@/lib/settings-defaults";
import { ReviewSetting, SettingWriteStatus, useSettingDraft, useSettingsWrite } from "./editor-read-state";
import { Unavailable } from "./unavailable";

type TtlKey = "repost_ttl_days" | "skip_ttl_days";
type Props = {
  workspaceId: string;
  editable: boolean;
  repostTtlDays: number | null | undefined;
  skipTtlDays: number | null | undefined;
  defaults: Record<TtlKey, number | undefined>;
  onError: (message: string | null) => void;
};

export function RepostCadenceCard({ workspaceId, editable, repostTtlDays, skipTtlDays, defaults, onError }: Props) {
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-2 text-lg sm:text-xl"><Repeat2 aria-hidden className="size-5 text-tap-ink" />Repost cadence</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          How long a media item must wait before becoming eligible to post again,
          and how long a manual <span className="font-mono">Skip</span> defers an item.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          <CadenceField id="repost-ttl" label="Repost lock (days)" field="repost_ttl_days"
            stored={repostTtlDays} fallback={defaults.repost_ttl_days} {...{ workspaceId, editable, onError }} />
          <CadenceField id="skip-ttl" label="Skip lock (days)" field="skip_ttl_days"
            stored={skipTtlDays} fallback={defaults.skip_ttl_days} {...{ workspaceId, editable, onError }} />
        </div>
      </CardContent>
    </Card>
  );
}

function CadenceField({ id, label, field, workspaceId, editable, stored, fallback, onError }: {
  id: string;
  label: string;
  field: TtlKey;
  workspaceId: string;
  editable: boolean;
  stored: number | null | undefined;
  fallback: number | undefined;
  onError: Props["onError"];
}) {
  const value = stored === null ? fallback : stored;
  const saved = value === undefined ? undefined : String(value);
  const write = useSettingsWrite(field, value === undefined ? undefined : stored);
  // The inherited 30 and an explicit 30 are different baselines.
  const baseline = saved === undefined ? undefined : JSON.stringify([stored, saved]);
  const draft = useSettingDraft(saved, baseline, write);
  const entered = /^\d+$/.test(draft.value) ? readTtl(Number(draft.value)) : undefined;
  const disabled = !editable || write.blocked || draft.review;

  async function save() {
    if (disabled || entered === undefined || entered === stored) return;
    onError(null);
    const refusal = await write.submit(entered, () => submitSettingsChange(workspaceId, { [field]: entered }), draft.submission);
    if (refusal && !refusal.ok) onError(settingsRefusalCopy(refusal.error, refusal.status));
  }

  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      {saved === undefined ? <Unavailable /> : (
        <>
          <div className="flex gap-2">
            <Input id={id} type="text" inputMode="numeric" value={draft.value} className="max-w-[120px] pointer-coarse:min-h-11"
              disabled={disabled} onChange={(event) => draft.edit(event.target.value)} />
            {editable && (
              <Button type="button" onClick={save} disabled={disabled || entered === undefined || entered === stored}>
                {write.sending ? "Saving…" : "Save"}
              </Button>
            )}
          </div>
          {stored === null && draft.value === saved && <p className="text-xs text-muted-foreground">Using the default</p>}
          {draft.review && <ReviewSetting saved={saved} disabled={!editable || write.blocked} review={draft.reviewAgainst} reload={draft.reload} />}
        </>
      )}
      <SettingWriteStatus write={write} />
    </div>
  );
}

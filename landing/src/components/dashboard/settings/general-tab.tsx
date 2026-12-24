"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Notice } from "@/components/ui/notice";
import { useOtherDeviceZone } from "@/components/dashboard/device-check-time";
import {
  settingsRefusalCopy,
  submitRenameWorkspace,
  submitCommand,
  submitSettingsChange,
} from "@/lib/command-client";
import type { SettingsView } from "@/lib/dashboard-payloads";
import { accountScheduleSummary, PAUSED_CHECKS_COPY, slotLabels, timeZoneOptions } from "@/lib/schedule";
import type { Destination } from "@/lib/types";
import { WORKSPACE_NAME_MAX } from "@/lib/workspace-name";
import { DangerZoneCard } from "./danger-zone-card";
import { RepostCadenceCard } from "./repost-cadence-card";
import { ArrowDown, Building2, CalendarClock, ChevronDown, Globe2, SlidersHorizontal } from "lucide-react";
import { Unavailable } from "./unavailable";
import { RetrySettings, useScheduleDraft } from "./schedule-draft";
import { useScheduleHeading } from "./settings-tabs";
import { ReviewSetting, SettingWriteStatus, useSettingDraft, useSettingsWrite } from "./editor-read-state";

/**
 * ── The writes here reach the port ─────────────────────────────────────
 *
 * The schedule and the settings-backed switches write one `settings_change`
 * on the command client (#1057), which carries the `Idempotency-Key` the port
 * requires and mints a fresh submission identity per save.
 *
 * The schedule needs the current admin role and all four saved values.
 * Its draft lives above the tab so it survives an unavailable Settings read.
 *
 * ── Not every toggle on this screen is a `settings_change` ──────────────
 *
 * Two of the three are (`dry_run_mode`, and the one this tier calls
 * `enable_instagram_api`, which the workspace row calls
 * `api_publishing_enabled`). `is_paused` is not in the port's settings
 * allowlist — pausing is `pause_workspace` / `resume_workspace`, one command
 * per direction — so its row carries `command` instead of a key and the
 * switch submits whichever direction it moves in. A row with no source on
 * this tier is left out rather than shown as permanently "not available".
 */

const HOUR_OPTIONS = Array.from({ length: 24 }, (_, i) => ({
  value: String(i),
  label: i === 0 ? "12 AM" : i < 12 ? `${i} AM` : i === 12 ? "12 PM" : `${i - 12} PM`,
}));

type ToggleKey = "is_paused" | "dry_run_mode" | "enable_instagram_api";

/**
 * What a saved schedule means, said exactly. The clock advances an account's
 * cursor from the slot it already holds (`fn_next_slot`, under the settings
 * in force at that tick), so a post already on the clock keeps its time; an
 * account carrying its own posting override never adopts the workspace's
 * hours (`COALESCE(account, workspace)` in the tick), hence "accounts on the
 * workspace schedule"; and a workspace being deleted has no clock until it
 * is restored (the tick skips it). Exported so the wording is pinned.
 */
export function scheduleSavedNotice(workspaceState: string): string {
  // `ck_ws_state` also admits `suspended`, which nothing writes; it
  // would read "restored" here, which is the closest true sentence.
  if (workspaceState !== "active") {
    return "Schedule saved. It applies once the workspace is restored.";
  }
  return (
    "Schedule saved. A post already on the clock keeps its time; from the next one, " +
    "accounts on the workspace schedule follow the new hours and cadence."
  );
}

/**
 * THE predicate for "this switch moves". Exported because the #1155 gate
 * asserts against it: a test that restated it would agree with itself while
 * diverging from what ships — a hand-rolled copy of a shipped rule is a copy
 * that can be wrong on its own.
 */
export function isLiveToggle(row: {
  settingsKey: string | null;
  command?: { on: string; off: string };
  inertReason?: string;
}): boolean {
  return (row.settingsKey !== null || row.command !== undefined) && !row.inertReason;
}

/**
 * `settingsKey` is the column name the PORT accepts, or null when this toggle
 * is not a `settings_change` at all. The mapping is stated once here rather
 * than inferred at the call site — and a toggle added without one is inert by
 * default rather than live and refused.
 *
 * **A switch is live only when the port accepts the write AND something reads
 * the value.** `settingsKey` alone answers the first half, and taking it as
 * settling both is #1155: a save that confirms and does nothing manufactures
 * a belief. Every switch on this screen has its reader — the publish leg reads
 * `dry_run_mode` and `api_publishing_enabled`, the clock, the prompt sweep and
 * the publish leg read `is_paused` — and a row with none is left out.
 *
 * So `inertReason` answers "why does this switch not move", which has
 * THREE causes, not two, and the string says which:
 *   1. no command at all (`settingsKey: null` and no `command`) — none here
 *   2. no column to read (`settings[key] === null`) — renders `Unavailable`
 *   3. **the write lands and nothing consumes it** — the #1155 case
 *
 * Cause 3 keeps its real `settingsKey`, because saying `null` would claim the
 * port has no such setting, which is false and would send the next person to
 * add a command that already exists.
 */
type ToggleRow = {
  key: ToggleKey;
  label: string;
  description: string;
  /** The `settings_change` key this switch writes — null for a command-backed one. */
  settingsKey: string | null;
  /**
   * A switch that is not a `settings_change` at all: two commands, one per
   * direction (`is_paused` → `pause_workspace` / `resume_workspace`).
   */
  command?: { on: string; off: string };
  /**
   * Why this switch does not move. Required when it has neither a key nor a
   * command, and also set when the port accepts the write but nothing acts on
   * the value.
   */
  inertReason?: string;
};

export const TOGGLES: ToggleRow[] = [
  {
    key: "is_paused",
    label: "Pause Posting",
    description:
      "Pause new regular checks and hold pending publishing work until the workspace resumes.",
    // Not a `settings_change`: pausing is two commands, one per direction,
    // and the clock, the prompt sweep and the publish leg all read the flag.
    settingsKey: null,
    command: { on: "pause_workspace", off: "resume_workspace" },
  },
  {
    key: "dry_run_mode",
    label: "Dry Run Mode",
    description:
      "Simulate publishing for new API approvals. Existing jobs keep the mode they were created with.",
    settingsKey: "dry_run_mode",
  },
  {
    key: "enable_instagram_api",
    label: "Post to Instagram for me",
    // Approvals act only while this is on (`ApprovalsCard`), and the
    // positions and flags people set are kept while it is off.
    description:
      "Let Storydump request publishing for eligible approvals. Rules can approve Stories without a tap. When this is off, waiting approvals return to Queue for review at their next attempt. A post already in progress can finish.",
    // Renamed once at the read seam (`dashboard-payloads.ts`); the port's name
    // is what goes on the wire.
    settingsKey: "api_publishing_enabled",
  },
];

export function GeneralTab({
  settings,
  accounts = [],
  workspaceId,
  workspaceState,
  isOwner,
  isAdmin,
  categoryMix,
  approvals,
}: {
  settings: SettingsView;
  accounts?: Destination[];
  workspaceId: string;
  workspaceState: string;
  isOwner: boolean;
  isAdmin: boolean;
  /** The Category mix card, rendered right after the schedule it shapes. */
  categoryMix?: React.ReactNode;
  /**
   * The Approvals card, right after the Toggles card whose
   * Post to Instagram for me switch it depends on. Its own card, not a row of
   * the toggles: a position is a three-way choice, and the toggles are
   * booleans.
   */
  approvals?: React.ReactNode;
}) {
  const router = useRouter();
  const schedule = useScheduleDraft();
  const { current, fields, hasDraft, preview, review, saving: savingSchedule, startSave } = schedule;
  const scheduleHeading = useScheduleHeading();
  const held = savingSchedule || review || !schedule.allowed;
  const draftSlots = hasDraft && preview
    ? slotLabels(preview.posting_hours_start, preview.posting_hours_end, preview.posts_per_day)
    : [];
  const savedSlots = current
    ? slotLabels(Number(current.posting_hours_start), Number(current.posting_hours_end), Number(current.posts_per_day))
    : [];
  const accountSchedules = accounts
    .filter((account) => account.state === "active" && account.credential_status === "active")
    .map((account) => ({ id: account.id, summary: accountScheduleSummary(account, settings) }))
    .filter(({ summary }) => summary && (accounts.length === 1 || summary.hasOverride));
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<
    | { card: "schedule"; text: string; state: string; key: string }
    | null
  >(null);
  // Retire the confirmation as soon as the read, viewer or clock state
  // differs. A later return to the same values is not another save.
  if (notice?.card === "schedule" &&
      (notice.key !== schedule.currentKey || notice.state !== workspaceState)) {
    setNotice(null);
  }
  // The child cards report through `onError`; a refusal there must not leave
  // a green "saved" standing above the red box it caused.
  const report = (message: string | null) => {
    setNotice(null);
    setError(message);
  };

  // The command replaces the whole tuple. Check the draft against the
  // latest observed schedule here as well as on the button. The API does
  // not guard against changes that this page has yet to observe.
  function saveSchedule() {
    const submission = schedule.beginSave();
    if (!submission) return;
    report(null);
    startSave(async () => {
      const result = await submitSettingsChange(workspaceId, submission.change);
      if (!result.ok) {
        submission.refuse(settingsRefusalCopy(result.error, result.status));
        return;
      }
      startSave(() => {
        schedule.accepted();
        setNotice({
          card: "schedule",
          key: submission.key,
          text: scheduleSavedNotice(workspaceState),
          state: workspaceState,
        });
        router.refresh();
      });
    });
  }

  return (
    <div className="space-y-5">
      {error && (
        <Notice tone="error" className="mb-4">
          {error}
        </Notice>
      )}

      <Card className="gap-5">
        <CardHeader className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle ref={scheduleHeading} role="heading" aria-level={2} tabIndex={-1} className="flex items-center gap-2 text-base min-[354px]:text-lg sm:text-xl">
            <CalendarClock className="size-5" aria-hidden />
            Posting schedule
          </CardTitle>
          {approvals && (
            <a href="#approvals" className="inline-flex min-h-8 items-center gap-1 text-xs sm:text-sm font-medium text-muted-foreground hover:text-foreground hover:underline">
              Approvals <ArrowDown aria-hidden className="size-3.5" />
            </a>
          )}
        </CardHeader>
        <CardContent className="space-y-5">
          {!current || !fields ? (
            <>
              <Notice>We couldn’t read the full posting schedule. Try again before editing.</Notice>
              <RetrySettings />
            </>
          ) : (
            <>
              {!schedule.allowed && (
                <Notice>Only a workspace admin or owner can change this schedule.</Notice>
              )}
              {review && (
                <Notice>
                  <p>Compare the latest saved schedule with your draft below.</p>
                  <p className="mt-2 font-medium">
                    Saved schedule · {current.posts_per_day} per day ·{" "}
                    {HOUR_OPTIONS[Number(current.posting_hours_start)].label} to{" "}
                    {HOUR_OPTIONS[Number(current.posting_hours_end)].label} ({current.tz})
                  </p>
                  <p className="mt-2">Save Schedule will replace all four values, including the time zone.</p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button type="button" variant="outline" disabled={savingSchedule} onClick={schedule.keep}>
                      Keep my edits
                    </Button>
                    <Button type="button" variant="outline" disabled={savingSchedule} onClick={schedule.reload}>
                      Reload saved schedule
                    </Button>
                  </div>
                </Notice>
              )}
              <div className="relative isolate overflow-hidden rounded-xl bg-gradient-to-r from-paper to-tap/15 p-3.5 sm:px-5 sm:py-4">
                <ScheduleArtwork />
                <div className="relative space-y-1.5 sm:w-2/3">
                  <p className="text-xs font-semibold text-muted-foreground">Saved check times</p>
                  <p className="sr-only">Saved workspace check times are {savedSlots.join(", ")} ({current.tz}).</p>
                  <p aria-hidden className="flex flex-wrap gap-x-2.5 gap-y-1 font-semibold tracking-tight tabular-nums sm:gap-x-5">
                    {savedSlots.map((time) => (
                      <span key={time} className={savedSlots.length > 6 ? "text-sm" : "text-[clamp(0.875rem,4.25vw,1.125rem)] sm:text-2xl"}>{time}</span>
                    ))}
                  </p>
                  <p aria-hidden className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Globe2 className="size-3.5" />{current.tz}
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-3 gap-x-3 gap-y-4 sm:grid-cols-[1fr_1fr_1fr_1.6fr] sm:gap-4">
                <div className="space-y-2">
                  <Label className="whitespace-nowrap text-xs sm:text-sm" htmlFor="posts-per-day">Posts per day</Label>
                  <Input
                    id="posts-per-day"
                    inputMode="numeric"
                    value={fields.posts_per_day}
                    disabled={held}
                    onChange={(e) => schedule.change({ posts_per_day: e.target.value })}
                  />
                </div>
                {([
                  ["posting_hours_start", "Start hour"],
                  ["posting_hours_end", "End hour"],
                ] as const).map(([key, label]) => (
                  <div key={key} className="space-y-2">
                    <Label className="text-xs sm:text-sm" htmlFor={key}>{label}</Label>
                    <Select
                      disabled={held}
                      value={fields[key]}
                      onValueChange={(value) => schedule.change({ [key]: value })}
                    >
                      <SelectTrigger id={key} className="w-full gap-1 px-2 sm:px-3">
                        <SelectValue>{HOUR_OPTIONS[Number(fields[key])]?.label}</SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        {HOUR_OPTIONS.map((h) => (
                          <SelectItem key={h.value} value={h.value}>
                            {h.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ))}
                <div className="col-span-3 min-w-0 space-y-2 sm:col-span-1">
                  <Label className="sm:leading-5" htmlFor="schedule-zone">Time zone</Label>
                  <Select
                    disabled={held}
                    value={fields.tz}
                    onValueChange={(tz) => schedule.change({ tz })}
                  >
                    <SelectTrigger id="schedule-zone" className="w-full">
                      <SelectValue>{fields.tz}</SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      {timeZoneOptions(fields.tz).map((zone) => (
                        <SelectItem key={zone} value={zone}>
                          {zone}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              {schedule.allowed && fields.tz === current.tz && (
                <DeviceZoneOffer zone={current.tz} disabled={savingSchedule || review}
                  onUse={(tz) => schedule.change({ tz })} />
              )}
              {hasDraft && preview && (
                <p className="text-sm text-muted-foreground">
                  Unsaved draft check times are {draftSlots.join(", ")} ({preview.tz}).
                </p>
              )}
              {!preview && (
                <Notice>Enter a whole number from 1 to 50 and choose both hours and a time zone.</Notice>
              )}
              {schedule.refusal && <Notice tone="error">{schedule.refusal}</Notice>}
              {notice?.card === "schedule" && (
                <Notice tone="success">{notice.text}</Notice>
              )}
            </>
          )}
          {current && (
            <p className="text-sm text-muted-foreground">
              At each check, Storydump looks for eligible media. If nothing qualifies, there’s no Story to review.
            </p>
          )}
          {settings.is_paused === true && <Notice>{PAUSED_CHECKS_COPY}</Notice>}
          {accountSchedules.length > 0 && (
            <ul className="space-y-1 text-sm text-muted-foreground">
              {accountSchedules.map(({ id, summary }) => summary && (
                <li key={id} className="wrap-anywhere">
                  {summary.hasOverride ? (
                    <>{summary.label}’s account schedule with overrides · {summary.details}.</>
                  ) : (
                    <details className="group/account">
                      <summary className="flex cursor-pointer list-none items-center gap-1 font-medium text-foreground [&::-webkit-details-marker]:hidden">
                        Account schedule for {summary.label}
                        <ChevronDown aria-hidden className="size-4 shrink-0 group-open/account:rotate-180" />
                      </summary>
                      <p className="mt-1">{summary.details}</p>
                    </details>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap items-start justify-between gap-3 border-t pt-4">
            {isOwner && (
              <details className="group/tip max-w-md py-2 text-sm">
                <summary className="flex cursor-pointer list-none items-center gap-1 font-medium [&::-webkit-details-marker]:hidden">
                  Starting out?<ChevronDown aria-hidden className="size-4 group-open/tip:rotate-180" />
                </summary>
                <p className="mt-2 text-muted-foreground">
                  Try one daily check at 10 AM in your time zone, with a 10 AM–6 PM window.
                  With direct publishing off, review Stories in Queue and post them yourself in Instagram.
                </p>
              </details>
            )}
            <Button className="ml-auto" type="button" onClick={saveSchedule} disabled={held || !preview}>
              {savingSchedule ? "Saving..." : "Save Schedule"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {categoryMix}

      {/*
        CaptionStyleCard is NOT rendered: the control does not work.
        `caption_style` is read by no code in the tier — `prompts.render_card`
        takes no style argument and always emits `📸 {who}` with separators,
        which is exactly what the card's "Enhanced" option describes. So
        "Enhanced" is honest and "Simple" is not: selecting it would save
        successfully, the card would re-read and show "Simple", and every
        approval card would stay emoji-formatted.

        Left out rather than reduced to a one-option select or a disabled
        control, and no flag gates it (#1344): a permanently-false affordance
        has a longer half-life than the one being removed, because someone
        eventually flips it to see what happens (#1070). The column, the CHECK
        and the port's allowlist are in place; `render_card` is the piece that
        does not honour the style (#1366, #1363: a control is a promise that
        something happens).
      */}

      <RepostCadenceCard
        editable={isAdmin}
        repostTtlDays={settings.repost_ttl_days}
        skipTtlDays={settings.skip_ttl_days}
        defaults={settings.defaults}
        workspaceId={workspaceId}
        onError={report}
      />

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg"><SlidersHorizontal aria-hidden className="size-5" />Posting controls</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {!isAdmin && <p className="text-sm text-muted-foreground">Only an admin can change posting controls.</p>}
          {TOGGLES.map((row, index) => (
            <div key={row.key}>
              {index > 0 && <Separator className="mb-4" />}
              <PostingToggle
                row={row}
                saved={settings[row.key]}
                workspaceId={workspaceId}
                editable={isAdmin}
                onError={report}
              />
            </div>
          ))}
        </CardContent>
      </Card>

      {approvals}
    </div>
  );
}

export function WorkspaceSettings({ workspaceId, workspaceName, workspaceState, restorableUntil, isOwner, isAdmin }: {
  workspaceId: string;
  workspaceName: string;
  workspaceState: string;
  restorableUntil: string | null;
  isOwner: boolean;
  isAdmin: boolean;
}) {
  const [error, report] = useState<string | null>(null);
  return (
    <div className="space-y-5">
      {error && <Notice tone="error">{error}</Notice>}
      <WorkspaceNameEditor
        workspaceId={workspaceId}
        savedName={workspaceName}
        editable={isAdmin}
        onError={report}
      />

      {/*
        Owner-only, and gated HERE rather than left to the port's 403: a delete
        control an admin cannot use is a promise the screen cannot keep, the
        same shape as the toggles above (#1155).
      */}
      {isOwner && (
        <DangerZoneCard
          workspaceId={workspaceId}
          workspaceName={workspaceName}
          state={workspaceState}
          restorableUntil={restorableUntil}
        />
      )}
    </div>
  );
}

/** Names both clocks when this device isn't on the workspace's, and fills in the form's zone. Saving stays with Save Schedule. */
function DeviceZoneOffer({ zone, disabled, onUse }: {
  zone: string;
  disabled: boolean;
  onUse: (zone: string) => void;
}) {
  const deviceZone = useOtherDeviceZone(zone);
  if (!deviceZone) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <p className="text-sm text-muted-foreground">Workspace time uses {zone}. This device uses {deviceZone}.</p>
      <Button type="button" variant="outline" disabled={disabled} onClick={() => {
        onUse(deviceZone);
        // The button leaves with this tap, so the focus moves to the field it filled.
        document.getElementById("schedule-zone")?.focus();
      }}>
        Use this device’s zone
      </Button>
    </div>
  );
}

/** Decorative landscape. Only the saved schedule above describes actual times. */
function ScheduleArtwork() {
  return (
    <svg aria-hidden viewBox="0 0 360 128" preserveAspectRatio="xMaxYMax slice"
      className="absolute right-0 bottom-0 -z-10 w-2/5 text-tap [mask-image:linear-gradient(to_right,transparent,black_48%)] sm:h-full sm:w-1/3">
      <circle cx="238" cy="75" r="49" fill="currentColor" />
      <circle cx="238" cy="75" r="61" fill="none" stroke="currentColor" strokeOpacity=".35" strokeDasharray="2 5" />
      <path d="M0 93Q51 46 123 76T262 83Q318 57 360 61V128H0" fill="#ffbc87" />
      <path d="M0 110Q77 67 173 92T308 85Q340 68 360 70V128H0" fill="#ff8654" />
      <path d="M0 120Q120 85 198 110T360 85V128H0" fill="currentColor" />
      <path d="M105 39q7-1 11 5 2-8 11-9m19-11q5 0 8 4 1-5 7-6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
    </svg>
  );
}

function WorkspaceNameEditor({ workspaceId, savedName, editable, onError }: {
  workspaceId: string;
  savedName: string;
  editable: boolean;
  onError: (message: string | null) => void;
}) {
  const saved = savedName.trim() || undefined;
  const write = useSettingsWrite("workspace-name", saved);
  const draft = useSettingDraft(saved, saved, write);
  const name = draft.value.trim();
  const disabled = !editable || write.blocked || draft.review || !name || name === saved || name.length > WORKSPACE_NAME_MAX;

  async function save() {
    if (disabled) return;
    onError(null);
    const refusal = await write.submit(name, () => submitRenameWorkspace(workspaceId, name), draft.submission);
    if (refusal && !refusal.ok) onError(settingsRefusalCopy(refusal.error, refusal.status));
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg"><Building2 aria-hidden className="size-5" />Workspace</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <Label htmlFor="workspace-name">Workspace name</Label>
        {saved === undefined ? <Unavailable /> : (
          <Input id="workspace-name" value={draft.value} maxLength={WORKSPACE_NAME_MAX}
            disabled={!editable || write.blocked || draft.review}
            onChange={(event) => draft.edit(event.target.value)} />
        )}
        {draft.review && saved !== undefined && (
          <ReviewSetting saved={saved} review={draft.reviewAgainst} reload={draft.reload} disabled={write.blocked || !editable} />
        )}
        {editable && <Button type="button" disabled={disabled} onClick={save}>{write.sending ? "Saving..." : "Save Name"}</Button>}
        <SettingWriteStatus write={write} />
      </CardContent>
    </Card>
  );
}

function PostingToggle({ row, saved, workspaceId, editable, onError }: {
  row: ToggleRow;
  saved: boolean | null;
  workspaceId: string;
  editable: boolean;
  onError: (message: string | null) => void;
}) {
  const write = useSettingsWrite(row.key, saved ?? undefined);
  const disabled = !editable || write.blocked || !isLiveToggle(row);

  async function change(next: boolean) {
    if (disabled || next === saved) return;
    const command = row.command;
    const key = row.settingsKey;
    const send = command
      ? () => submitCommand(workspaceId, next ? command.on : command.off)
      : key !== null ? () => submitSettingsChange(workspaceId, { [key]: next }) : null;
    if (!send) return;
    onError(null);
    const refusal = await write.submit(next, send);
    if (refusal && !refusal.ok) onError(settingsRefusalCopy(refusal.error, refusal.status));
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-4">
        <div className="space-y-0.5">
          <Label>{row.label}</Label>
          <p className="text-sm text-muted-foreground">{row.description}</p>
        </div>
        {saved === null ? <Unavailable /> : (
          <Switch checked={saved} disabled={disabled} aria-label={row.label} onCheckedChange={change} />
        )}
      </div>
      {!isLiveToggle(row) && row.inertReason && <p className="text-sm text-muted-foreground">{row.inertReason}</p>}
      <SettingWriteStatus write={write} />
    </div>
  );
}

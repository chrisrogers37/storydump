"use client";

import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import Link from "next/link";
import { TELEGRAM_ID } from "@/lib/fragment-scroll";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { RULE_LABELS } from "@/lib/approvals";
import {
  NO_PUSH_BINDING,
  scheduleOverrideCopy,
  scheduleRefusalCopy,
  submitScheduleItem,
  unanswered,
  type SchedulePlan,
  type ScheduleResult,
} from "@/lib/command-client";
import type { MediaRow } from "@/lib/dashboard-payloads";
import {
  LIVE_ACCOUNT_STATES,
  destinationIsActive,
  destinationName,
  destinationStateBadge,
} from "@/lib/destination";
import { QUEUE_HREF, formatSlot } from "@/lib/intents";
import {
  NO_REPEAT,
  describeRepeat,
  isRepeatRule,
  isoWeekday,
  repeatPeriod,
  ruleFromForm,
  withDate,
  type RepeatForm,
} from "@/lib/repeat";
import { RepeatFields } from "@/components/dashboard/media/repeat-fields";
import { ScheduleWeek, shortDate, useScheduleWeek } from "@/components/dashboard/media/schedule-week";
import { cn, describedBy } from "@/lib/utils";
import type { ScheduleTargets } from "@/lib/library-schedule";
import { calendarPlace, type SavedStory } from "@/lib/schedule-week";
import type { Destination } from "@/lib/types";
import { instant } from "@/lib/zoned-dates";

/**
 * Schedule…: plan one library item onto one account at a chosen time
 * (#1413). The workspace's approval and publishing rules apply when due.
 *
 * The time is the ACCOUNT's. A person types a date and a time, the dialog
 * names the zone, and the port resolves it there (`schedule_item`). Nothing
 * here converts a time between zones, so the browser's own zone plays no part.
 *
 * What the dialog says, and what a press asks for, is decided by the pure
 * functions below, which `schedule-dialog.test.ts` pins; the component holds
 * state, the tries that got no answer included.
 *
 * A regular Library plan may repeat (#485). A shortlist pick is always one
 * extra Story and never overrides a lock.
 */

export type ScheduleZone = { zone: string; source: "account" | "workspace" | "default" };

/** The clock a planned time is read on: the port's `COALESCE(a.tz, w.tz)`, then its UTC fallback (`_tz`). */
export function scheduleZone(
  account: Pick<Destination, "tz">,
  workspaceTz: string | null,
): ScheduleZone {
  if (account.tz) return { zone: account.tz, source: "account" };
  if (workspaceTz) return { zone: workspaceTz, source: "workspace" };
  return { zone: "UTC", source: "default" };
}

export function zoneNote({ zone, source }: ScheduleZone): string {
  switch (source) {
    case "account":
      return `In ${zone}, this account's time zone.`;
    case "workspace":
      return `In ${zone}, the workspace's time zone.`;
    case "default":
      return "In UTC: no time zone is set for this account or the workspace.";
  }
}

/** An account as the picker lists it: named as its Accounts row is, with its state when not active. */
export function accountChoiceLabel(
  account: Pick<Destination, "display_name" | "handle" | "state">,
): string {
  const name = destinationName(account);
  return destinationIsActive(account.state)
    ? name
    : `${name} — ${destinationStateBadge(account.state).label}`;
}

/**
 * The accounts the picker offers: those `schedule_item` takes. The listing
 * drops only `disabled`, so a `moved` account would be offered and refused,
 * and a reload shows it again.
 */
export function plannableAccounts<T extends Pick<Destination, "state">>(
  accounts: readonly T[],
): T[] {
  return accounts.filter((account) => LIVE_ACCOUNT_STATES.includes(account.state));
}

/**
 * The account a press schedules onto: the one picked, else the first active
 * one, else the first. A pick no longer listed falls back the same way, so the
 * picker never shows no choice beside a Schedule button that cannot be pressed.
 */
export function pickedAccount<T extends Pick<Destination, "id" | "state">>(
  accounts: readonly T[],
  accountId: string,
): T | null {
  return (
    accounts.find((account) => account.id === accountId) ??
    accounts.find((account) => destinationIsActive(account.state)) ??
    accounts[0] ??
    null
  );
}

/** A Story's time and the zone it reads in, which place it on the Calendar. */
type Slot = { at: string; tz: string };

const slotCopy = ({ at, tz }: Slot) => `${formatSlot(at, tz)} (${tz})`;

export type ScheduledOutcome = {
  when: string | null;
  slot: Slot | null;
  repeats: string | null;
  noChat: boolean;
};

/** What the dialog may say once the port has planned the story: only what its answer says. */
export function scheduledOutcome(data: Record<string, unknown>): ScheduledOutcome {
  const at = data.schedule_slot_at;
  const tz = data.tz;
  const slot = typeof at === "string" && typeof tz === "string" ? { at, tz } : null;
  return {
    when: slot && slotCopy(slot),
    slot,
    repeats: isRepeatRule(data.repeat) ? describeRepeat(data.repeat) : null,
    noChat: Array.isArray(data.warnings) && data.warnings.includes(NO_PUSH_BINDING),
  };
}

/**
 * The same, once a retry finds that the first try planned the story: a replay
 * carries nothing, so this is what that try asked for. The time shows as typed.
 */
export function askedOutcome({ localAt, repeat }: SchedulePlan, tz: string): ScheduledOutcome {
  return {
    when: `${formatSlot(`${localAt}Z`, "UTC")} (${tz})`,
    slot: null,
    repeats: repeat
      ? describeRepeat({ every: 1, days: [isoWeekday(localAt.slice(0, 10))], ...repeat, at: localAt.slice(11, 16) })
      : null,
    noChat: false,
  };
}

type ScheduleFrom = "form" | "confirm" | "shortlist";

export type ScheduleStep =
  | { kind: "done"; outcome: ScheduledOutcome }
  | { kind: "confirm"; copy: string }
  | { kind: "withdrawn"; copy: string }
  | { kind: "unanswered"; copy: string }
  | { kind: "refused"; copy: string; takenAt?: string };

/**
 * Only an ordinary Library form can offer an override, once and on the
 * port's word (`facts.overridable`). No answer settles nothing, and once
 * a try got none (`maybePlanned`) no sentence says that nothing happened.
 * `takenAt` is the time of the story that already has the item, unless it is
 * being cancelled.
 */
export function scheduleStep(result: ScheduleResult, from: ScheduleFrom, maybePlanned = false): ScheduleStep {
  if (result.ok) return { kind: "done", outcome: scheduledOutcome(result.data) };
  if (from === "form" && result.error === "locked" && result.facts?.overridable === true) {
    return { kind: "confirm", copy: scheduleOverrideCopy(result.facts) };
  }
  const copy = scheduleRefusalCopy(result.error, result.status, result.facts, maybePlanned);
  if (unanswered(result.status)) return { kind: "unanswered", copy };
  if (from === "shortlist" && ["locked", "media_unsuitable", "not_found"].includes(result.error)) {
    return { kind: "withdrawn", copy };
  }
  const existing = result.facts?.existing;
  return { kind: "refused", copy, takenAt: existing?.cancel_requested ? undefined : existing?.schedule_slot_at };
}

/**
 * What one press sends. The step it is pressed from decides the override, so
 * no button chooses it: only the question `scheduleStep` opened on the port's
 * word sends `override_locks`, and the form never does.
 */
export function schedulePlan(
  from: ScheduleFrom,
  pick: Omit<SchedulePlan, "overrideLocks">,
): SchedulePlan {
  if (from === "shortlist") return { accountId: pick.accountId, itemId: pick.itemId, localAt: pick.localAt };
  return from === "confirm" ? { ...pick, overrideLocks: true } : { ...pick };
}

/** Why a press planned nothing, and where the Story already there is, when that is why. */
type Notice = { copy: string; place?: Slot | "queue" };

/**
 * What to say of the Story that already has the item, once the port sends its
 * time. One still to come is on the Calendar. Once its time has passed it is in
 * the Queue, waiting for a person or on its way out.
 */
function takenNotice(slot: Slot, now: Date): Notice {
  return instant(slot.at) > now
    ? { copy: `This item is already scheduled on that account for ${slotCopy(slot)}.`, place: slot }
    : { copy: "This item is already waiting to post on that account.", place: "queue" };
}

type Phase =
  | { kind: "form"; notice: Notice | null }
  | { kind: "confirm"; copy: string; notice: Notice | null }
  | { kind: "withdrawn"; copy: string }
  | { kind: "done"; outcome: ScheduledOutcome; accountName: string; saved?: SavedStory };

export function ScheduleDialog({
  workspaceId,
  item,
  targets,
  checkedAccountId = "",
  suggestion,
  onClose,
  returnFocusTo,
  loadingTargets = false,
}: {
  workspaceId: string;
  /** The item being scheduled; the dialog is open while there is one. */
  item: Pick<MediaRow, "id" | "file_name"> | null;
  targets: ScheduleTargets;
  /** The account the Library is checked for: each item's dialog opens on it. */
  checkedAccountId?: string;
  /** A shortlist pick belongs only to the account checked on that page. */
  suggestion?: "current" | "changed";
  loadingTargets?: boolean;
  /** Refresh after a possible save or when a suggestion needs checking again. */
  onClose: (recheck: boolean) => void;
  /**
   * Where focus goes on close. Radix returns it to a `DialogTrigger`, and this
   * dialog opens from state, so without it focus falls to the page's top.
   */
  returnFocusTo: RefObject<HTMLElement | null>;
}) {
  const ids = useId();
  const accounts = plannableAccounts(targets?.accounts ?? [])
    .filter(({ id }) => !suggestion || id === checkedAccountId);
  const changed = suggestion === "changed" || (!!suggestion && !!targets && !accounts.length);
  const [accountId, setAccountId] = useState("");
  const [localAt, setLocalAt] = useState("");
  const [repeat, setRepeat] = useState<RepeatForm>(NO_REPEAT);
  const [phase, setPhase] = useState<Phase>({ kind: "form", notice: null });
  const [pending, setPending] = useState(false);

  const account = pickedAccount(accounts, accountId || checkedAccountId);
  const zone = account && targets ? scheduleZone(account, targets.workspaceTz) : null;
  const week = useScheduleWeek(workspaceId, account?.id, zone?.zone, localAt);
  /**
   * The tries that got no answer, by what they asked for: pressing again with
   * the same plan retries that one, whatever a press in between was told.
   * Closing lets them go: by the next time, a story one of them planned may have
   * been cancelled, and its replay would still say it is planned.
   */
  const openTries = useRef(new Map<string, () => Promise<ScheduleResult>>());
  const attempted = useRef(false);

  function close() {
    setLocalAt("");
    setRepeat(NO_REPEAT);
    setPhase({ kind: "form", notice: null });
    if (checkedAccountId) setAccountId("");
    // A refusal can invalidate a pick. Recheck before offering it again.
    onClose(phase.kind === "done" || openTries.current.size > 0 || changed || (!!suggestion && attempted.current));
    attempted.current = false;
    openTries.current.clear();
  }

  async function submit() {
    if (changed || !item || !account || !zone || !localAt || phase.kind === "done" || phase.kind === "withdrawn") return;
    attempted.current = true;
    const from = suggestion ? "shortlist" : phase.kind;
    const plan = schedulePlan(from, {
      accountId: account.id,
      itemId: item.id,
      localAt,
      repeat: reviewedRepeat,
    });
    // An alert whose text does not change is not read again, so the same
    // refusal twice would pass in silence: clear it before asking.
    if (phase.notice) setPhase({ ...phase, notice: null });
    setPending(true);
    const asked = JSON.stringify(plan);
    const again = openTries.current.get(asked);
    try {
      const result = await (again ? again() : submitScheduleItem(workspaceId, plan));
      if (result.retry) openTries.current.set(asked, result.retry);
      const step = scheduleStep(result, from, openTries.current.size > 0);
      if (step.kind === "done") {
        const replayed = result.ok && result.data.outcome === "replayed";
        const outcome = replayed ? askedOutcome(plan, zone.zone) : step.outcome;
        const id = result.ok && result.data.outcome === "executed" && result.data.intent_id;
        const saved = typeof id === "string" && id ? { accountId: plan.accountId, storyId: id } : undefined;
        setPhase({ kind: "done", outcome, accountName: destinationName(account), saved });
      } else if (step.kind === "confirm") {
        setPhase({ kind: "confirm", copy: step.copy, notice: null });
      } else if (step.kind === "withdrawn") {
        setPhase(step);
      } else if (step.kind === "unanswered") {
        // A person stays on the step they pressed from.
        setPhase({ ...phase, notice: { copy: step.copy } });
      } else {
        const notice = step.takenAt ? takenNotice({ at: step.takenAt, tz: zone.zone }, new Date()) : { copy: step.copy };
        setPhase({ kind: "form", notice });
      }
    } finally {
      setPending(false);
    }
  }

  const spinner = pending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null;

  /** Where a Story is: the Queue, or the Calendar, with its day there when the account's clock says another. */
  function storyLink(place: Slot | "queue", saved?: SavedStory) {
    const day = place === "queue" ? null : calendarPlace(place, targets?.workspaceTz ?? null, saved);
    return (
      <>
        {" "}
        <Link href={day ? day.href : QUEUE_HREF} className="underline">
          {day ? "See it on the Calendar" : "See it in the Queue"}
        </Link>
        {day?.otherDay && `, under ${shortDate(day.otherDay)} in the workspace's time zone`}.
      </>
    );
  }

  const notice = (phase.kind === "form" || phase.kind === "confirm") && phase.notice && (
    <p id={`${ids}-notice`} role="alert" className="text-sm text-destructive">
      {phase.notice.copy}
      {phase.notice.place && storyLink(phase.notice.place)}
    </p>
  );

  const reviewedRepeat = suggestion ? null : ruleFromForm(repeat);
  const automationCopy = `When due, this Story posts without another tap only if Post to Instagram for me is on and an approval rule, such as ${RULE_LABELS.auto}, covers it. Stories waiting for review appear in Queue.`;
  const additionNotice = (
    <div id={`${ids}-addition`} className="space-y-1 rounded-md border p-3 text-sm">
      <p className="font-medium">{reviewedRepeat ? "Each occurrence adds a Story alongside your regular schedule." : "Adds one extra Story."}</p>
      {reviewedRepeat && (
        <p>
          First occurrence: {localAt.replace("T", " ") || "choose a date"}{zone ? ` (${zone.zone})` : ""}.{" "}
          Repeats {repeatPeriod({ unit: reviewedRepeat.unit, every: reviewedRepeat.every ?? 1, days: reviewedRepeat.days ?? null })}.
        </p>
      )}
      <p>{automationCopy}</p>
    </div>
  );

  /**
   * A step and what it adds, with the week it adds to beside them. On a narrow
   * screen the week comes below the form, and the question before an override
   * goes without it, so the question stays next to its buttons.
   */
  const besideWeek = (step: ReactNode) => (
    <div className="grid gap-4 lg:grid-cols-[1fr_1.2fr] lg:gap-6">
      <div className="min-w-0 space-y-4">
        {step}
        {additionNotice}
      </div>
      {account && zone && (
        <div className={cn("min-w-0", phase.kind === "confirm" && "hidden lg:block")}>
          <ScheduleWeek week={week} accountName={destinationName(account)} chosen={localAt.slice(0, 10)} tz={zone.zone} />
        </div>
      )}
    </div>
  );

  function body() {
    if (loadingTargets) return <p role="status" className="text-sm">Loading scheduling accounts…</p>;
    if (targets === null) {
      return (
        <>
          <p role="alert" className="text-sm">
            Scheduling settings could not be loaded. Close this dialog and try again.
          </p>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Close</Button>
            </DialogClose>
          </DialogFooter>
        </>
      );
    }

    if (phase.kind === "withdrawn" || (changed && phase.kind !== "done")) {
      return (
        <>
          <p id={`${ids}-withdrawn`} role="alert" className="text-sm">
            {phase.kind === "withdrawn" ? phase.copy : "This pick or its account could not be confirmed."}
          </p>
          <DialogFooter>
            <DialogClose asChild>
              <Button autoFocus disabled={pending} aria-describedby={`${ids}-withdrawn`}>Check Library again</Button>
            </DialogClose>
          </DialogFooter>
        </>
      );
    }

    if (accounts.length === 0 && phase.kind !== "done") {
      return (
        <>
          <p className="text-sm">
            A story is planned onto an Instagram account, and this workspace has none yet.
          </p>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Close</Button>
            </DialogClose>
            <Button asChild>
              <Link href="/dashboard/settings?tab=accounts">Open Connections</Link>
            </Button>
          </DialogFooter>
        </>
      );
    }

    // The result and the override's question replace the form, and the pressed
    // button goes with it. So the button that answers each takes focus,
    // described by its sentence, and a screen reader hears what happened.
    if (phase.kind === "done") {
      return (
        <>
          <p id={`${ids}-result`} className="text-sm">
            {phase.outcome.repeats ? "Series saved" : "One extra Story planned"} for {phase.accountName}.
            {phase.outcome.when ? ` ${phase.outcome.repeats ? "First occurrence" : "Scheduled for"} ${phase.outcome.when}.` : ""}
            {phase.outcome.repeats ? ` Repeats ${phase.outcome.repeats}.` : ""}{" "}
            {automationCopy}
            {phase.outcome.slot && storyLink(phase.outcome.slot, phase.saved)}
          </p>
          {phase.outcome.noChat && (
            <p id={`${ids}-no-chat`} className="text-sm text-muted-foreground">
              Telegram notifications are unavailable for this workspace. Web Queue is available without a chat.{" "}
              An owner or admin can{" "}
              <Link href={`/dashboard/settings?tab=connections#${TELEGRAM_ID}`} className="underline">
                link a Telegram group in Settings
              </Link>
              .
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button
                autoFocus
                aria-describedby={describedBy(
                  `${ids}-result`,
                  phase.outcome.noChat && `${ids}-no-chat`,
                )}
              >
                Done
              </Button>
            </DialogClose>
          </DialogFooter>
        </>
      );
    }

    if (phase.kind === "confirm") {
      return (
        <>
          {besideWeek(
            <p id={`${ids}-question`} className="text-sm">
              {phase.copy}
            </p>,
          )}
          {notice}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => setPhase({ kind: "form", notice: null })}
            >
              Back
            </Button>
            <Button
              autoFocus
              aria-describedby={describedBy(`${ids}-question`, `${ids}-addition`)}
              disabled={pending}
              onClick={() => void submit()}
            >
              {spinner}
              Schedule anyway
            </Button>
          </DialogFooter>
        </>
      );
    }

    return (
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        {besideWeek(
          <>
            {accounts.length > 1 ? (
              <div className="space-y-2">
                <Label htmlFor={`${ids}-account`}>Account</Label>
                <Select value={account?.id ?? ""} onValueChange={setAccountId}>
                  <SelectTrigger id={`${ids}-account`} className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {accounts.map((choice) => (
                      <SelectItem key={choice.id} value={choice.id}>
                        {accountChoiceLabel(choice)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <p className="text-sm">On {accountChoiceLabel(accounts[0])}.</p>
            )}
            <div className="space-y-2">
              <Label htmlFor={`${ids}-when`}>When</Label>
              <Input
                id={`${ids}-when`}
                type="datetime-local"
                required
                aria-describedby={describedBy(zone && `${ids}-zone`, phase.notice && `${ids}-notice`)}
                value={localAt}
                onChange={(event) => {
                  const next = event.target.value;
                  setRepeat((form) => withDate(form, localAt, next));
                  setLocalAt(next);
                }}
              />
              {zone && (
                <p id={`${ids}-zone`} className="text-xs text-muted-foreground">
                  {zoneNote(zone)}
                </p>
              )}
            </div>
            {!suggestion && <RepeatFields form={repeat} localAt={localAt} onChange={setRepeat} disabled={pending} />}
          </>,
        )}
        {notice}
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="outline" disabled={pending}>
              Cancel
            </Button>
          </DialogClose>
          <Button type="submit" aria-describedby={`${ids}-addition`} disabled={pending || !localAt || !account}>
            {spinner}
            Schedule
          </Button>
        </DialogFooter>
      </form>
    );
  }

  return (
    <Dialog
      open={item !== null}
      onOpenChange={(open) => {
        if (!open && !pending) close();
      }}
    >
      <DialogContent
        className={cn(
          "max-h-[calc(100dvh-2rem)] overflow-y-auto",
          phase.kind !== "done" && (loadingTargets || accounts.length > 0) && "lg:max-w-3xl",
        )}
        onCloseAutoFocus={(event) => {
          const opener = returnFocusTo.current;
          if (!opener) return;
          event.preventDefault();
          opener.focus();
        }}
      >
        <DialogHeader>
          <DialogTitle className="break-words">
            {phase.kind === "done" ? "Scheduled" : `Schedule ${item?.file_name ?? "this story"}`}
          </DialogTitle>
          <DialogDescription>
            Choose when this planned Story becomes due.
          </DialogDescription>
        </DialogHeader>
        {body()}
      </DialogContent>
    </Dialog>
  );
}

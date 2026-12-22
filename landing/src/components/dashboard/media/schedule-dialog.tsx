"use client";

import { useId, useState, type ReactNode, type RefObject } from "react";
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
  type SchedulePlan,
  type SubmitResult,
} from "@/lib/command-client";
import type { MediaRow } from "@/lib/dashboard-payloads";
import {
  LIVE_ACCOUNT_STATES,
  destinationIsActive,
  destinationName,
  destinationStateBadge,
} from "@/lib/destination";
import { formatSlot } from "@/lib/intents";
import {
  NO_REPEAT,
  describeRepeat,
  isRepeatRule,
  repeatPeriod,
  ruleFromForm,
  withDate,
  type RepeatForm,
} from "@/lib/repeat";
import { RepeatFields } from "@/components/dashboard/media/repeat-fields";
import { ScheduleWeek, shortDate, useScheduleWeek } from "@/components/dashboard/media/schedule-week";
import { cn, describedBy } from "@/lib/utils";
import type { ScheduleTargets } from "@/lib/library-schedule";
import { calendarPlace } from "@/lib/schedule-week";
import type { Destination } from "@/lib/types";

/**
 * Schedule…: plan one library item onto one account at a chosen time
 * (#1413). The workspace's approval and publishing rules apply when due.
 *
 * The time is the ACCOUNT's. A person types a date and a time, the dialog
 * names the zone, and the port resolves it there (`schedule_item`). Nothing
 * here converts a time between zones, so the browser's own zone plays no part.
 *
 * What the dialog says, and what a press sends, is decided by the pure
 * functions below, which `schedule-dialog.test.ts` pins; the component holds
 * state and nothing else.
 *
 * It may repeat (#485): the chosen time is the first occurrence, and when one
 * ends the ledger makes the next. The rule rides as chosen and the port judges
 * it.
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

export type ScheduledOutcome = {
  when: string | null;
  /** The saved time and the zone it reads in, which place it on the Calendar. */
  slot: { at: string; tz: string } | null;
  repeats: string | null;
  noChat: boolean;
};

/** What the dialog may say once the port has planned the story: only what its answer says. */
export function scheduledOutcome(data: Record<string, unknown>): ScheduledOutcome {
  const at = data.schedule_slot_at;
  const tz = data.tz;
  const slot = typeof at === "string" && typeof tz === "string" ? { at, tz } : null;
  return {
    when: slot && `${formatSlot(slot.at, slot.tz)} (${slot.tz})`,
    slot,
    repeats: isRepeatRule(data.repeat) ? describeRepeat(data.repeat) : null,
    noChat: Array.isArray(data.warnings) && data.warnings.includes(NO_PUSH_BINDING),
  };
}

export type ScheduleStep =
  | { kind: "done"; outcome: ScheduledOutcome }
  | { kind: "confirm"; copy: string }
  | { kind: "refused"; copy: string };

/**
 * Where one answer from the port leaves the dialog. The override is offered
 * only on the port's word that it can be (`facts.overridable`), and only once:
 * a refusal of the override itself is final.
 */
export function scheduleStep(result: SubmitResult, overriding: boolean): ScheduleStep {
  if (result.ok) return { kind: "done", outcome: scheduledOutcome(result.data) };
  if (result.error === "locked" && result.facts?.overridable === true && !overriding) {
    return { kind: "confirm", copy: scheduleOverrideCopy(result.facts) };
  }
  return {
    kind: "refused",
    copy: scheduleRefusalCopy(result.error, result.status, result.facts),
  };
}

/**
 * What one press sends. The step it is pressed from decides the override, so
 * no button chooses it: only the question `scheduleStep` opened on the port's
 * word sends `override_locks`, and the form never does.
 */
export function schedulePlan(
  from: "form" | "confirm",
  pick: Omit<SchedulePlan, "overrideLocks">,
): SchedulePlan {
  return from === "confirm" ? { ...pick, overrideLocks: true } : { ...pick };
}

type Phase =
  | { kind: "form"; notice: string | null }
  | { kind: "confirm"; copy: string }
  | { kind: "done"; outcome: ScheduledOutcome; accountName: string };

export function ScheduleDialog({
  workspaceId,
  item,
  targets,
  checkedAccountId = "",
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
  loadingTargets?: boolean;
  onClose: (scheduled: boolean) => void;
  /**
   * Where focus goes on close. Radix returns it to a `DialogTrigger`, and this
   * dialog opens from state, so without it focus falls to the page's top.
   */
  returnFocusTo: RefObject<HTMLElement | null>;
}) {
  const ids = useId();
  const accounts = plannableAccounts(targets?.accounts ?? []);
  const [accountId, setAccountId] = useState("");
  const [localAt, setLocalAt] = useState("");
  const [repeat, setRepeat] = useState<RepeatForm>(NO_REPEAT);
  const [phase, setPhase] = useState<Phase>({ kind: "form", notice: null });
  const [pending, setPending] = useState(false);

  const account = pickedAccount(accounts, accountId || checkedAccountId);
  const zone = account && targets ? scheduleZone(account, targets.workspaceTz) : null;
  const week = useScheduleWeek(workspaceId, account?.id, zone?.zone, localAt);

  function close() {
    setLocalAt("");
    setRepeat(NO_REPEAT);
    setPhase({ kind: "form", notice: null });
    if (checkedAccountId) setAccountId("");
    onClose(phase.kind === "done");
  }

  async function submit() {
    if (!item || !account || !localAt || phase.kind === "done") return;
    const plan = schedulePlan(phase.kind, {
      accountId: account.id,
      itemId: item.id,
      localAt,
      repeat: ruleFromForm(repeat),
    });
    // An alert whose text does not change is not read again, so the same
    // refusal twice would pass in silence: clear it before asking.
    if (phase.kind === "form" && phase.notice) setPhase({ kind: "form", notice: null });
    setPending(true);
    try {
      const step = scheduleStep(
        await submitScheduleItem(workspaceId, plan),
        plan.overrideLocks === true,
      );
      if (step.kind === "done") {
        setPhase({ kind: "done", outcome: step.outcome, accountName: destinationName(account) });
      } else if (step.kind === "confirm") {
        setPhase({ kind: "confirm", copy: step.copy });
      } else {
        setPhase({ kind: "form", notice: step.copy });
      }
    } finally {
      setPending(false);
    }
  }

  const spinner = pending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null;

  const reviewedRepeat = ruleFromForm(repeat);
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

    if (accounts.length === 0) {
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
      const place = phase.outcome.slot && calendarPlace(phase.outcome.slot, targets.workspaceTz);
      return (
        <>
          <p id={`${ids}-result`} className="text-sm">
            {phase.outcome.repeats ? "Series saved" : "One extra Story planned"} for {phase.accountName}.
            {phase.outcome.when ? ` ${phase.outcome.repeats ? "First occurrence" : "Scheduled for"} ${phase.outcome.when}.` : ""}
            {phase.outcome.repeats ? ` Repeats ${phase.outcome.repeats}.` : ""}{" "}
            {automationCopy}
            {place && (
              <>
                {" "}
                <Link href={place.href} className="underline">
                  See it on the Calendar
                </Link>
                {place.otherDay && `, under ${shortDate(place.otherDay)} in the workspace's time zone`}.
              </>
            )}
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
            <RepeatFields form={repeat} localAt={localAt} onChange={setRepeat} disabled={pending} />
          </>,
        )}
        {phase.notice && (
          <p id={`${ids}-notice`} role="alert" className="text-sm text-destructive">
            {phase.notice}
          </p>
        )}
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

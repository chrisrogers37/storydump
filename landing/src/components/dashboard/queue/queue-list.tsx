"use client";

import { useRouter } from "next/navigation";
import { useState, type ReactElement } from "react";
import { Button } from "@/components/ui/button";
import { callBff, postJson, type BffResult } from "@/lib/bff";
import {
  commandPath,
  rescheduleRefusalCopy,
  submitRescheduleItem,
  type RescheduleChange,
} from "@/lib/command-client";
import { QueueView, type RowNote } from "@/components/dashboard/queue/queue-view";
import {
  accountLabel,
  actionsFor,
  refusalCopy,
  requestFor,
  type Intent,
  type IntentKeyedAction,
  type TapAction,
} from "@/lib/intents";

/**
 * The real Queue: `QueueView`'s rows, with the levers the matrix allows and a
 * tap that sends the command.
 *
 * NO OPTIMISTIC UPDATE, deliberately. The ledger is the authority on what an
 * intent is: a tap is a command, the answer is the row's new state,
 * and the list re-reads after every answer — including a refusal, because a
 * 409 is the ledger saying the row already moved and the honest response is
 * to show where it went. Painting the row as posted before the API agreed is
 * how a double tap posts twice.
 */

/**
 * The command one tap sends, and the answer. Exported so the request it puts
 * on the wire is pinned (`queue-list.test.tsx`), not just the button.
 *
 * `callBff` and `commandPath`, NOT `submitCommand` (#1344). The queue's
 * commands are intent-keyed, so they carry no `submission_id`, and a
 * double-clicked Approve REPLAYS — which `submitCommand` reports as a failure
 * and this screen treats as success. Routing this through it unchanged would
 * turn a double tap into an error banner. The path spelling and the wire
 * shape are shared; the replay rule is a real difference, so folding the two
 * is not a cleanup. Reschedule… is the exception that proves it:
 * keyed per submission, it goes through `submitCommand` (`reschedule` below).
 */
export function sendQueueAction(
  workspaceId: string,
  intent: Intent,
  action: IntentKeyedAction,
): Promise<BffResult> {
  const { command, body } = requestFor(action, intent);
  return callBff(commandPath(workspaceId, command), postJson(body));
}

type Notice = RowNote & { intentId: string; subject?: string };

/** A stale Give up tap can succeed over HTTP after another member retried. */
function cancellationNote(result: Record<string, unknown> | undefined, intentId: string): RowNote {
  if (result?.intent_id === intentId) {
    const { outcome, state } = result;
    if (outcome === "executed" && state === "cancelled") {
      return { tone: "status", text: "Storydump cancelled this Story. Check Instagram and ask your team before posting it yourself." };
    }
    if (outcome === "answered" && state === "posted") {
      if (result.published_via === "dry_run") {
        return { tone: "alert", text: "This Story already finished as a simulation. Check Instagram and ask your team before posting it yourself." };
      }
      return { tone: "alert", text: "This Story is already marked as posted. Don’t post it again. Check Instagram." };
    }
  }
  return { tone: "alert", text: "Cancellation wasn’t confirmed. Don’t post this Story yourself. Check Queue and Instagram first." };
}

const UNCERTAIN_APPROVAL = "We couldn’t confirm this approval. Check the Queue and Instagram before posting yourself.";

/** Only a matching enqueued job establishes the mode used at approval. */
function approvalCopy(result: Record<string, unknown>, intentId: string) {
  if (result.outcome === "replayed") {
    return "Storydump already received this request. Check the original result before posting yourself.";
  }
  if (result.intent_id !== intentId) return UNCERTAIN_APPROVAL;
  if (result.outcome === "answered") {
    return "This Story had already changed. Your tap didn’t queue a new approval.";
  }
  if (result.outcome !== "enqueued" || result.job !== "publish_pipeline" ||
      result.state !== "approved") return UNCERTAIN_APPROVAL;
  if (typeof result.dry_run !== "boolean") {
    return `Approval recorded.${result.paused === true ? " The workspace was paused." : ""} We couldn’t confirm the publishing mode.`;
  }
  if (result.paused === true) {
    return `Approval recorded. ${result.dry_run ? "Simulation" : "Publishing"} was on hold because this workspace was paused.`;
  }
  return result.dry_run
    ? "Approval recorded. This Story was queued for simulation only."
    : "Approval recorded. This Story was queued for Instagram publishing. Check Instagram to confirm it posted.";
}

export function RefreshQueue() {
  const router = useRouter();
  return (
    <Button size="sm" type="button" variant="outline" onClick={() => router.refresh()}>
      Refresh Queue
    </Button>
  );
}

export function QueueList({
  workspaceId,
  intents,
  tz,
  apiPublishingEnabled,
  dryRun,
  truncatedAt,
  emptyState,
}: {
  workspaceId: string;
  intents: Intent[];
  tz: string | null;
  apiPublishingEnabled: boolean | null;
  dryRun?: boolean | null;
  /** The page limit when the list hit it, so the reader knows it is a page. */
  truncatedAt: number | null;
  /** Keep the decision visible when a fresh read removes the final row. */
  emptyState?: ReactElement;
}) {
  const router = useRouter();
  const [pending, setPending] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  async function run(intent: Intent, action: TapAction) {
    setPending(intent.id);
    setNotice(null);

    try {
      // Stop repeating (#485) clears the rule, `reschedule_item` with
      // `repeat: null`, keyed per submission; every other tap is keyed on the
      // intent. A refusal reads the same either way.
      const result =
        action === "stop_repeating"
          ? await submitRescheduleItem(workspaceId, intent.id, { repeat: null })
          : await sendQueueAction(workspaceId, intent, action);

      const subject = `${intent.file_name} · ${accountLabel(intent)}`;
      const approving = action === "approve" || (action === "retry" && intent.stopped_by_switch);
      if (action === "resolve_cancel" && intent.stopped_by_switch) {
        setNotice({ intentId: intent.id, subject, ...cancellationNote(result.ok ? result.data : undefined, intent.id) });
        router.refresh();
        return;
      }
      if (!result.ok) {
        const uncertain = approving &&
          (result.status === 0 || result.status === 408 || result.status >= 500);
        setNotice(uncertain
          ? { intentId: intent.id, subject, text: UNCERTAIN_APPROVAL, tone: "alert" }
          : { intentId: intent.id, text: refusalCopy(result.error, action), tone: "alert" });
        // A refusal about the ROW (already moved on, no longer here) means the
        // list is stale; a refusal about the request or the session does not.
        if ((uncertain && action === "retry") || result.status === 409 || result.status === 404) router.refresh();
        return;
      }

      if (approving) {
        setNotice({
          intentId: intent.id,
          subject,
          text: approvalCopy(result.data, intent.id),
          tone: "status",
        });
      }
      router.refresh();
    } finally {
      setPending(null);
    }
  }

  /**
   * Reschedule… moves a planned story, and Edit series… changes its rule too
   * (#485). Its answer goes back to the dialog, which shows a refusal in
   * place; as for a tap, a refusal about the ROW (already moved on, no longer
   * here) also re-reads the list.
   */
  async function reschedule(intent: Intent, change: RescheduleChange): Promise<string | null> {
    setPending(intent.id);
    setNotice(null);

    try {
      const result = await submitRescheduleItem(workspaceId, intent.id, change);
      if (result.ok) {
        router.refresh();
        return null;
      }
      if (result.status === 409 || result.status === 404) router.refresh();
      return rescheduleRefusalCopy(result.error, result.status, result.facts);
    } finally {
      setPending(null);
    }
  }

  const queue = intents.length === 0 && emptyState ? emptyState : (
    <QueueView
      intents={intents}
      workspaceId={workspaceId}
      tz={tz}
      truncatedAt={truncatedAt}
      pending={pending}
      actionsOf={(intent) => actionsFor(intent, apiPublishingEnabled === true)}
      reviewSettings={{ apiPublishingEnabled, dryRun: dryRun ?? null }}
      noteFor={(intent) =>
        notice?.intentId === intent.id
          ? { text: notice.text, tone: notice.tone }
          : null
      }
      onAction={(intent, action) => void run(intent, action)}
      onReschedule={reschedule}
    />
  );
  // Keep the list in the same position as notices appear and disappear so
  // other Stories keep their previews and open dialogs.
  const showAbove = notice?.subject && !intents.some((intent) => intent.id === notice.intentId);
  return (
    <>
      {showAbove && (
        <p role={notice.tone} className="wrap-anywhere text-sm">
          <strong>{notice.subject}</strong> {notice.text}
        </p>
      )}
      {queue}
    </>
  );
}

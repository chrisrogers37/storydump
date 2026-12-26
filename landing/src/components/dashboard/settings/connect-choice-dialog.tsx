"use client";

import { useId, useLayoutEffect, useRef, type MouseEvent, type RefObject } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/ui/notice";
import { Switch } from "@/components/ui/switch";
import {
  ADD_EXISTING_COPY,
  CONNECT_MODE_COPY,
  type ConnectMode,
  HISTORY_INDEXING_COPY,
  PUBLISHING_ONLY_COPY,
  RECONNECT_KEEPS_COPY,
  RESET_TO_EQUAL_COPY,
  isZeroShare,
  resetRowName,
  type ConnectPreview,
} from "@/lib/connect-choice";
import { RESOLVED_IN } from "@/lib/conditions";
import { TURN_ON_PAST_POSTS_COPY } from "@/lib/connection-result";
import { sharePercents, targetLabel } from "@/lib/source-mix";

/** The grant question stays in Connections until the person continues. */
export type ConnectChoiceState = {
  preview: ConnectPreview;
  current: { mode: ConnectMode };
  useHistory: boolean;
  /** Said first, politely: why the dialog is asking again. */
  notice: string | null;
  /** A refusal of the last Continue, said assertively. */
  error: string | null;
  /** A start is in flight: nothing can be changed or closed. */
  busy: boolean;
};

export type ConnectChoiceHandlers = {
  toggle: (on: boolean) => void;
  confirm: () => void;
  cancel: () => void;
  checkSchedule: (event: MouseEvent<HTMLAnchorElement>) => void;
};

function named(preview: ConnectPreview): string | null {
  return preview.handle ? `@${preview.handle}` : null;
}

function title(preview: ConnectPreview): string {
  const handle = named(preview);
  if (preview.entry === "reconnect") return handle ? `Reconnect ${handle}` : "Reconnect Instagram";
  if (preview.entry === "first_connect" && handle) return `Connect ${handle}`;
  return "Connect Instagram";
}

function description(preview: ConnectPreview): string {
  const handle = named(preview);
  if (preview.entry === "reconnect") {
    return `Reconnecting renews Storydump's access to ${handle ?? "this account"}. It keeps the account’s source settings.`;
  }
  if (!preview.pastPostsAvailable) return "Review what connecting will do before continuing to Instagram.";
  return `Choose whether ${handle ? `${handle}'s` : "this account's"} past posts become a content source before you continue to Instagram.`;
}

/** The switch's label: whose past posts, by handle where the preview names one. */
export function historySwitchLabel(preview: ConnectPreview): string {
  const handle = named(preview);
  return handle
    ? `Use ${handle}'s past posts as a content source`
    : "Use my past posts as a content source";
}

/** The dialog's body, without hooks, so a test can draw each state. */
export function ConnectChoiceView({
  state,
  ids,
  titleRef,
  reviewRef,
  scheduleInPlace = false,
  on,
}: {
  state: ConnectChoiceState;
  ids: string;
  titleRef?: RefObject<HTMLHeadingElement | null>;
  reviewRef?: RefObject<HTMLDivElement | null>;
  scheduleInPlace?: boolean;
  on: ConnectChoiceHandlers;
}) {
  const { preview, useHistory, notice, error, busy } = state;
  const reset = useHistory ? preview.reset : null;
  const percents = reset ? sharePercents(reset.map((row) => row.targetShare)) : [];
  const modeCopy = `${CONNECT_MODE_COPY[state.current.mode]} These settings can change.`;
  return (
    <>
      <DialogHeader>
        <DialogTitle ref={titleRef} tabIndex={-1} className="break-words focus:outline-none">{title(preview)}</DialogTitle>
        <DialogDescription>{description(preview)}</DialogDescription>
      </DialogHeader>

      {notice && (
        <Notice tone="info">
          <div ref={reviewRef} tabIndex={-1} className="space-y-2">
            <p>{notice}</p>
            <p>{modeCopy}</p>
          </div>
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}

      <div className="space-y-2 text-sm text-muted-foreground">
        <p>Connecting requires both account access and content publishing permissions, even when past posts or direct publishing are off. You’ll review both on Instagram.</p>
        <p>{preview.entry === "reconnect"
          ? "Renewing access can resume regular checks under this workspace’s saved schedule and pause setting."
          : "A new connection can start regular checks under this workspace’s saved schedule and pause setting."} Eligibility is checked when Storydump acts.</p>
        {!notice && <p>{modeCopy}</p>}
        {busy ? <span className="opacity-50">Check schedule</span> : (
          <a href={RESOLVED_IN.schedule.href} data-mix-in-place={scheduleInPlace || undefined} onClick={on.checkSchedule} className="inline-block underline underline-offset-2">
            Check schedule
          </a>
        )}
      </div>

      {!preview.pastPostsAvailable && (
        <p className="text-sm text-muted-foreground">Past-posts reuse is unavailable in this workspace right now.</p>
      )}

      {preview.entry === "reconnect" && preview.savedEnabled !== null ? (
        <div className="space-y-1 text-sm">
          <p className="font-medium">
            Past posts: {preview.savedEnabled ? "On" : "Off"}
          </p>
          <p className="text-muted-foreground">
            {RECONNECT_KEEPS_COPY}
            {preview.savedEnabled || !preview.pastPostsAvailable ? "" : ` ${TURN_ON_PAST_POSTS_COPY}`}
          </p>
        </div>
      ) : preview.pastPostsAvailable && preview.entry !== "reconnect" ? (
        <div className="min-w-0 space-y-3 text-sm">
          <div className="flex items-start justify-between gap-3">
            <Label htmlFor={`${ids}-history`} className="break-words leading-snug">
              {historySwitchLabel(preview)}
            </Label>
            <Switch
              id={`${ids}-history`}
              checked={useHistory}
              onCheckedChange={on.toggle}
              disabled={busy}
              aria-describedby={`${ids}-history-detail`}
            />
          </div>
          {/* Right under the switch: a long dialog's buttons are in view before its text has ended. */}
          {reset && (
            <div className="space-y-2 rounded-md border p-3">
              <p id={`${ids}-reset`} className="font-medium">
                {RESET_TO_EQUAL_COPY}
              </p>
              <ul aria-labelledby={`${ids}-reset`} className="space-y-1">
                {reset.map((row, i) => (
                  <li
                    key={row.sourceId ?? "new"}
                    className="flex flex-wrap items-baseline justify-between gap-x-3"
                  >
                    <span className="min-w-0 break-words">{resetRowName(row, preview)}</span>
                    <span className="tabular-nums">
                      {targetLabel({ enabled: !isZeroShare(row.targetShare) }, percents[i])}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p id={`${ids}-history-detail`} className="text-muted-foreground">
            {HISTORY_INDEXING_COPY}
          </p>
          {!useHistory && <p className="text-muted-foreground">{PUBLISHING_ONLY_COPY}</p>}
        </div>
      ) : null}
      {preview.entry === "add" && (
        <p className="text-sm text-muted-foreground">
          {preview.pastPostsAvailable ? ADD_EXISTING_COPY : "An existing account keeps its saved source settings."}
        </p>
      )}

      <a
        href="/privacy#instagram-history"
        target="_blank"
        rel="noopener noreferrer"
        className="w-fit text-sm underline underline-offset-4"
      >
        How we use and delete Instagram data (opens in a new tab)
      </a>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={on.cancel} disabled={busy}>
          Cancel
        </Button>
        <Button type="button" data-mix-leave onClick={on.confirm} disabled={busy}>
          {busy ? "Opening Instagram..." : "Continue to Instagram"}
        </Button>
      </DialogFooter>
    </>
  );
}

function focusReview(review: HTMLDivElement) {
  review.focus({ preventScroll: true });
  review.scrollIntoView?.({ block: "start" });
}

export function ConnectChoiceDialog({
  state,
  on,
  returnFocusTo,
  scheduleInPlace,
}: {
  /** Open while there is one. */
  state: ConnectChoiceState | null;
  on: ConnectChoiceHandlers;
  /** The button that asked for the dialog, where focus goes back on close. */
  returnFocusTo: RefObject<HTMLElement | null>;
  scheduleInPlace?: boolean;
}) {
  const ids = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const reviewRef = useRef<HTMLDivElement>(null);
  const notice = state?.notice;
  const preview = state?.preview;
  const mode = state?.current.mode;

  useLayoutEffect(() => {
    if (notice && reviewRef.current) focusReview(reviewRef.current);
  }, [notice, preview, mode]);

  return (
    <Dialog
      open={state !== null}
      onOpenChange={(open) => {
        // A start in flight is not abandoned by Escape or the ×: it ends in a
        // navigation or a refusal the dialog says.
        if (!open && !state?.busy) on.cancel();
      }}
    >
      <DialogContent
        className="max-h-[calc(100dvh-2rem)] overflow-y-auto"
        onOpenAutoFocus={(event) => {
          if (reviewRef.current) {
            event.preventDefault();
            focusReview(reviewRef.current);
          } else if (titleRef.current) {
            event.preventDefault();
            titleRef.current.focus();
          }
        }}
        onCloseAutoFocus={(event) => {
          const opener = returnFocusTo.current;
          if (!opener) return;
          event.preventDefault();
          if (opener.isConnected) opener.focus();
        }}
      >
        {state && <ConnectChoiceView state={state} ids={ids} titleRef={titleRef} reviewRef={reviewRef} scheduleInPlace={scheduleInPlace} on={on} />}
      </DialogContent>
    </Dialog>
  );
}

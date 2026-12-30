"use client";

import { useLayoutEffect, useRef, useState, type ReactElement, type ReactNode } from "react";
import { ListChecks, Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/dashboard/empty-state";
import { ItemLink } from "@/components/dashboard/item-link";
import { mediaTile } from "@/components/dashboard/media/media-tile";
import { RescheduleDialog } from "@/components/dashboard/queue/reschedule-dialog";
import { SharePhoto } from "@/components/dashboard/queue/share-photo";
import { StoryViewer, driveFile, postedByHand } from "@/components/dashboard/queue/story-viewer";
import { INTENT_STATE_TONE, TONE_CLASS } from "@/components/dashboard/tone";
import { isPastPostsMedia, pastPostsProvenance, provenanceLabel, withPastPostsName } from "@/lib/past-posts-media";
import type { RescheduleChange } from "@/lib/command-client";
import {
  ACTION_LABELS,
  accountLabel,
  actionLabel,
  approvedBy,
  formatSlot,
  storyAnchor,
  type Intent,
  type IntentState,
  type RowAction,
  type TapAction,
} from "@/lib/intents";
import { formatScheduleTime, knownTimeZone, scheduleInstant } from "@/lib/zoned-dates";
import { thumbnailFor } from "@/lib/thumbnails";
import { describeRepeat } from "@/lib/repeat";
import { waitingLine } from "@/lib/waiting";
import { cn } from "@/lib/utils";

/**
 * The queue's rows, badges, confirm dialogs and buttons, and nothing else.
 *
 * It holds no state and reaches no network: the caller decides which levers a
 * row gets (`actionsOf`), what line sits under it (`noteFor`) and what a tap
 * does (`onAction`). The real Queue (`QueueList`) passes the matrix and sends
 * the command; the sample workspace (`/demo`) passes its own levers and
 * answers in the browser. One row, two callers, so the sample cannot drift
 * from the screen it shows.
 *
 * A tap on a row's picture opens it whole, with the Story's buttons under it too
 * (`StoryViewer`).
 *
 * Reject asks first. Its lock has no end: the item stays out until a person
 * allows it again in the Library, and the button sits beside Skip, whose lock
 * expires. Give up asks too: it ends a review for good, and the person
 * who can see the story on Instagram should choose It posted instead. Post
 * again asks the review's own question — is it on your story? — because the
 * answer travels with the command as the member's verdict. A story that was
 * never posted says so and why: its Post again asks nothing, and its It posted
 * reads I posted it myself.
 *
 * A planned story (#1413) says who planned it, and while it waits in
 * `scheduled` it can be rescheduled or cancelled. Cancel asks first; it keeps
 * the item in rotation, as Reject does not, so its button is not red.
 *
 * A story a rule approved (#1477) says which, beside its badge: "Approved by
 * Approve everything". It adds no lever; the item's Auto-approve is set in
 * the library.
 *
 * A repeating story (#485) says how it repeats. Edit series… is Reschedule…
 * with its rule; Stop repeating asks first; and its Cancel asks which it
 * means, this occurrence or the series. A question with two answers is still
 * one row of `ASK`: each answer is the action it sends.
 */

/** Labels that differ from the state's own name; the badge falls back to the name. */
const STATE_LABELS: Partial<Record<IntentState, string>> = {
  prompt_pending: "prompting",
  awaiting_approval: "awaiting approval",
  publishing_ambiguous: "needs attention",
  review_required: "needs attention",
};

const ACTION_VARIANT: Record<RowAction, "default" | "outline" | "destructive"> = {
  approve: "default",
  mark_posted: "default",
  skip: "outline",
  reject: "destructive",
  retry: "default",
  resolve_posted: "outline",
  resolve_cancel: "destructive",
  reschedule: "outline",
  cancel: "outline",
  edit_series: "outline",
  stop_repeating: "outline",
};

/** The buttons that act or ask first; the other two open the reschedule dialog. */
type Lever = Exclude<RowAction, "reschedule" | "edit_series">;
type Answer = { text: string; variant: "outline" | "destructive"; action: TapAction };
type Question = { title: string; body: string; answers: Answer[] };

/**
 * The buttons that ask first: each one's question, from its row and the row's
 * rule in words (`repeats`, null for none), and the answers that act. None when
 * that row has nothing to ask.
 */
const ASK: Partial<Record<RowAction, (intent: Intent, repeats: string | null) => Question | undefined>> = {
  reject: (intent) => ({
    title: "Reject this post?",
    body: `${intent.file_name} will be excluded from rotation across this workspace until someone allows it again in the Library. Skip instead if it should come back by itself.`,
    answers: [{ text: "Reject", variant: "destructive", action: "reject" }],
  }),
  resolve_cancel: (intent) => ({
    title: "Give up on this post?",
    body: intent.stopped_by_switch
      ? `Give up cancels only this attempt. Storydump may pick ${intent.file_name} again in a later slot. Wait for confirmation and check Instagram before posting it yourself.`
      : intent.not_posted_line
        ? `Storydump will stop trying to post ${intent.file_name}. It was not posted. If you posted it yourself, choose I posted it myself instead.`
        : `Storydump will stop trying to post ${intent.file_name}. If you can already see it on Instagram, choose It posted instead.`,
    answers: [{ text: "Give up", variant: "destructive", action: "resolve_cancel" }],
  }),
  // The answer to the review's own question. The port needs it when the
  // publish answer was lost: a plain retry could show the story twice.
  retry: (intent) => intent.not_posted_line ? undefined : ({
    title: "Is it on your story?",
    body: intent.stopped_by_switch
      ? `Check Instagram first. If you already posted ${intent.file_name} yourself, choose Give up to stop this attempt.`
      : `Check Instagram first. If ${intent.file_name} is already there, choose It posted — posting again would show it twice. If it is not there, post it again.`,
    answers: [{ text: "Not there — post again", variant: "destructive", action: "retry" }],
  }),
  // A repeating story's Cancel asks which it means (#485).
  cancel: (intent, repeats) =>
    repeats
      ? {
          title: "Cancel this one, or the series?",
          body: `${intent.file_name} repeats ${repeats}. Skip this one and the next is still made; stop the series and no later one is.`,
          answers: [
            { text: "Skip this one", variant: "outline", action: "cancel" },
            { text: ACTION_LABELS.cancel_series, variant: "destructive", action: "cancel_series" },
          ],
        }
      : {
          title: "Cancel this planned story?",
          body: `${intent.file_name} won't post to ${accountLabel(intent)}. The item stays in your Library.`,
          answers: [{ text: "Cancel story", variant: "destructive", action: "cancel" }],
        },
  stop_repeating: (intent, repeats) => ({
    title: "Stop repeating?",
    body: `${intent.file_name} keeps its time, but no later one is made.${repeats ? ` It repeats ${repeats}.` : ""}`,
    answers: [
      { text: ACTION_LABELS.stop_repeating, variant: "destructive", action: "stop_repeating" },
    ],
  }),
};

/**
 * A row's button that asks first: its question, Keep it, and the answers that
 * act. A function returning the elements rather than a component, as
 * `mediaTile` is, so the row's tree holds the dialog itself.
 */
function askFirst(
  action: RowAction,
  disabled: boolean,
  question: Question,
  answer: (action: TapAction) => void,
) {
  return (
    <Dialog key={action}>
      <DialogTrigger asChild>
        <Button size="sm" variant={ACTION_VARIANT[action]} disabled={disabled}>
          {ACTION_LABELS[action]}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{question.title}</DialogTitle>
          <DialogDescription>{question.body}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">Keep it</Button>
          </DialogClose>
          {question.answers.map((choice) => (
            <DialogClose key={choice.action} asChild>
              <Button variant={choice.variant} onClick={() => answer(choice.action)}>
                {choice.text}
              </Button>
            </DialogClose>
          ))}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * The line under a row. `alert` is a refusal and is announced at once;
 * `status` says what a tap did and waits its turn.
 */
export type RowNote = { text: string; tone: "alert" | "status" };

/** Where a row stood: whose it was, and the rows it stood below, in their order. */
export type RowPlace = { subject: string; below: string[] };
/** What became of a Story whose row is gone, in the row's place. */
export type RowLine = RowPlace & { text: string };

/** Into sight, where the row's place lies outside it: the row can be taller than what a phone shows of it. */
const showLine = (node: HTMLElement | null) => node?.scrollIntoView({ block: "nearest" });

export function rowLine({ subject, text }: RowLine) {
  return (
    <p ref={showLine} className="scroll-my-4 p-4 text-sm wrap-anywhere">
      <strong>{subject}</strong> {text}
    </p>
  );
}

/** The rows with the line under the last of those it stands below, or on top when all of them are gone. */
function withLine(rows: ReactElement[], line?: RowLine | null) {
  if (!line) return rows;
  const at = rows.findLastIndex(({ key }) => line.below.includes(String(key))) + 1;
  return [...rows.slice(0, at), <li key="line">{rowLine(line)}</li>, ...rows.slice(at)];
}

/** How long the list takes no tap once a row's buttons are gone, in milliseconds. */
const SETTLE_MS = 500;

/**
 * The list of rows. When a row leaves, or loses its buttons, the next Story's come
 * up in their place, and a second tap meant for the first would decide that one. So
 * for a moment the list takes no tap. Its buttons are not disabled for it, which
 * would take the focus from one of them. A dialog lies over the list, and is not in it.
 */
function SettlingList({ rows, children }: {
  /** What stands in the list: each row, and the row with its buttons where it has some. */
  rows: string[];
  children: ReactNode;
}) {
  const before = useRef(rows);
  const wentAt = useRef(-Infinity);
  useLayoutEffect(() => {
    if (before.current.some((row) => !rows.includes(row))) wentAt.current = performance.now();
    before.current = rows;
  });
  return (
    <ul
      className="divide-y rounded-lg border bg-card"
      onClickCapture={(event) => {
        if (performance.now() - wentAt.current >= SETTLE_MS) return;
        if (!event.currentTarget.contains(event.target as Node)) return;
        event.preventDefault();
        event.stopPropagation();
      }}
    >
      {children}
    </ul>
  );
}

type ReviewSettings = {
  apiPublishingEnabled: boolean | null;
  dryRun: boolean | null;
};

const SERIES_SKIP = "Skip allows the series to continue and holds the item temporarily.";
const SERIES_REJECT = "Reject ends this series, and the item stays out of rotation across this workspace until someone allows it again in the Library.";

function reviewGuidance(
  intent: Intent, actions: RowAction[], zone: string | null, settings?: ReviewSettings,
): string[] | null {
  if (intent.stopped_by_switch && actions.includes("resolve_cancel")) {
    return ["Direct publishing was off when this Story was ready. To post it yourself, choose Give up, wait for confirmation and check Instagram first."];
  }
  if (!settings || intent.state !== "awaiting_approval" || intent.approval_rule ||
      intent.cancel_requested || !actions.some((action) =>
        action === "approve" || action === "mark_posted" || action === "skip" || action === "reject")) return null;

  const lines: string[] = [];
  const waits = waitingLine(intent, zone);
  if (waits) lines.push(waits);
  const offersApprove = actions.includes("approve");
  if (offersApprove && settings.apiPublishingEnabled === true) {
    lines.push(settings.dryRun === true
      ? "With the current settings, Approve would simulate publishing. If dry run is off at approval, Storydump can publish to Instagram."
      : settings.dryRun === false
        ? "With the current settings, Approve would queue this Story for Instagram. If dry run is on at approval, Storydump only simulates publishing."
        : "Check publishing settings. If dry run is off at approval, Storydump can publish to Instagram.");
  } else if (settings.apiPublishingEnabled === null) {
    lines.push("Check publishing settings.");
  }
  if (actions.includes("mark_posted")) {
    lines.push(offersApprove || (settings.apiPublishingEnabled === null && !intent.link_url)
      ? "If you post it yourself in Instagram, choose Posted myself."
      : isPastPostsMedia(intent) && intent.media_kind === "video"
        ? "Find the original video in Instagram and post it as a Story, then choose Posted myself."
        : "Post it in Instagram, then choose Posted myself.");
  }
  if (actions.includes("skip")) lines.push(intent.repeat ? SERIES_SKIP : "Skip ends this Story and holds the item temporarily.");
  if (actions.includes("reject")) lines.push(intent.repeat ? SERIES_REJECT : "Reject excludes the item from rotation across this workspace until someone allows it again in the Library.");
  return lines;
}

function RealSlot({ intent, workspaceZone }: { intent: Intent; workspaceZone: string | null }) {
  const at = scheduleInstant(intent.schedule_slot_at);
  const accountZone = knownTimeZone(intent.tz);
  if (!at || (!workspaceZone && !accountZone)) return <>Slot time unavailable</>;
  const date = { weekday: "short", month: "short", day: "numeric", year: "numeric" } as const;
  return (
    <>
      {workspaceZone && <span className="inline-block">{formatScheduleTime(at, workspaceZone, date)} · workspace time</span>}
      {accountZone && accountZone !== workspaceZone && (
        <span className={workspaceZone ? "block" : "inline-block"}>
          {formatScheduleTime(at, accountZone, date)} · account time ({accountZone})
        </span>
      )}
    </>
  );
}

const identityClass = "min-w-0 grow basis-56";
const tileSize = { box: "h-10 w-10 rounded-md", glyph: "h-5 w-5" };

/** Scope the lines about a picture to an actual actionable row and its current image. */
function ReviewPreview({ intent, workspaceId, posted, photo, children }: {
  intent: Intent;
  workspaceId: string | null;
  /** The button that says it was posted, where a person takes this photo to post it (`postedByHand`). */
  posted: string | null;
  /** Draws the row's picture. */
  photo: (onUnavailableChange: (unavailable: boolean) => void) => ReactNode;
  children: ReactNode;
}) {
  const [failed, setFailed] = useState(false);
  const pastPosts = pastPostsProvenance(intent);
  const missing = failed || !thumbnailFor(intent, workspaceId);
  return (
    <>
      {photo(setFailed)}
      <div className={identityClass}>
        {children}
        {workspaceId !== null && missing && (
          <p role="status" className="mt-1 text-xs text-muted-foreground">
            {pastPosts
              ? "Preview unavailable. Find the original in Instagram before posting, or come back to this Story."
              : "Preview unavailable. Check the original before posting, or come back to this Story."}
          </p>
        )}
        {posted !== null && !missing && (
          <SharePhoto posted={posted}>
            <p className="mt-1 text-xs text-muted-foreground">Open the photo to save it.</p>
          </SharePhoto>
        )}
      </div>
    </>
  );
}

export function QueueView({
  intents,
  line,
  workspaceId,
  tz,
  truncatedAt,
  pending,
  actionsOf,
  noteFor,
  onAction,
  onReschedule,
  reviewSettings,
}: {
  intents: Intent[];
  /** What became of a Story that has left the list. */
  line?: RowLine | null;
  /**
   * The workspace the rows belong to, for their thumbnails; null where there
   * is no media, as in the sample workspace, and every row draws its glyph.
   */
  workspaceId: string | null;
  tz: string | null;
  /** The page limit when the list hit it, so the reader knows it is a page. */
  truncatedAt: number | null;
  /** The row whose action is in flight; every button waits while one is. */
  pending: string | null;
  /** The levers a row offers. */
  actionsOf: (intent: Intent) => RowAction[];
  /** The line under a row, if it has one. */
  noteFor: (intent: Intent) => RowNote | null;
  /** A tap, or an answer to a button's question. */
  onAction: (intent: Intent, action: TapAction) => void;
  /**
   * Moves a planned story, or edits its series; answers the refusal's
   * sentence, or null once it landed. A caller without it offers neither
   * Reschedule nor Edit series, whatever `actionsOf` says.
   */
  onReschedule?: (intent: Intent, change: RescheduleChange) => Promise<string | null>;
  /** Guide new approvals and confirm decisions in both the live and sample queues. */
  reviewSettings?: ReviewSettings;
}) {
  if (intents.length === 0 && !line) {
    return (
      <EmptyState
        icon={ListChecks}
        title="Nothing is waiting"
        description="Each Story shows up here when its slot arrives."
      />
    );
  }

  // Every lever waits while one is in flight.
  const disabled = pending !== null;
  // Planner names and rule labels can run to several lines on a phone.
  const detailBadgeClass = reviewSettings ? "max-w-full rounded-lg whitespace-normal wrap-anywhere" : undefined;

  return (
    <div className="space-y-3">
      <SettlingList
        rows={intents.flatMap((intent) => actionsOf(intent).length > 0
          ? [intent.id, `${intent.id} ${intent.entered_state_at}`] : [intent.id])}
      >
        {/* A past-posts item goes by its own name; the API sends it, and this is the
            guard for a row that arrives without it. */}
        {withLine(intents.map(withPastPostsName).map((intent) => {
          const actions = actionsOf(intent);
          const note = noteFor(intent);
          const byline = approvedBy(intent);
          // The rule's words, once for the row: its badge and its questions.
          const repeats = intent.repeat ? describeRepeat(intent.repeat) : null;
          const origin = pastPostsProvenance(intent);
          const provenanceZone = tz ?? knownTimeZone(intent.tz);
          const review = reviewGuidance(intent, actions, provenanceZone, reviewSettings);
          const posted = postedByHand(intent, actions);
          const identity = (
            <>
              <p className="truncate font-medium">{intent.file_name}</p>
              <p className="text-sm text-muted-foreground">
                {accountLabel(intent)} ·{" "}
                {reviewSettings ? <RealSlot intent={intent} workspaceZone={tz} /> : (
                  <span className="whitespace-nowrap">{formatSlot(intent.schedule_slot_at, tz ?? "UTC")}</span>
                )}
                {intent.category ? ` · ${intent.category}` : ""}
              </p>
              {origin && (
                <p className="text-xs text-muted-foreground">
                  {reviewSettings && !provenanceZone
                    ? provenanceLabel({ ...origin, original_at: null })
                    : provenanceLabel(origin, reviewSettings ? provenanceZone ?? "UTC" : tz ?? "UTC")}
                </p>
              )}
              {intent.link_url && <ItemLink link={intent.link_url} className="mt-0.5" />}
              {driveFile(intent, actions)}
            </>
          );
          const act = (action: TapAction) => onAction(intent, action);
          // One of the Story's buttons, for the row and for its opened photo. `answer` hears
          // the tap, or what a person chose where the button asks first.
          const lever = (action: Lever, answer: (action: TapAction) => void) => {
            const question: Question | undefined = reviewSettings && action === "reject"
              ? {
                  title: "Reject this Story?",
                  body: repeats
                    ? `${intent.file_name} repeats ${repeats}. ${SERIES_REJECT} ${SERIES_SKIP}`
                    : `${intent.file_name} will be excluded from rotation across this workspace until someone allows it again in the Library. Choose Skip to hold it temporarily.`,
                  answers: [{ text: "Reject", variant: "destructive", action: "reject" }],
                }
              : ASK[action]?.(intent, repeats);
            if (question) return askFirst(action, disabled, question, answer);
            return (
              <Button
                key={action}
                size="sm"
                // Beside Approve, Posted myself is the other way and must not look like it.
                variant={action === "mark_posted" && actions.includes("approve") ? "outline" : ACTION_VARIANT[action]}
                disabled={disabled}
                onClick={() => answer(action)}
              >
                {actionLabel(action, intent)}
              </Button>
            );
          };
          const photo = (onUnavailableChange?: (unavailable: boolean) => void) => (
            <StoryViewer
              key={thumbnailFor(intent, workspaceId)}
              intent={intent}
              workspaceId={workspaceId}
              actions={actions}
              lever={lever}
              onAction={act}
            >
              {mediaTile({ media: intent, workspaceId, ...tileSize, onUnavailableChange })}
            </StoryViewer>
          );
          return (
            <li
              key={intent.id}
              id={storyAnchor(intent.media_item_id, intent.ig_account_id)}
              className="scroll-mt-6 p-4"
            >
              <div className="flex flex-wrap items-center gap-4">
                {review || posted !== null ? (
                  <ReviewPreview
                    key={thumbnailFor(intent, workspaceId) ?? "missing"}
                    intent={intent}
                    workspaceId={workspaceId}
                    posted={posted}
                    photo={photo}
                  >
                    {identity}
                  </ReviewPreview>
                ) : (
                  <>
                    {photo()}
                    <div className={identityClass}>{identity}</div>
                  </>
                )}

                <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
                  {intent.origin === "planned" && (
                    <Badge variant="outline" className={detailBadgeClass}>
                      {intent.scheduled_by ? `Planned by ${intent.scheduled_by}` : "Planned"}
                      {repeats &&
                        // The rule's time is the story's own; say whose when it is not the page's.
                        ` · Repeats ${repeats}${intent.tz !== tz ? ` (${intent.tz})` : ""}`}
                    </Badge>
                  )}
                  <Badge
                    variant="secondary"
                    className={
                      TONE_CLASS[
                        intent.published_via === "dry_run"
                          ? "inert"
                          : INTENT_STATE_TONE[intent.state]
                      ]
                    }
                  >
                    {intent.published_via === "dry_run"
                      ? "dry run"
                      : (STATE_LABELS[intent.state] ?? intent.state)}
                  </Badge>
                  {byline && <Badge variant="outline" className={detailBadgeClass}>{byline}</Badge>}
                  {intent.cancel_requested && (
                    <Badge
                      variant="secondary"
                      className={TONE_CLASS.attention}
                    >
                      Cancelling
                    </Badge>
                  )}
                </div>

                {actions.length > 0 && (
                  <div key={intent.entered_state_at} className="flex flex-wrap items-center gap-2">
                    {pending === intent.id && (
                      <Loader2
                        className="h-4 w-4 animate-spin text-muted-foreground"
                        aria-hidden
                      />
                    )}
                    {actions.map((action) => {
                      if (action === "reschedule" || action === "edit_series") {
                        return onReschedule ? (
                          <RescheduleDialog
                            key={action}
                            intent={intent}
                            label={ACTION_LABELS[action]}
                            disabled={disabled}
                            series={action === "edit_series"}
                            onSubmit={onReschedule}
                          />
                        ) : null;
                      }
                      return lever(action, act);
                    })}
                  </div>
                )}
              </div>

              {review && (
                <div className="mt-2 space-y-1 text-sm text-muted-foreground">
                  <p className="font-medium text-foreground">Review this Story</p>
                  {review.map((line) => <p key={line}>{line}</p>)}
                </div>
              )}

              {intent.not_posted_line && (
                <p className="mt-2 text-sm text-muted-foreground">{intent.not_posted_line}</p>
              )}

              {note && (
                <p
                  role={note.tone}
                  className={cn(
                    "mt-2 text-sm",
                    note.tone === "alert"
                      ? "text-destructive"
                      : "text-muted-foreground",
                  )}
                >
                  {note.text}
                </p>
              )}
            </li>
          );
        }), line)}
      </SettlingList>

      {truncatedAt !== null && (
        <p className="text-xs text-muted-foreground">
          Showing the first {truncatedAt} posts. More are waiting beyond this
          page.
        </p>
      )}
    </div>
  );
}

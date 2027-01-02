"use client";

import { useEffect, useOptimistic, useRef, useState, useTransition, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ItemLink } from "@/components/dashboard/item-link";
import { LinkDialog } from "@/components/dashboard/media/link-dialog";
import { LibraryPhoto } from "./library-photo";
import { LibraryPreview } from "./library-preview";
import { MarkLine } from "./mark-line";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { RULE_LABELS, autoApproveHint } from "@/lib/approvals";
import {
  PAST_POSTS_MEDIA_CHECKED_COPY,
  pastPostsProvenance,
  provenanceLabel,
  slideLabel,
} from "@/lib/past-posts-media";
import {
  allowItemRefusalCopy,
  autoApproveRefusalCopy,
  linkRefusalCopy,
  notBeforeRefusalCopy,
  submitAllowItem,
  submitSetItemAutoApprove,
  submitSetItemLink,
  submitSetItemNotBefore,
} from "@/lib/command-client";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import type { RefusalFacts } from "@/lib/refusal-facts";
import type { LibraryPreviewBudget } from "@/lib/library-previews";
import { dayLabel, notBeforeDay } from "@/lib/not-before";
import { formatInZone, instant } from "@/lib/zoned-dates";
import { thumbnailFor } from "@/lib/thumbnails";
import { cn } from "@/lib/utils";

/**
 * One item in the library: its picture, which opens when tapped (`LibraryPhoto`),
 * its name, link and badges, and its three actions, Link…, Schedule… and
 * Auto-approve.
 *
 * A rejected item says so under its name, beside the button that allows it
 * again. It can't be scheduled, so it has no Schedule… until then. An item that
 * is not to run before a day names the day there, beside the button that removes
 * it, and can be scheduled for a day from then on. Where the button that was
 * pressed goes with its line, Schedule… takes the focus, or Allow again on an
 * item that is still rejected.
 *
 * ── Auto-approve (#1477), and why the card is its own component ──────────
 *
 * The toggle sends `set_item_auto_approve` with the value it moves TO, and
 * shows that value at once, with the 🔁 badge beside the posting badge: React's
 * optimistic state, held by one transition that runs the command and the
 * re-read after it. Once the transition ends the card shows the server's flag
 * again, so a refusal needs no undo (the value falls back by itself, and the
 * refusal is said under the actions), and a flag changed from Telegram's
 * Configure shows as it is. Nothing remounts, so the toggle just pressed keeps
 * focus.
 *
 * The toggle always shows, as Configure does on the card: the flag is a
 * standing Approve, and its tooltip says when it acts. It goes by its rule's
 * name (`RULE_LABELS.item`), the name the Queue's by-line gives a story the
 * flag approved.
 *
 * ── An item from a connected account's past posts (#1644) ─────────────────
 *
 * `item` is the row to draw, a past-posts item already under its own name
 * (`withPastPostsName`). Its picture uses the Library preview budget, and its card says what is known of it:
 * where it came from, and that its media is checked when it is used. It does
 * not say the item matches: the library lists items whatever a source's
 * settings leave out of the pool. Only `check` says whether one can be
 * scheduled, for the account a person chose. On the shortlist every one can, and
 * `reason` is one line about its history.
 */

function formatBytes(bytes: number | null): string {
  if (bytes === null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso: string, tz: string): string {
  if (Number.isNaN(instant(iso).getTime())) return "Unavailable";
  return formatInZone(iso, tz, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/** On a narrow card it takes two lines rather than run out of it, and the dot never starts one. */
function postingBadge(times: number) {
  return <Badge variant={times ? "secondary" : "outline"}
    className={cn("min-w-0 shrink rounded-lg text-center text-balance whitespace-normal", times > 0 && TONE_CLASS.active)}>
    <span>Workspace <span className="whitespace-nowrap">rotation ·</span> {times ? `${times} ${times === 1 ? "use" : "uses"}` : "None recorded"}</span>
  </Badge>;
}

export function MediaCard({
  item,
  workspaceId,
  tz,
  apiPublishing,
  onSchedule,
  previewBudget,
  check,
  reason,
  hidden,
  suggestionActions,
}: {
  item: LibraryItem;
  workspaceId: string;
  /** The zone the day a past-posts item was posted is read on: the workspace's. */
  tz: string;
  /** Whether Post to Instagram for me is on; null when it could not be read. */
  apiPublishing: boolean | null;
  /** Opens the grid's one Schedule dialog for this item; focus goes back to `opener`. */
  onSchedule: (item: LibraryItem, opener: HTMLButtonElement) => void;
  previewBudget: LibraryPreviewBudget;
  /** What the account the page is checked for can do with the item, as a sentence. */
  check?: string | null;
  /** On the shortlist: what speaks for the item, above everything the card says of it. */
  reason?: string | null;
  hidden?: boolean;
  /** On the shortlist, only local edits and opening Schedule are available. */
  suggestionActions?: ReactNode;
}) {
  const router = useRouter();
  // The flag as shown: the server's, or the value a toggle is sending.
  const [autoApprove, setAutoApprove] = useOptimistic(item.auto_approve);
  // A toggle's command and the re-read after it, as one transition.
  const [pending, startTransition] = useTransition();
  const [notice, setNotice] = useState<string | null>(null);
  const rejected = !!item.marks?.some(({ kind }) => kind === "reject");
  const notBefore = notBeforeDay(item, tz);
  const schedule = useRef<HTMLButtonElement>(null);
  const allow = useRef<HTMLButtonElement>(null);
  /** The marks when one was last taken off, until the re-read shows them without it. */
  const takenOff = useRef<string | null>(null);
  const marks = `${rejected} ${notBefore}`;
  useEffect(() => {
    if (takenOff.current === null || takenOff.current === marks) return;
    takenOff.current = null;
    if (document.activeElement === document.body) (schedule.current ?? allow.current)?.focus({ preventScroll: true });
  }, [marks]);

  // Sets or clears an item's link; answers the refusal's sentence, or null once saved.
  async function saveLink(target: Pick<LibraryItem, "id">, link: string | null): Promise<string | null> {
    const result = await submitSetItemLink(workspaceId, target.id, link);
    if (result.ok) {
      router.refresh();
      return null;
    }
    if (result.status === 404) router.refresh();
    return linkRefusalCopy(result.error, result.status);
  }

  // Sets or removes the day it may run again; answers as `saveLink` does.
  async function saveNotBefore(day: string | null): Promise<string | null> {
    const result = await submitSetItemNotBefore(workspaceId, item.id, day);
    if (result.ok) {
      router.refresh();
      return null;
    }
    if (result.status === 404) router.refresh();
    return notBeforeRefusalCopy(result.error, result.status, result.facts, tz);
  }

  function submit(
    send: () => ReturnType<typeof submitAllowItem>,
    refusalCopy: (reason: unknown, status?: number, facts?: RefusalFacts) => string,
  ) {
    // One at a time: a tap while the last, or its re-read, is awaited does nothing.
    if (pending) return;
    setNotice(null);
    startTransition(async () => {
      const result = await send();
      if (result.ok) {
        // Inside the transition, so the buttons wait, and the toggle shows what
        // it sent, until the re-read lands with the server's answer.
        router.refresh();
        return;
      }
      setNotice(refusalCopy(result.error, result.status, result.facts));
      // A refusal about the item (gone, or removed) means the library is stale.
      if (result.status === 404 || result.status === 409) router.refresh();
    });
  }

  function toggleAutoApprove() {
    const next = !autoApprove;
    submit(() => {
      setAutoApprove(next);
      return submitSetItemAutoApprove(workspaceId, item.id, next);
    }, autoApproveRefusalCopy);
  }

  const origin = pastPostsProvenance(item);
  const media = {
    file_name: item.file_name,
    media_kind: item.media_kind,
    media_item_id: item.id,
    has_thumbnail: item.has_thumbnail,
    thumbnail_version: item.thumbnail_version,
    provenance: item.provenance,
  };
  const picture = thumbnailFor(media, workspaceId);
  const pick = !!suggestionActions;
  // As high before a picture loads as after. Without one it keeps the height only beside other cards.
  const box = pick || picture ? "h-64" : "h-32 sm:h-64";

  return (
    <Card hidden={hidden} className="gap-0 overflow-hidden py-0">
      <div className={`relative flex shrink-0 items-center justify-center overflow-hidden bg-muted text-muted-foreground ${box}`}>
        {picture ? (
          <LibraryPreview
            key={picture}
            url={picture}
            alt={item.file_name}
            kind={origin ? "instagram" : "drive"}
            budget={previewBudget}
            viewer={(src) => (
              <LibraryPhoto
                media={media}
                workspaceId={workspaceId}
                src={src}
                by={origin ? provenanceLabel(origin, tz) : item.category ?? "Uncategorised"}
                tz={tz}
                rejected={rejected}
                notBefore={notBefore}
                onNotBefore={pick ? undefined : saveNotBefore}
              />
            )}
          />
        ) : pick ? <span className="text-sm">Preview unavailable</span> : null}
        <span className="pointer-events-none absolute bottom-2 right-2 rounded bg-background/90 px-1 text-xs uppercase tracking-wider">
          {item.mime_type?.split("/")[1] || item.media_kind || "file"}
        </span>
      </div>
      <CardContent className={pick ? "flex flex-1 flex-col gap-2 p-4" : "space-y-2 p-3"}>
        {reason && <p className="break-words font-semibold leading-snug">{reason}</p>}
        <p className={`truncate text-sm ${reason ? "text-muted-foreground" : "font-medium"}`} title={item.file_name}>
          {item.file_name}
        </p>
        {item.library_code && <p className="text-xs text-muted-foreground">
          Item code <code className="select-all">{item.library_code}</code>
        </p>}
        {rejected && <MarkLine
          button={allow}
          text="Rejected"
          action="Allow again"
          label={`Allow ${item.file_name} again`}
          pending={pending}
          onAction={() => submit(() => {
            takenOff.current = marks;
            return submitAllowItem(workspaceId, item.id);
          }, allowItemRefusalCopy)}
        />}
        {notBefore && <MarkLine
          text={`Not before ${dayLabel(notBefore)}`}
          action="Remove date"
          label={`Remove date from ${item.file_name}`}
          pending={pending}
          onAction={() => submit(() => {
            takenOff.current = marks;
            return submitSetItemNotBefore(workspaceId, item.id, null);
          }, (reason, status, facts) => notBeforeRefusalCopy(reason, status, facts, tz))}
        />}
        {origin?.slide && !pick && <p className="text-xs font-medium">{slideLabel(origin.slide)}</p>}
        {origin && (
          <div className="space-y-0.5 text-xs text-muted-foreground">
            <p>{provenanceLabel({ ...origin, original_at: null }, tz)}</p>
            <p>{origin.original_at ? `Original post · ${formatDate(origin.original_at, tz)}` : "Original date unavailable"}</p>
            <p>{PAST_POSTS_MEDIA_CHECKED_COPY}</p>
          </div>
        )}
        {check && <p className="break-words text-xs font-medium">{check}</p>}
        {item.link_url && <ItemLink link={item.link_url} />}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Badge variant="outline" className="text-xs">
            <span className="min-w-0 break-all whitespace-normal">{item.category ?? "Uncategorised"}</span>
          </Badge>
          <div className="flex min-w-0 items-center gap-1">
            {autoApprove && (
              <Badge variant="outline" className="text-xs" title={`${RULE_LABELS.item} is on`}>
                <span aria-hidden>🔁</span>
                <span className="sr-only">{`${RULE_LABELS.item} is on`}</span>
              </Badge>
            )}
            {/* The count is the whole workspace's, and a pick's reason is one account's. */}
            {!pick && postingBadge(item.times_posted)}
          </div>
        </div>
        {!pick && <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>{formatBytes(item.file_size)}</span>
          <span>Added · {formatDate(item.created_at, tz)}</span>
        </div>}
        {/* Three actions wrap on a narrow card rather than overflow it. */}
        <div className="mt-auto flex flex-wrap justify-end gap-2">
          {suggestionActions || <LinkDialog item={item} onSubmit={saveLink} />}
          {!rejected && <Button
            ref={schedule}
            variant={pick ? "default" : "outline"}
            data-pick={pick ? "" : undefined}
            size="sm"
            aria-label={`Schedule ${item.file_name}`}
            onClick={(event) => onSchedule(item, event.currentTarget)}
          >
            Schedule…
          </Button>}
          {!pick && <Button
            variant={autoApprove ? "default" : "outline"}
            size="sm"
            aria-pressed={autoApprove}
            aria-label={`${RULE_LABELS.item} ${item.file_name}`}
            title={autoApproveHint(item, apiPublishing)}
            // Held with `aria-disabled`, not `disabled`, while its answer or
            // the re-read is awaited: a button that becomes disabled loses focus.
            aria-disabled={pending}
            onClick={toggleAutoApprove}
          >
            {RULE_LABELS.item}
          </Button>}
        </div>
        {notice && (
          <p role="alert" className="text-xs text-destructive">
            {notice}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

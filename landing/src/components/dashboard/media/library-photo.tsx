"use client";

import { useId, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { addDays } from "@/lib/calendar-month";
import { PLAN_HORIZON_DAYS } from "@/lib/command-client";
import type { ThumbnailMedia } from "@/lib/thumbnails";
import { describedBy } from "@/lib/utils";
import { dateInZone } from "@/lib/zoned-dates";
import { PhotoViewer } from "./photo-viewer";

/**
 * A Library card's photo, opened: whole, and under it the day before which it
 * is not to run.
 *
 * It has the form and reaches no network: `onNotBefore` sends the day (or
 * `null` to remove it) and answers with the refusal's sentence, or null once it
 * is saved. The port owns the rule for a day; the field only offers the days
 * that are left.
 */
export function LibraryPhoto({ media, workspaceId, src, by, tz, rejected, notBefore, onNotBefore }: {
  media: ThumbnailMedia;
  workspaceId: string;
  src: string;
  by: string;
  tz: string;
  /** A rejected photo can't be planned on any day, so the hint doesn't say it can. */
  rejected: boolean;
  /** The day set now, `YYYY-MM-DD`. */
  notBefore: string | null;
  /** Without it the photo only opens. */
  onNotBefore?: (day: string | null) => Promise<string | null>;
}) {
  const ids = useId();
  const [open, setOpen] = useState(false);
  const [day, setDay] = useState("");
  const [today, setToday] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  function onOpenChange(next: boolean) {
    if (pending) return;
    if (next) {
      setDay(notBefore ?? "");
      setToday(dateInZone(new Date(), tz));
      setNotice(null);
    }
    setOpen(next);
  }

  async function send(next: string | null) {
    if (pending || !onNotBefore) return;
    // An alert whose text does not change is not read again: clear it before asking.
    setNotice(null);
    setPending(true);
    try {
      const refusal = await onNotBefore(next);
      if (refusal === null) setOpen(false);
      else setNotice(refusal);
    } finally {
      setPending(false);
    }
  }

  const changed = day !== "" && day !== notBefore;
  return (
    <PhotoViewer
      media={media}
      workspaceId={workspaceId}
      src={src}
      by={by}
      buttonClass="focus-visible:ring-inset"
      photoClass={onNotBefore && "max-h-[calc(100dvh-28rem)]"}
      open={open}
      onOpenChange={onOpenChange}
    >
      {onNotBefore && (
        <form
          className="space-y-4"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (changed) void send(day);
          }}
        >
          <div className="space-y-2">
            <Label htmlFor={`${ids}-day`}>Not before</Label>
            <Input
              id={`${ids}-day`}
              type="date"
              min={today && addDays(today, 1)}
              max={today && addDays(today, PLAN_HORIZON_DAYS)}
              aria-describedby={describedBy(`${ids}-hint`, notice && `${ids}-notice`)}
              value={day}
              onChange={(event) => setDay(event.target.value)}
            />
            <p id={`${ids}-hint`} className="text-xs text-muted-foreground">
              Storydump won&apos;t pick it before that day, on any account.
              {!rejected && " You can still plan it yourself for a day from then on."}
            </p>
          </div>
          {notice && (
            <p id={`${ids}-notice`} role="alert" className="text-sm text-destructive">
              {notice}
            </p>
          )}
          <DialogFooter>
            {notBefore && (
              <Button type="button" variant="outline" className="sm:mr-auto" disabled={pending} onClick={() => void send(null)}>
                Remove date
              </Button>
            )}
            <Button type="submit" disabled={pending || !changed}>
              {pending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
              Save
            </Button>
          </DialogFooter>
        </form>
      )}
    </PhotoViewer>
  );
}

"use client";

import { useEffect, useId, useState } from "react";
import {
  loadScheduleWeek,
  scheduleWeekHref,
  weekOf,
  type ScheduleWeek as Week,
  type WeekDay,
  type WeekEntry,
} from "@/lib/schedule-week";
import { cn } from "@/lib/utils";
import { formatCalendarDate, formatInZone } from "@/lib/zoned-dates";

/** The week behind the form: no time chosen yet, a read under way, one that failed, or the week. */
export type WeekRead = "unasked" | "loading" | "unread" | Week;

/**
 * The account's week of the chosen time, read again when the account or the
 * week changes, not for another time in the same week. The dialog holds it, so
 * the question before an override does not read it again. The form never waits
 * for it.
 */
export function useScheduleWeek(
  workspaceId: string,
  accountId: string | undefined,
  tz: string | undefined,
  localAt: string,
): WeekRead {
  const from = weekOf(localAt);
  const href = accountId && tz && from ? scheduleWeekHref(workspaceId, accountId, from, tz) : null;
  const [read, setRead] = useState<{ href: string; week: Week | null } | null>(null);
  useEffect(() => {
    if (!href) return;
    const controller = new AbortController();
    void loadScheduleWeek(href, controller.signal).then((week) => {
      if (!controller.signal.aborted) setRead({ href, week });
    });
    return () => {
      controller.abort();
      // Asked for again, the week may hold more: the Story just saved, for one.
      setRead(null);
    };
  }, [href]);
  if (!href) return "unasked";
  // One account's week is never drawn under another's name.
  if (read?.href !== href) return "loading";
  return read.week ?? "unread";
}

const KINDS = [["planned", "Planned"], ["repeats", "Repeats"], ["slots", "Regular slots"]] as const;
const filled = (day: WeekDay) => KINDS.filter(([kind]) => day[kind].length > 0);

/** How many of a kind a day lists before "+N more": a schedule can hold 50 slots a day. */
const LISTED = 8;

export const shortDate = (date: string) =>
  formatCalendarDate(date, { weekday: "short", month: "short", day: "numeric" });

function Entries({ entries, tz }: { entries: WeekEntry[]; tz: string }) {
  return (
    <ul className="flex flex-wrap gap-x-2">
      {entries.slice(0, LISTED).map(({ at, name }, index) => (
        <li key={index} className={cn("min-w-0 break-words", name && "w-full")}>
          {formatInZone(at, tz, { hour: "numeric", minute: "2-digit" })}
          {name && ` ${name}`}
        </li>
      ))}
      {entries.length > LISTED && <li>+{entries.length - LISTED} more</li>}
    </ul>
  );
}

function Day({ day, chosen, partial, tz }: { day: WeekDay; chosen: boolean; partial: boolean; tz: string }) {
  const kinds = filled(day);
  return (
    <li
      aria-current={chosen ? "date" : undefined}
      className={cn("grid grid-cols-[5rem_1fr] gap-x-2 px-2 py-1.5", chosen && "bg-muted")}
    >
      <span className="font-medium">{shortDate(day.date)}</span>
      {kinds.length === 0 ? !partial && <span className="text-muted-foreground">Nothing coming up</span> : (
        <dl className="grid grid-cols-[5rem_1fr] gap-x-2">
          {kinds.map(([kind, label]) => (
            <div key={kind} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="min-w-0"><Entries entries={day[kind]} tz={tz} /></dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}

function Days({ week, chosen, tz }: { week: Week; chosen: string; tz: string }) {
  if (week.days.length === 0) return <p>That week has passed.</p>;
  const empty = week.days.every((day) => filled(day).length === 0);
  return (
    <>
      <p className="text-xs text-muted-foreground">
        {week.current ? "Now" : shortDate(week.days[0].date)} to {shortDate(week.days.at(-1)!.date)} ({tz}).
        {week.current && " Stories already due are not listed."}
      </p>
      {empty ? !week.partial && <p>Nothing is coming up that week.</p> : (
        <ol className="divide-y text-xs">
          {week.days.map((day) => (
            <Day key={day.date} day={day} chosen={day.date === chosen} partial={week.partial} tz={tz} />
          ))}
        </ol>
      )}
      {week.partial && <p className="text-xs text-muted-foreground">There may be more that week than is shown here.</p>}
    </>
  );
}

/**
 * What is already coming up on the account in the week of the chosen time
 * (#157), each kind under its own label. It holds only what is saved: the Story
 * being scheduled is not in it, and its day is marked instead.
 */
export function ScheduleWeek({ week, accountName, chosen, tz }: {
  week: WeekRead;
  accountName: string;
  /** The chosen date. */
  chosen: string;
  /** The clock the time is typed on, which the days and times here read on too. */
  tz: string;
}) {
  const title = useId();
  if (week === "unasked") {
    return <p className="text-sm text-muted-foreground">Choose a time to see what is already coming up that week.</p>;
  }
  return (
    <section aria-labelledby={title} className="space-y-2 text-sm">
      <h3 id={title} className="font-medium">Already coming up on {accountName}</h3>
      {week === "loading" ? (
        <p role="status" className="text-muted-foreground">Loading that week…</p>
      ) : week === "unread" ? (
        <p role="status">That week could not be loaded. You can still schedule this Story.</p>
      ) : (
        <Days week={week} chosen={chosen} tz={tz} />
      )}
    </section>
  );
}

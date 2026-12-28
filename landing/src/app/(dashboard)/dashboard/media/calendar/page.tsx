import { CalendarHeader } from "@/components/dashboard/page-headers";
import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { workspaceFetch } from "@/lib/workspaces";
import {
  POSTED_STATES,
  QUEUE_STATES,
  REVIEW_REQUIRED_STATE,
  type AccountsResponse,
  type StatsResponse,
  type WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import {
  LIST_LIMIT_MAX,
  NON_TERMINAL_STATES,
  type Intent,
  type IntentsResponse,
} from "@/lib/intents";
import {
  addDays,
  calendarHref,
  monthGrid,
  monthOf,
  namedRepeats,
  NAMES_PER_DAY,
  parseDay,
  parseMonth,
  predictedDays,
  upcomingCuts,
  type IntentDaysResponse,
  type RepeatOccurrence,
  type UpcomingResponse,
} from "@/lib/calendar-month";
import { destinationName } from "@/lib/destination";
import { withPastPostsName } from "@/lib/past-posts-media";
import { postingIntervalMinutes } from "@/lib/schedule";
import { thumbnailMedia, type ThumbnailMedia } from "@/lib/thumbnails";
import type { Destination } from "@/lib/types";
import { dateInZone } from "@/lib/zoned-dates";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { CalendarAccountSelect } from "@/components/dashboard/media/calendar-account-select";
import { CalendarDay } from "@/components/dashboard/media/calendar-day";
import { ContentCalendar } from "@/components/dashboard/media/content-calendar";
import { StatCard } from "@/components/ui/card";

/**
 * A row's place on the calendar's lanes: its slot, its name and the fields its
 * chip's picture reads, not the whole row. The month is a client component,
 * and every field handed to it is sent to the browser.
 */
const lane = (
  story: Pick<Intent, "schedule_slot_at" | "file_name" | "category"> & ThumbnailMedia,
) => {
  // A past-posts item goes by its own name; the API sends it, and this is the
  // guard for a row that arrives without it.
  const row = withPastPostsName(story);
  return {
    scheduled_for: row.schedule_slot_at,
    media_name: row.file_name,
    category: row.category ?? "uncategorised",
    media: thumbnailMedia(row),
  };
};

/** A story on the calendar's lanes, from the intent ledger. */
const laneItem = (i: Intent) => ({
  ...lane(i),
  type: i.origin === "planned" ? ("planned" as const) : ("queued" as const),
});

/**
 * A repeating series' later occurrence on the lanes (#485), on the day the API
 * placed it on, with its rule, and its zone where the workspace reads another.
 */
const repeatItem = (r: RepeatOccurrence, tz: string) => ({
  ...lane(r),
  day: r.day,
  type: "repeat" as const,
  rule: r.repeat,
  zone: r.tz !== tz ? r.tz : undefined,
});

/** An account as the chooser and the month name it: its id and name, not the whole row. */
const named = (account: Destination) => ({ id: account.id, name: destinationName(account) });

/**
 * The calendar's bounded reads. Every COUNT on this page is one the
 * API counted: `stats`, or the month read's count per day. The one counted
 * here is a day's predicted slots, from the upcoming read's list, which says
 * where it was cut; every day from there on says it may hold more.
 *
 * The month on screen is two reads (#1634). What it posted: every local day on
 * its grid with how many stories it posted and the newest names
 * (`intents/days`), so a day early in a busy month is counted as fully as
 * yesterday. What is coming (`upcoming`): the stories a person planned that
 * are still scheduled, the slots the cadence will open, and each repeating
 * series' later occurrences (#485), each on its local day. A day opened from its cell is one more read: that day's stories, every
 * state, in time order.
 *
 * `?account=` shows one of several Instagram accounts. The API narrows what it
 * counts or cuts, and every row of what is coming names its account.
 */
const CALENDAR_QUEUE_LIMIT = 10;

/**
 * The planned stories past their slot, waiting on a person or being posted.
 * One still `scheduled` comes from the upcoming read, on its day, so each
 * planned story is in one read.
 */
const PLANNED_UNDERWAY = NON_TERMINAL_STATES.filter((s) => s !== "scheduled").join(",");

export default async function CalendarPage({
  searchParams,
}: {
  searchParams: Promise<{ month?: string; day?: string; account?: string; story?: string | string[] }>;
}) {
  const { workspaceId, context } = await requireWorkspacePage();
  const params = await searchParams;

  function screen(content: React.ReactNode, chooser?: React.ReactNode) {
    return (
      <WorkspacePageScope scope={context}>
        <div className="space-y-6">
          <CalendarHeader action={chooser} />
          {content}
        </div>
      </WorkspacePageScope>
    );
  }

  // Which month to draw depends on today in the WORKSPACE's zone, so its
  // config is read first. Whose stories the reads after it ask for depends on
  // the accounts.
  const [configResult, accountsResult] = await Promise.all([
    workspaceFetch<WorkspaceConfig>("", workspaceId),
    workspaceFetch<AccountsResponse>("accounts", workspaceId),
  ]);
  if (!configResult.ok || !accountsResult.ok) {
    return screen(<RouterUnavailable what="Your calendar" />);
  }
  const config = configResult.data;
  const { accounts } = accountsResult.data;
  // With one account there is nothing to choose. An address that names an
  // account the workspace doesn't list shows all of them, as the chooser says.
  const requestedAccount = accounts.find(({ id }) => id === params.account);
  const account = accounts.length > 1 ? requestedAccount ?? null : null;
  const only = account ? `&account=${account.id}` : "";
  const tz = config.tz ?? "UTC";
  const today = dateInZone(new Date(), tz);

  const asked = parseDay(params.day);
  const month = parseMonth(params.month) ?? monthOf(asked ?? today);
  const grid = monthGrid(month);
  // A day off the grid is not this month's to open.
  const day = asked !== null && grid.dates.includes(asked) ? asked : null;
  const chooser = accounts.length > 1 && (
    <CalendarAccountSelect
      accounts={accounts.map(named)}
      account={account?.id ?? null}
      month={month}
      day={day}
    />
  );

  const [historyResult, queueResult, plannedResult, upcomingResult, statsResult, dayResult] =
    await Promise.all([
      workspaceFetch<IntentDaysResponse>(
        `intents/days?state=${POSTED_STATES}&from=${grid.from}&to=${grid.to}&per_day=${NAMES_PER_DAY}${only}`,
        workspaceId,
      ),
      // The stories under way are split by origin, so each is in one read: the
      // slot plan's soonest ten, and every story a person planned that is past
      // its slot, which the ten can then never push off the month.
      workspaceFetch<IntentsResponse>(
        `intents?state=${QUEUE_STATES}&origin=cadence&limit=${CALENDAR_QUEUE_LIMIT}${only}`,
        workspaceId,
      ),
      workspaceFetch<IntentsResponse>(
        `intents?state=${PLANNED_UNDERWAY}&origin=planned&limit=${LIST_LIMIT_MAX}${only}`,
        workspaceId,
      ),
      // What is coming on the grid's days. A predicted slot is the API's
      // projection of the cadence, never a story: the slot plan mints a story
      // only when its slot comes due.
      workspaceFetch<UpcomingResponse>(`upcoming?from=${grid.from}&to=${grid.to}`, workspaceId),
      workspaceFetch<StatsResponse>(account ? `stats?account=${account.id}` : "stats", workspaceId),
      day === null
        ? null
        : workspaceFetch<IntentsResponse>(
            `intents?from=${day}&to=${addDays(day, 1)}&order=asc&limit=${LIST_LIMIT_MAX}${only}`,
            workspaceId,
          ),
    ]);

  // The calendar is these side by side. One missing leaves a column of zeros
  // next to real data, which reads as "nothing scheduled" rather than as "we
  // could not ask".
  if (
    !historyResult.ok ||
    !queueResult.ok ||
    !plannedResult.ok ||
    !upcomingResult.ok ||
    !statsResult.ok ||
    (dayResult !== null && !dayResult.ok)
  ) {
    return screen(<RouterUnavailable what="Your calendar" />, chooser);
  }

  const stats = statsResult.data;

  const upcoming = upcomingResult.data;
  // Where a list was cut is every account's: a cut list may have left out rows
  // of the chosen one, also when it brought none.
  const cuts = upcomingCuts(upcoming);
  const shown = <T extends { ig_account_id: string }>(rows: T[]) =>
    account ? rows.filter((row) => row.ig_account_id === account.id) : rows;
  const planned = shown(upcoming.planned);
  const slots = shown(upcoming.predicted);
  // None from an API older than this page, as during a deploy: its answer has no such list.
  const repeating = shown(upcoming.repeating ?? []);
  const repeats = namedRepeats(repeating, NAMES_PER_DAY);
  const underway = [...(queueResult.data.intents ?? []), ...(plannedResult.data.intents ?? [])];
  const queueItems = [
    ...underway.map(laneItem),
    // On the day the API placed it on, as the month's history is.
    ...planned.map((i) => ({ ...laneItem(i), day: i.day })),
    ...repeats.named.map((next) => repeatItem(next, tz)),
  ];
  // Counted here, so the month is handed a count per day rather than every slot.
  const predicted = predictedDays(slots);

  // Counted where the rows are, not re-summed from the bounded lists above.
  // A post counts on its account's own date, which is the workspace's where
  // the account has no zone of its own.
  const postsDay = dateInZone(new Date(), account?.tz ?? tz);
  const postsToday =
    (stats.posts_by_day ?? []).find((d) => d.local_date.startsWith(postsDay))
      ?.count ?? 0;
  const inFlight = QUEUE_STATES.split(",").reduce(
    (a, s) => a + (stats.intents_by_state?.[s] ?? 0),
    0,
  );
  // Counted in the total above AND named here. Surfaced only above zero: a
  // permanent "0 need review" line is noise on every healthy workspace, and
  // the operator action it points at does not exist at zero.
  const needsReview = stats.intents_by_state?.[REVIEW_REQUIRED_STATE] ?? 0;

  // Derived from the workspace's own config rather than served: the posting
  // window divided by the daily target. Null config means no answer, not zero.
  // A chosen account's own settings come first, as they do when its slots open.
  //
  // Through `schedule.ts`, which mirrors `fn_next_slot` — the function that
  // actually decides when posts go out — so it has an answer for the two
  // shapes a bare `end - start` guarded on `> 0` does not: a window that wraps
  // midnight, such as 14 → 2, reads negative, and a 24-hour window reads zero.
  const perDay = account?.posts_per_day ?? config.posts_per_day;
  const intervalMinutes = postingIntervalMinutes(
    account?.posting_hours_start ?? config.posting_hours_start,
    account?.posting_hours_end ?? config.posting_hours_end,
    perDay,
  );

  const dayIntents = dayResult?.ok ? (dayResult.data.intents ?? []) : [];
  // A saved link can only mark an actual plan in this workspace's day read.
  // Check its account even when the chooser is hidden. Never look up a URL id.
  const selectedStoryId = requestedAccount && typeof params.story === "string"
    ? dayIntents.find((row) =>
        row.id === params.story && row.ig_account_id === requestedAccount.id && row.origin === "planned"
      )?.id
    : undefined;

  return screen(
    <>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
        <StatCard label="Posts Today" value={postsToday} />
        <StatCard
          label="In Queue"
          value={inFlight}
          detail={
            needsReview > 0 &&
            (needsReview === 1 ? "1 needs review" : `${needsReview} need review`)
          }
        />
        <StatCard
          label="Posting Rate"
          value={perDay === null ? "—" : `${perDay}/day`}
          detail={
            intervalMinutes === null
              ? "interval not set"
              : `Every ${intervalMinutes} min`
          }
        />
      </div>

      <ContentCalendar
        month={month}
        history={historyResult.data.days ?? []}
        queue={queueItems}
        predicted={predicted}
        repeats={repeats.days}
        incompleteFrom={cuts.first}
        tz={tz}
        navigable
        account={account && named(account)}
        selected={day}
        workspaceId={workspaceId}
      />

      {day !== null && dayResult?.ok && (
        <CalendarDay
          date={day}
          intents={dayIntents}
          selectedStoryId={selectedStoryId}
          predicted={slots.filter((slot) => slot.day === day)}
          predictedCut={cuts.predicted !== null && day >= cuts.predicted}
          repeating={repeating.filter((next) => next.day === day)}
          repeatingCut={cuts.repeating !== null && day >= cuts.repeating}
          tz={tz}
          workspaceId={workspaceId}
          accountName={account ? destinationName(account) : undefined}
          closeHref={calendarHref(month, account?.id)}
          truncatedAt={
            dayIntents.length >= dayResult.data.limit ? dayResult.data.limit : null
          }
        />
      )}
    </>,
    chooser,
  );
}

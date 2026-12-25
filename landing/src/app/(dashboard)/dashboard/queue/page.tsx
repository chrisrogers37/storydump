import { Suspense, use } from "react";
import { CalendarClock, ListChecks } from "lucide-react";
import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { workspaceFetch } from "@/lib/workspaces";
import { workspaceEditorKey } from "@/lib/workspace-context";
import type { AccountsResponse, WorkspaceConfig } from "@/lib/dashboard-payloads";
import {
  LIST_LIMIT_MAX,
  NON_TERMINAL_STATES,
  queueOriginFilter,
  type IntentsResponse,
} from "@/lib/intents";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { DeviceCheckTime } from "@/components/dashboard/device-check-time";
import { EmptyState } from "@/components/dashboard/empty-state";
import { QueueFilter } from "@/components/dashboard/queue/queue-filter";
import { QueueList, RefreshQueue } from "@/components/dashboard/queue/queue-list";
import { QueueHeader } from "@/components/dashboard/page-headers";
import { afterTheCheck, chooseOneYourself, nextCheckTime } from "@/lib/next-check";
import { count, parseReadiness, readinessDetail } from "@/lib/readiness";
import type { RunwayResponse } from "@/lib/runway";
import { PAUSED_CHECKS_COPY } from "@/lib/schedule";
import { knownTimeZone } from "@/lib/zoned-dates";

/**
 * Every list is bounded. This asks for the API's ceiling; the
 * response echoes the limit it actually applied, and a queue that reaches it
 * says so rather than rendering the first page as the whole.
 */
const QUEUE_LIMIT = LIST_LIMIT_MAX;

/**
 * A single account's next regular check, and either what it can draw on or any
 * confirmed reason it has no matches. A failed or slow read leaves the pointer to
 * Overview in place.
 */
async function readNextCheck(workspaceId: string, config: WorkspaceConfig) {
  // The first view doesn't wait for these reads, but a refresh does.
  const options = { signal: AbortSignal.timeout(5000) };
  try {
    const [accounts, runway, mix] = await Promise.all([
      workspaceFetch<AccountsResponse>("accounts", workspaceId, options),
      workspaceFetch<RunwayResponse>("runway", workspaceId, options),
      workspaceFetch("category-mix", workspaceId, options),
    ]);
    if (!accounts.ok || !runway.ok || !mix.ok || accounts.data.accounts.length !== 1) return null;
    const [account] = accounts.data.accounts;
    const readiness = parseReadiness(mix.data)?.destinations.find(({ accountId }) => accountId === account.id);
    if (!readiness) return null;
    const supply = runway.data.accounts.find(({ id }) => id === account.id);
    const check = nextCheckTime(config, account, supply, readiness.state, new Date());
    // Supply and timing can each be known without the other.
    const reason = account.state === "active" && account.credential_status === "active" &&
      readiness.candidates === 0 && supply?.candidates === 0 &&
      ["zero_eligible", "indexing", "sources_off", "no_assignable_source"].includes(readiness.state)
      ? readinessDetail(readiness) : null;
    // Overview's own condition for sending someone to the Library.
    const matches = readiness.state === "ready" && count(readiness.candidates) === count(supply?.candidates) &&
      Number(readiness.candidates) > 0;
    return { check, reason, comesBack: check && matches
      ? { text: afterTheCheck(config, "queue"), action: chooseOneYourself(account.id) } : null };
  } catch {
    // An answer in a shape this page doesn't know confirms nothing.
    return null;
  }
}

/**
 * While something matches, when to come back. When there is no match or timing is
 * unknown, point to account and source status on Overview.
 */
function NothingToReview({ nextCheck }: { nextCheck?: ReturnType<typeof readNextCheck> }) {
  const status = nextCheck ? use(nextCheck) : null;
  const check = status?.check;
  if (check && status.comesBack) {
    return (
      <EmptyState
        icon={ListChecks}
        title="Nothing is waiting"
        description={`The next check is ${check.when}.`}
        action={status.comesBack.action}
      >
        <DeviceCheckTime instant={check.instant} zone={check.zone} />
        <p>{status.comesBack.text}</p>
      </EmptyState>
    );
  }
  return (
    <EmptyState
      icon={ListChecks}
      title="Nothing to review is visible here"
      description={status?.reason ?? (check
        ? "A review can close before you return."
        : "A scheduled check may find no match, and a review can close before you return.")}
      action={{ label: "Open Overview", href: "/dashboard" }}
    >
      {check ? (
        <>
          <p>{check.text}</p>
          <DeviceCheckTime instant={check.instant} zone={check.zone} />
        </>
      ) : <p>Check Overview to see if your account or sources need attention.</p>}
    </EmptyState>
  );
}

/**
 * The act-on-it surface (#1033): every intent the ledger has not closed, in
 * slot order, with the matrix's human levers on the one state that has them.
 *
 * Read from the ledger, never from a queue table of its own — the intent row
 * IS the record, and this page is its non-terminal view. Two
 * reads, both guarded: a workspace config that could not be fetched would
 * mean rendering slots in the wrong clock and Approve on a guess, and the
 * rule for a page with N dependencies is to guard on all N. Only an empty
 * Queue reads more, for the next check, and it shows before those answer.
 *
 * `?origin=planned` narrows it to the stories a person planned (#1413). The
 * API applies the filter, so the view stays exact past the page limit.
 */
export default async function QueuePage({
  searchParams,
}: {
  searchParams: Promise<{ origin?: string }>;
}) {
  const { workspaceId, context } = await requireWorkspacePage();
  const origin = queueOriginFilter((await searchParams).origin);

  const [configResult, intentsResult] = await Promise.all([
    workspaceFetch<WorkspaceConfig>("", workspaceId),
    workspaceFetch<IntentsResponse>(
      `intents?state=${NON_TERMINAL_STATES.join(",")}&limit=${QUEUE_LIMIT}` +
        (origin ? `&origin=${origin}` : ""),
      workspaceId,
    ),
  ]);

  if (!configResult.ok || configResult.data?.id !== workspaceId ||
      !intentsResult.ok || !Array.isArray(intentsResult.data?.intents)) {
    return (
      <WorkspacePageScope scope={context}>
        <RouterUnavailable what="The queue" />
      </WorkspacePageScope>
    );
  }

  const config = configResult.data;
  const { intents, limit } = intentsResult.data;
  const tz = knownTimeZone(config.tz);

  const content = (
    <div className="space-y-6">
      <QueueHeader tz={tz} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <QueueFilter origin={origin} />
        <RefreshQueue />
      </div>
      {config.is_paused === true && (
        <p className="text-sm text-muted-foreground">
          {PAUSED_CHECKS_COPY}
        </p>
      )}

      <QueueList
        key={workspaceEditorKey(context) + (origin ?? "")}
        workspaceId={workspaceId}
        intents={intents}
        tz={tz}
        apiPublishingEnabled={typeof config.api_publishing_enabled === "boolean" ? config.api_publishing_enabled : null}
        dryRun={typeof config.dry_run_mode === "boolean" ? config.dry_run_mode : null}
        truncatedAt={intents.length >= limit ? limit : null}
        emptyState={intents.length > 0 ? undefined : origin === "planned" ? (
          <EmptyState
            icon={CalendarClock}
            title="Nothing is planned"
            description="Plan a Story from the Library to choose its scheduled time."
            action={{ label: "Open the Library", href: "/dashboard/media" }}
          />
        ) : (
          <Suspense fallback={<NothingToReview />}>
            <NothingToReview nextCheck={readNextCheck(workspaceId, config)} />
          </Suspense>
        )}
      />
    </div>
  );
  return <WorkspacePageScope scope={context}>{content}</WorkspacePageScope>;
}

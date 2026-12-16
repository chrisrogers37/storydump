import { CalendarClock, ListChecks } from "lucide-react";
import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { workspaceFetch } from "@/lib/workspaces";
import { workspaceEditorKey } from "@/lib/workspace-context";
import type { WorkspaceConfig } from "@/lib/dashboard-payloads";
import {
  LIST_LIMIT_MAX,
  NON_TERMINAL_STATES,
  queueOriginFilter,
  type IntentsResponse,
} from "@/lib/intents";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { EmptyState } from "@/components/dashboard/empty-state";
import { QueueFilter } from "@/components/dashboard/queue/queue-filter";
import { QueueList, RefreshQueue } from "@/components/dashboard/queue/queue-list";
import { QueueHeader } from "@/components/dashboard/page-headers";
import { PAUSED_CHECKS_COPY } from "@/lib/schedule";
import { knownTimeZone } from "@/lib/zoned-dates";

/**
 * Every list is bounded. This asks for the API's ceiling; the
 * response echoes the limit it actually applied, and a queue that reaches it
 * says so rather than rendering the first page as the whole.
 */
const QUEUE_LIMIT = LIST_LIMIT_MAX;

/**
 * The act-on-it surface (#1033): every intent the ledger has not closed, in
 * slot order, with the matrix's human levers on the one state that has them.
 *
 * Read from the ledger, never from a queue table of its own — the intent row
 * IS the record, and this page is its non-terminal view. Two
 * reads, both guarded: a workspace config that could not be fetched would
 * mean rendering slots in the wrong clock and Approve on a guess, and the
 * rule for a page with N dependencies is to guard on all N.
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
            description="Plan a Story from the Media library to choose its scheduled time."
            action={{ label: "Open the Media library", href: "/dashboard/media" }}
          />
        ) : (
          <EmptyState
            icon={ListChecks}
            title="Nothing to review is visible here"
            description="A scheduled check may find no match, and a review can close before you return. Check Overview for the next scheduled check."
            action={{ label: "Open Overview", href: "/dashboard" }}
          />
        )}
      />
    </div>
  );
  return <WorkspacePageScope scope={context}>{content}</WorkspacePageScope>;
}

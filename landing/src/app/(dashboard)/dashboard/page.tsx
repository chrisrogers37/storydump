import { resolveEntrySession } from "@/lib/entry-session";
import { requireWorkspacePage } from "@/lib/page-guards";
import { resolveWorkspaceContext } from "@/lib/workspace-context";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { workspaceFetch } from "@/lib/workspaces";
import {
  HISTORY_STATES,
  REVIEW_REQUIRED_STATE,
  deriveFolderMix,
  deriveSourceShares,
  deriveSummary,
  type AccountsResponse,
  type SourcesResponse,
  type StatsResponse,
  type WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import type { CategoryMixResponse } from "@/lib/category-mix";
import { connectInstagramStep, deriveConditions, stoppedConditions } from "@/lib/conditions";
import type { Intent, IntentsResponse } from "@/lib/intents";
import { sourcesBeingRead, whatIsHeard } from "@/lib/overview-reading";
import { overviewSetup, parseReadiness, runwayNotes } from "@/lib/readiness";
import { deriveRunway, type RunwayResponse } from "@/lib/runway";
import { parseSourceMix } from "@/lib/source-mix";
import { describeNextCheck } from "@/lib/next-check";
import { instant } from "@/lib/zoned-dates";
import type { BindingsResponse } from "@/lib/types";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { ConditionsPanel } from "@/components/dashboard/conditions-panel";
import { LiveNotice, LiveOverview, type OverviewView } from "@/components/dashboard/live-overview";
import { AnalyticsCards } from "@/components/dashboard/analytics-cards";
import { PostingChart } from "@/components/dashboard/posting-chart";
import { PostingMixCard, SourcePostingMixCard } from "@/components/dashboard/posting-mix-card";
import { RecentActivity } from "@/components/dashboard/recent-activity";
import { RunwayCard } from "@/components/dashboard/runway-card";
import { PageHeader } from "@/design/page-header";

/**
 * The overview's history strip: the ten newest outcomes. The API sorts by
 * slot, soonest first, unless asked, and `RecentActivity` draws rows in the
 * order they come, so the read asks for newest first. Ten is a glance, not a
 * log — the full list is the Queue's history and the counts come from
 * `stats`, never from this bounded read. `stoppedConditions` looks for the last
 * real post in it too, and says nothing without one.
 */
const HISTORY_LIMIT = 10;

/** The outcomes of both reads as one strip, newest first. */
const newestOutcomes = (stories: Intent[]) => stories
  .sort((a, b) => instant(b.entered_state_at).getTime() - instant(a.entered_state_at).getTime())
  .slice(0, HISTORY_LIMIT);

/** Everything under the shell, or null when one of its reads failed. */
async function readOverview(
  { session, workspaceId, context }: Awaited<ReturnType<typeof requireWorkspacePage>>,
): Promise<OverviewView | null> {
  // ONE CALL FOR THE COUNTS (#1044).
  //
  // The analytics, the categories and the media count are all one `stats`
  // call — counted where the rows are rather than re-summed from a bounded
  // list, which would be wrong on any workspace past the page size. History is
  // the intent ledger filtered to its terminal states, which is one call rather
  // than a separate endpoint.
  const [
    statsResult,
    runwayResult,
    historyResult,
    accountsResult,
    sourcesResult,
    expiredResult,
    bindingsResult,
    mixResult,
    configResult,
  ] =
    await Promise.all([
      workspaceFetch<StatsResponse>("stats", workspaceId),
      // Days of content left per account (#1478), counted on the server by
      // the planner's own rule.
      workspaceFetch<RunwayResponse>("runway", workspaceId),
      workspaceFetch<IntentsResponse>(
        `intents?state=${HISTORY_STATES}&order=desc&limit=${HISTORY_LIMIT}`,
        workspaceId,
      ),
      // The condition panel's two lists, read whole — a workspace holds a
      // handful of each, so no destination or folder is cut off by a page
      // size. Its review count comes from `stats`.
      workspaceFetch<AccountsResponse>("accounts", workspaceId),
      workspaceFetch<SourcesResponse>("sources", workspaceId),
      // The newest that expired, for the same strip. With the chats Stories are
      // sent to they also say whether Stories still go out (`stoppedConditions`).
      workspaceFetch<IntentsResponse>(`intents?state=expired&order=desc&limit=${HISTORY_LIMIT}`, workspaceId),
      workspaceFetch<BindingsResponse>("bindings", workspaceId),
      // The mix card's plan per connected folder; what each posted is `stats`.
      // A converted workspace's answer (protocol 2) also carries each
      // account's readiness, which guides setup instead of row existence.
      workspaceFetch<CategoryMixResponse & { protocol_version?: unknown; destinations?: unknown }>(
        "category-mix",
        workspaceId,
      ),
      // The workspace's zone, which Recent Activity's times are read in.
      workspaceFetch<WorkspaceConfig>("", workspaceId),
    ]);

  // EVERY dependency, not just the one that fills the most pixels. Two
  // silently-empty panels state a fact about the account that we did not
  // establish, exactly as three would — and for the condition panel an
  // unread list would state the worst such fact: that nothing needs attention.
  if (
    !statsResult.ok ||
    !runwayResult.ok ||
    !historyResult.ok ||
    !accountsResult.ok ||
    !sourcesResult.ok ||
    !expiredResult.ok ||
    !bindingsResult.ok ||
    !mixResult.ok ||
    !configResult.ok
  ) {
    return null;
  }

  const stats = statsResult.data;
  const summary = deriveSummary(stats.recent);
  // The read says which protocol the mix speaks; nothing here guesses it from
  // the rows. Protocol 1 (or an API that predates the field) has
  // `PostingMixCard`; protocol 2 has `SourcePostingMixCard`, which says when
  // it cannot read the answer rather than drawing a protocol-2 mix by
  // protocol-1 rules.
  const mixProtocol = mixResult.data.protocol_version;
  const legacyMix = mixProtocol === undefined || mixProtocol === 1;
  const sourceMix = legacyMix ? null : parseSourceMix(mixResult.data);
  const role = session.workspaces.find((w) => w.id === workspaceId)?.role;
  const isAdmin = role === "owner" || role === "admin";
  const conditions = [
    ...stoppedConditions({
      runway: runwayResult.data.accounts,
      config: configResult.data,
      history: historyResult.data.intents ?? [],
      expired: expiredResult.data.intents,
      unanswered: stats.expired_unanswered,
      bindings: bindingsResult.data.bindings,
      sources: sourcesResult.data.sources,
      isAdmin,
      now: new Date(),
    }),
    ...deriveConditions({
      accounts: accountsResult.data.accounts,
      sources: sourcesResult.data.sources,
      intentsByState: stats.intents_by_state,
    }),
  ];
  const readinessRead = parseReadiness(mixResult.data);
  const accounts = accountsResult.data.accounts;
  const [account] = accounts;
  const matchingRunway = runwayResult.data.accounts.filter((row) => row.id === account?.id);
  // Preserve the existing multi-account, other-role and legacy surfaces.
  const nextCheck = role === "owner" && mixProtocol === 2 && accounts.length === 1 && account.id
    ? describeNextCheck({
        workspaceId,
        config: configResult.data,
        account,
        runway: matchingRunway.length === 1 ? matchingRunway[0] : undefined,
        readiness: Array.isArray(mixResult.data.destinations) && mixResult.data.destinations.length === 1
          ? readinessRead : null,
        mix: sourceMix,
        sourceRows: sourcesResult.data.sources,
        conditions,
        bindings: bindingsResult.data.bindings,
        intentsByState: stats.intents_by_state,
        firstWaitsUntil: stats.first_waits_until,
        now: new Date(),
      })
    : null;
  const { setupStep, readiness } = nextCheck
    ? { setupStep: null, readiness: null }
    : overviewSetup(
        readinessRead,
        { accounts, sources: sourcesResult.data.sources },
        { isAdmin },
      );
  // The panel already says why for its account, so the row has the days alone,
  // and none stands beside a panel that can't confirm the matches they count.
  const notes = nextCheck ? {} : runwayNotes(readinessRead);
  const runway = deriveRunway(runwayResult.data)
    .filter((row) => !nextCheck || row.key !== account.id || nextCheck.supplyKnown)
    .map((row) => notes[row.key] ? { ...row, note: notes[row.key] } : row);

  // Nothing is left to fix, set up or fill in a workspace being deleted. The
  // notice above the page says so, and the history below it stays.
  const beingDeleted = context.state === "offboarding";
  const reading = beingDeleted ? [] : sourcesBeingRead(sourceMix, readinessRead, sourcesResult.data.sources, new Date());

  const content = (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        description="Last 30 days of posting activity."
      />

      {!beingDeleted && (
        <ConditionsPanel
          conditions={conditions}
          setupStep={setupStep}
          readiness={readiness}
          nextCheck={nextCheck ? { workspaceId, ...nextCheck } : null}
        />
      )}
      <LiveNotice />

      <AnalyticsCards summary={summary} />

      {!beingDeleted && (!nextCheck || runway.length > 0) && (
        <RunwayCard
          rows={runway}
          belowDays={runwayResult.data.below_days}
          told={bindingsResult.data.bindings.some((chat) => chat.state === "active")}
        />
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <PostingChart data={stats.posts_by_day ?? []} />
        {legacyMix ? (
          <PostingMixCard mix={deriveFolderMix(stats, mixResult.data)} />
        ) : (
          <SourcePostingMixCard
            mix={sourceMix ? deriveSourceShares(stats, sourceMix) : null}
            connect={accounts.length === 0 ? connectInstagramStep({ isAdmin }) : null}
          />
        )}
      </div>

      <RecentActivity
        items={newestOutcomes([...(historyResult.data.intents ?? []), ...expiredResult.data.intents])}
        waiting={["awaiting_approval", REVIEW_REQUIRED_STATE].some((state) => stats.intents_by_state[state] > 0)}
        tz={configResult.data.tz ?? "UTC"}
      />
    </div>
  );
  return { content, reading, heard: whatIsHeard(readinessRead, reading) };
}

/** Which build draws the page. The page an older one drew may not have the code a newer page needs. */
const build = () => process.env.VERCEL_DEPLOYMENT_ID ?? "";

/**
 * The page again, for `LiveOverview` to put in its own place. Null leaves what
 * is there: a read failed, the session no longer has that workspace selected, or
 * another build drew it.
 */
async function refreshOverview(drawnBy: string, shown: string): Promise<OverviewView | null> {
  "use server";
  if (drawnBy !== build()) return null;
  const entry = await resolveEntrySession();
  const selected = entry.kind === "session" ? resolveWorkspaceContext(entry.session) : null;
  if (entry.kind !== "session" || selected?.kind !== "ready" || selected.context.workspaceId !== shown) return null;
  return readOverview({ session: entry.session, workspaceId: selected.context.workspaceId, context: selected.context });
}

export default async function DashboardPage() {
  const page = await requireWorkspacePage();
  const overview = await readOverview(page);
  return (
    <WorkspacePageScope scope={page.context}>
      {overview ? (
        <LiveOverview
          workspaceId={page.workspaceId} refresh={refreshOverview.bind(null, build())}
          reading={overview.reading} heard={overview.heard}
        >
          {overview.content}
        </LiveOverview>
      ) : (
        <RouterUnavailable
          what="Your dashboard"
          detail="We couldn’t load Overview. Try again."
          retryHref="/dashboard"
        />
      )}
    </WorkspacePageScope>
  );
}

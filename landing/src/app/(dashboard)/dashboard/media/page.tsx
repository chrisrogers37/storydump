import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { workspaceFetch } from "@/lib/workspaces";
import {
  derivePoolHealth,
  type AccountsResponse,
  type MediaResponse,
  type StatsResponse,
  type WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import { pastPostsOf, type EmptyLibrarySource } from "@/lib/past-posts-media";
import { parseSourceMix } from "@/lib/source-mix";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { PoolHealth } from "@/components/dashboard/media/pool-health";
import { MediaGrid } from "@/components/dashboard/media/media-grid";

function emptySourceOf(data: unknown): EmptyLibrarySource {
  if (!data || typeof data !== "object" || !("rows" in data) || !Array.isArray(data.rows)) {
    return "unknown";
  }
  if ("protocol_version" in data) {
    if (data.protocol_version === 1) return "drive-only";
  } else if (data.rows.length > 0 && data.rows.every((row) =>
    row && typeof row.source_id === "string" &&
    (row.provider === "gdrive" || (row.provider === undefined &&
      ["automatic", "explicit", "off"].includes(row.mode))),
  )) {
    // Older folder-only responses did not name their protocol.
    return "drive-only";
  }
  const mix = parseSourceMix(data);
  const pastPosts = pastPostsOf(mix);
  if (pastPosts) return pastPosts;
  return mix && "past_posts_available" in data && data.past_posts_available === false &&
    mix.rows.every((row) => row.provider === "gdrive") ? "drive-only" : "unknown";
}

/**
 * The library is a bounded read and the bound is stated.
 *
 * The pool COUNTS come from `stats`, never from this list — an aggregate
 * derived from a truncated set is a confident wrong number, which is the whole
 * reason the aggregate route exists.
 */
const MEDIA_LIMIT = 100;

export default async function MediaLibraryPage() {
  const { workspaceId, context } = await requireWorkspacePage();

  const [mediaResult, statsResult, accountsResult, configResult] = await Promise.all([
    workspaceFetch<MediaResponse>(
      `media?state=available&limit=${MEDIA_LIMIT}`,
      workspaceId,
    ),
    workspaceFetch<StatsResponse>("stats", workspaceId),
    workspaceFetch<AccountsResponse>("accounts", workspaceId),
    workspaceFetch<WorkspaceConfig>("", workspaceId),
  ]);

  // Both, for the same reason the overview gates on all of its own: a pool
  // header over an empty grid states a fact about the library we did not
  // establish.
  if (!mediaResult.ok || !statsResult.ok) {
    return (
      <WorkspacePageScope scope={context}>
        <RouterUnavailable what="Your media library" />
      </WorkspacePageScope>
    );
  }

  const items = mediaResult.data.media ?? [];
  const health = derivePoolHealth(statsResult.data);

  // Scheduling needs the accounts and the workspace's zone, but the library
  // does not: without them the grid still shows, and the Schedule dialog says
  // they could not be read rather than offering a picker it cannot fill.
  const targets =
    accountsResult.ok && configResult.ok
      ? { accounts: accountsResult.data.accounts ?? [], workspaceTz: configResult.data.tz }
      : null;

  // The mix gives an empty library context without making it a required read.
  // Only a confirmed Drive-only answer can recommend setting up Drive.
  const mixResult =
    items.length === 0 ? await workspaceFetch<unknown>("category-mix", workspaceId) : null;
  const emptySource = mixResult?.ok ? emptySourceOf(mixResult.data) : "unknown";

  const content = (
    <div className="space-y-6">
      <PoolHealth health={health} />

      <MediaGrid
        items={items}
        limit={MEDIA_LIMIT}
        workspaceId={workspaceId}
        targets={targets}
        // For Auto-approve's tooltip. Unread is null, not off: the tooltip
        // then says nothing about posting rather than something untrue.
        apiPublishing={configResult.ok ? configResult.data.api_publishing_enabled : null}
        emptySource={emptySource}
      />
    </div>
  );
  return <WorkspacePageScope scope={context}>{content}</WorkspacePageScope>;
}

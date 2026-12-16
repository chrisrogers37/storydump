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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isLegacyFolder(row: unknown): boolean {
  if (
    !isRecord(row) || typeof row.source_id !== "string" || !row.source_id.trim() ||
    typeof row.effective !== "number" || !Number.isFinite(row.effective) ||
    "enabled" in row || "target_share" in row
  ) {
    return false;
  }
  if (row.provider === "gdrive") {
    return row.ratio === null || (typeof row.ratio === "number" && Number.isFinite(row.ratio));
  }
  // Older folder rows could name their weighting mode instead of a provider.
  return row.provider === undefined &&
    (row.mode === "automatic" || row.mode === "explicit" || row.mode === "off");
}

function emptySourceOf(data: unknown): EmptyLibrarySource {
  if (!isRecord(data) || !Array.isArray(data.rows)) return "unknown";

  const { conversion, past_posts_available: history, protocol_version: protocol } = data;
  const state = isRecord(conversion) ? conversion.state : undefined;
  if (protocol === 2) {
    if (state !== "complete") return "unknown";
    const mix = parseSourceMix(data);
    const pastPosts = pastPostsOf(mix);
    if (pastPosts) return pastPosts;
    return mix && history === false && !mix.supportedActions.includes("legacy_save") &&
      mix.rows.every((row) => row.provider === "gdrive") ? "drive-only" : "unknown";
  }

  const actions = data.supported_actions;
  const legacyActions = Array.isArray(actions) && actions.length === 1 && actions[0] === "legacy_save";
  if (
    (protocol !== undefined && protocol !== 1) ||
    (history !== undefined && history !== false) ||
    (conversion !== undefined && state !== "pending") ||
    (actions !== undefined && !legacyActions) ||
    "revision" in data || "policy_version" in data || "mode" in data || "destinations" in data
  ) {
    return "unknown";
  }

  // The pending protocol and its action can confirm an empty legacy mix.
  // An older response without an envelope needs recognizable folder rows.
  const legacyEnvelope = state === "pending" && legacyActions;
  const legacyEvidence = protocol === 1 ? legacyEnvelope : legacyEnvelope || data.rows.length > 0;
  return legacyEvidence && data.rows.every(isLegacyFolder) ? "drive-only" : "unknown";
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

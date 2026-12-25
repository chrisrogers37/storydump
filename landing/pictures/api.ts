import { readdirSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import type { UpcomingResponse } from "@/lib/calendar-month";
import type {
  AccountsResponse,
  DriveStatusResponse,
  LibraryOptions,
  LibraryPage,
  SourcesResponse,
  StatsResponse,
  WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import { SAMPLE_TZ, sampleWorkspace } from "@/lib/demo/fixtures";
import type { RunwayResponse } from "@/lib/runway";
import type { BindingsResponse, MembersResponse } from "@/lib/types";

/**
 * An invented API, so that pages behind the sign-in can be photographed.
 * It listens where the site calls when no address is set, and answers from the
 * sample's invented workspace. It checks no sign-in: nothing real is behind it.
 */

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

export const WORKSPACE = uuid(1);
const OWNER = uuid(2);
export const ACCOUNT = uuid(3);
const POST = uuid(4);
export const POST_NAME = "studio-desk.jpg";
/** Folder names wider than a phone, in words and in one piece. */
export const LONG_FOLDER = "Summer campaign, the final selection for Stories, portrait only";
const LONG_WORD = "behind_the_scenes_studio_exports_not_sorted_yet_vertical";

const PAST_POSTS = "instagram_past_posts";
/** What the schedule could pick from, and what of it has been checked. */
const CANDIDATES = 260;
const VERIFIED = 42;

/** The sample's photos: the one post has the first, the shortlist's file and its other post have the next. */
const photos = readdirSync("public/examples").filter((name) => /^[a-z]+\.webp$/.test(name)).sort();
const PICTURED = [POST, uuid(5), uuid(6)];
export const FILE_NAME = photos[1].replace(".webp", ".jpg");

function answers(query: URLSearchParams): Record<string, unknown> {
  const now = new Date();
  const sample = sampleWorkspace(now);
  const account = { ...sample.accounts.accounts[0], id: ACCOUNT };
  const { handle, display_name } = account;
  const created = sample.config.created_at;
  // The one post that comes with a picture, an old photo from Instagram.
  const post = {
    media_item_id: POST, file_name: POST_NAME, media_kind: "image" as const, has_thumbnail: true, thumbnail_version: "1",
    provenance: { provider: PAST_POSTS, origin_handle: handle, original_at: created },
  };
  const state = query.get("state") ?? "";
  const libraryPage = { next: null, first: "1", as_of: now.toISOString(), workspace_tz: SAMPLE_TZ };
  const file = {
    source_id: null, mime_type: null, file_size: null, has_thumbnail: false, thumbnail_version: null,
    link_url: null, auto_approve: false, state: "available", times_posted: 0, created_at: created,
  };
  // What the shortlist picks from for one account: an old post whose day comes
  // round, a file that was used there long ago and a post Storydump never used.
  const twoYearsAgo = new Date(now);
  twoYearsAgo.setUTCFullYear(now.getUTCFullYear() - 2);
  const yes = { eligible: true, reason: null, in_the_way: [], overridable: false };
  const forOneAccount = {
    ...libraryPage,
    items: PICTURED.map((id, n) => ({
      ...file, id, file_name: n === 1 ? FILE_NAME : POST_NAME, media_kind: "image", category: sample.queue[n].category,
      has_thumbnail: true, thumbnail_version: "1",
      provenance: [{ ...post.provenance, original_at: twoYearsAgo.toISOString() }, null, post.provenance][n],
    })),
    eligibility: [
      { ...yes, id: PICTURED[0], last_used_at: null, never_used: true },
      { ...yes, id: PICTURED[1], last_used_at: new Date(now.getTime() - 200 * 86_400_000).toISOString(), never_used: false },
      { ...yes, id: PICTURED[2], last_used_at: null, never_used: true },
    ],
  } satisfies LibraryPage;

  return {
    me: {
      user: {
        id: OWNER, primary_email: null, email_needs_verification: false,
        identities: [{ provider: "google", display_name: "Example Owner" }],
      },
      workspaces: [{ id: WORKSPACE, name: sample.config.name, role: "owner", state: "active" }],
      ops: false,
    },
    "me/tokens": { tokens: [] },
    workspace: { ...sample.config, id: WORKSPACE } satisfies WorkspaceConfig,
    "workspace/accounts": { accounts: [account] } satisfies AccountsResponse,
    "workspace/bindings": { bindings: [] } satisfies BindingsResponse,
    "workspace/invitations": { invitations: [] },
    "workspace/members": {
      members: [{
        user_id: OWNER, role: "owner", added_by_user_id: null, created_at: created, primary_email: null, user_state: "active",
      }],
    } satisfies MembersResponse,
    "workspace/tokens": { tokens: [] },
    "workspace/stats": sample.stats satisfies StatsResponse,
    "workspace/intents": {
      // What waits for the Queue, and what is done for the Overview.
      intents: state.includes("awaiting_approval")
        ? sample.queue.map((story, n) => (n === 0 ? { ...story, ...post } : story))
        : state === "expired" ? [] : sample.history.slice(0, 10),
      limit: 10,
    },
    "workspace/runway": {
      below_days: 7,
      accounts: [{
        id: ACCOUNT, handle, display_name, state: "active", posting: true, posts_per_day: 6,
        candidates: CANDIDATES, eligible: VERIFIED, verified_ready: VERIFIED, days_left: 7, low: false,
      }],
    } satisfies RunwayResponse,
    // The first folder is the account's past posts here: only a match from
    // those comes with a photo.
    "workspace/sources": {
      sources: sample.sources.sources.map((source, n) =>
        n === 0 ? { ...source, provider: PAST_POSTS, folder_ref: null, folder_name: null } : source),
    } satisfies SourcesResponse,
    "workspace/category-mix": {
      protocol_version: 2,
      revision: 1,
      mode: "custom",
      supported_actions: ["reset_equal", "set_enabled", "save_custom"],
      conversion: { state: "complete", kind: "explicit_preserved" },
      past_posts_available: true,
      rows: sample.mix.rows.map((row, n) => ({
        source_id: row.source_id,
        ...(n === 0
          ? { provider: PAST_POSTS, name: handle, origin_account_id: ACCOUNT, origin_handle: handle }
          : { provider: row.provider, name: row.name, origin_account_id: null, origin_handle: null }),
        state: "active",
        enabled: true,
        ratio: String(row.ratio),
        target_share: String(row.ratio),
        media_count: row.media_count,
        indexed: null,
      })),
      destinations: [{
        account_id: ACCOUNT, handle, display_name, state: "ready", tone: "active", remedy: null,
        partial_coverage: false, candidates: CANDIDATES, eligible: VERIFIED, leading_exclusion: null, sources: [],
        possible_match: post,
      }],
      guidance: { active: 1, ready: 1, intentional: null, incomplete: [] },
    },
    "workspace/library": query.has("usable_on") ? forOneAccount : {
      ...libraryPage,
      items: sample.queue.map((story, n) => ({
        ...file, id: uuid(10 + n), file_name: story.file_name, media_kind: story.media_kind, category: story.category,
      })),
    } satisfies LibraryPage,
    "workspace/library/options": {
      sources: sample.sources.sources.map(({ id, folder_name }) => ({
        id, label: folder_name ?? "", provider: "gdrive" as const, status: "connected" as const,
      })),
      categories: sample.mix.rows.map((row) => row.name),
      sources_truncated: false, categories_truncated: false,
    } satisfies LibraryOptions,
    "workspace/upcoming": {
      from: query.get("from") ?? "", to: query.get("to") ?? "",
      planned: [], planned_truncated: false, repeating: [], repeating_truncated: false,
      // One a day from tomorrow on, so the week of any day ahead has some.
      predicted: [1, 2, 3, 4, 5, 6, 7].map((days) => {
        const day = new Date(now.getTime() + days * 86_400_000).toISOString().slice(0, 10);
        return {
          kind: "predicted" as const, schedule_slot_at: `${day}T09:00:00Z`, day, tz: SAMPLE_TZ,
          ig_account_id: ACCOUNT, account_handle: handle, account_display_name: display_name,
        };
      }),
      predicted_truncated: false,
    } satisfies UpcomingResponse,
    "workspace/drive": { drive: { status: "active", connected_at: created } } satisfies DriveStatusResponse,
    // The same three on every level, so a folder can be opened.
    "workspace/drive/folders": {
      parent: query.get("parent") ?? "root",
      folders: [LONG_FOLDER, LONG_WORD, "Events"].map((name, n) => ({ id: `folder-${n}`, name })),
      truncated: false,
    },
  };
}

/** Started once before all pictures. What it returns stops it after them, and
 *  turns the run red if a page asked for something it has no answer for. */
export default async function start() {
  const missed = new Set<string>();
  const server = createServer((request, response) => {
    const { pathname, searchParams } = new URL(request.url ?? "/", "http://localhost");
    const resource = pathname.replace("/api/v1/", "").replace(`workspaces/${WORKSPACE}`, "workspace");
    const pictured = PICTURED.findIndex((id) => resource === `workspace/media/${id}/thumbnail`);
    if (pictured >= 0) {
      response.writeHead(200, { "Content-Type": "image/webp" }).end(readFileSync(`public/examples/${photos[pictured]}`));
      return;
    }
    const answer = answers(searchParams)[resource];
    if (!answer) missed.add(pathname);
    response.writeHead(answer ? 200 : 404, { "Content-Type": "application/json" });
    response.end(JSON.stringify(answer ?? { detail: "not_found" }));
  });
  await new Promise<void>((resolve) => server.listen(8000, "localhost", resolve));
  return () => {
    server.closeAllConnections();
    server.close();
    if (missed.size) throw new Error(`The invented API has no answer for ${[...missed].join(", ")}`);
  };
}

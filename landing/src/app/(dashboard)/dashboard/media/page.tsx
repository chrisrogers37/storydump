import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import { LibraryHeader } from "@/components/dashboard/page-headers";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { requireWorkspacePage } from "@/lib/page-guards";
import { workspaceFetch } from "@/lib/workspaces";
import { libraryParams, libraryRead, readLibraryQuery } from "@/lib/library-query";
import { readAccountCheck, readUsableAnswers } from "@/lib/library-eligibility";
import { readScheduleTargets } from "@/lib/library-schedule";
import type { AccountsResponse, LibraryOptions, LibraryPage } from "@/lib/dashboard-payloads";
import { LibraryView } from "@/components/dashboard/media/library-view";

// Partial or unreadable picker metadata cannot establish that a source is Off.
function validOptions(data: LibraryOptions | null): boolean {
  return !!data && typeof data.sources_truncated === "boolean" &&
    typeof data.categories_truncated === "boolean" &&
    Array.isArray(data.categories) && data.categories.every((value) => typeof value === "string") &&
    Array.isArray(data.sources) && data.sources.every((source) =>
      source && typeof source.id === "string" && source.id.length > 0 &&
      typeof source.label === "string" &&
      (source.provider === "gdrive" || source.provider === "instagram_past_posts") &&
      ["connected", "off", "unavailable", "unknown"].includes(source.status),
    );
}

export default async function MediaLibraryPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { workspaceId, context } = await requireWorkspacePage();
  if (!isSelectedWorkspace((await headers()).get("cookie") ?? "", workspaceId)) redirect("/workspaces");
  const query = readLibraryQuery(await searchParams);
  const { account, show } = query.filters;
  const limit = AbortSignal.timeout(1500);
  const [read, options, accounts] = await Promise.all([
    query.error ? null : workspaceFetch<LibraryPage>(
      libraryRead(query), workspaceId,
      { signal: limit, errorDetails: ["invalid_library_cursor", "library_read_timeout"] },
    ),
    // Picker suggestions are optional. Leave most of the page budget for matches
    // and keep exact category entry available if this smaller read stalls.
    workspaceFetch<LibraryOptions>("library/options", workspaceId, { signal: AbortSignal.timeout(350) }),
    workspaceFetch<AccountsResponse>("accounts", workspaceId, { signal: AbortSignal.timeout(350) }),
  ]);
  const usable = show && read?.ok ? readUsableAnswers(read.data) : null;
  // Never list an item the account was not checked for as one it can use.
  const page = show && read?.ok && !usable ? { ok: false as const, status: 502, error: "unchecked_items" }
    // This page's own limit is the same news as the API's.
    : read && !read.ok && limit.aborted ? { ...read, error: "library_read_timeout" }
    : read;
  const items = page?.ok ? page.data.items : [];
  // Not awaited: the results draw at once and the answers fill in as they come.
  const check = account && !show && items.length
    ? workspaceFetch(
        `library/eligibility?${new URLSearchParams([["account", account], ...items.map(({ id }) => ["item", id])])}`,
        workspaceId, { signal: AbortSignal.timeout(1500) },
      ).then(readAccountCheck)
    : null;
  const cutoff = query.cursor ?? (page?.ok ? page.data.first : undefined);
  return (
    <WorkspacePageScope scope={context}>
      <div className="space-y-6">
        <LibraryHeader />
        <LibraryView
          key={`${workspaceId}${libraryParams(query.filters, cutoff)}`}
          workspaceId={workspaceId}
          query={query}
          page={page}
          options={options.ok && validOptions(options.data) ? options.data : null}
          accounts={readScheduleTargets({ accounts: accounts.ok && accounts.data?.accounts, workspaceTz: null })?.accounts ?? null}
          check={check}
          usable={usable}
        />
      </div>
    </WorkspacePageScope>
  );
}

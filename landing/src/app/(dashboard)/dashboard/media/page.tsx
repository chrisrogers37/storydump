import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import { LibraryHeader } from "@/components/dashboard/page-headers";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { requireWorkspacePage } from "@/lib/page-guards";
import { workspaceFetch } from "@/lib/workspaces";
import { libraryParams, readLibraryQuery } from "@/lib/library-query";
import type { LibraryOptions, LibraryPage } from "@/lib/dashboard-payloads";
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
  const [page, options] = await Promise.all([
    query.error ? null : workspaceFetch<LibraryPage>(
      `library${libraryParams(query.filters, query.cursor)}`, workspaceId,
      { signal: AbortSignal.timeout(1500), errorDetails: ["invalid_library_cursor"] },
    ),
    // Picker suggestions are optional. Leave most of the page budget for matches
    // and keep exact category entry available if this smaller read stalls.
    workspaceFetch<LibraryOptions>("library/options", workspaceId, { signal: AbortSignal.timeout(350) }),
  ]);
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
        />
      </div>
    </WorkspacePageScope>
  );
}

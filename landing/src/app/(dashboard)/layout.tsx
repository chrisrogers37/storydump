import { requireWorkspacePage } from "@/lib/page-guards";
import type { WorkspaceConfig } from "@/lib/dashboard-payloads";
import { workspaceEditorKey } from "@/lib/workspace-context";
import { restoreDeadline } from "@/lib/workspace-deletion";
import { workspaceFetch } from "@/lib/workspaces";
import { LibraryHistory } from "@/components/dashboard/media/library-history";
import { MobileNavigation, Sidebar } from "@/components/dashboard/sidebar";
import { ScopedDashboardHeader, WorkspaceContextBoundary } from "@/components/dashboard/workspace-context-boundary";
import { noindexMetadata } from "@/lib/seo";

export const metadata = {
  title: "Dashboard",
  ...noindexMetadata,
};

export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const { session, workspaceId, context } = await requireWorkspacePage();

  // Layout and page segments can render in parallel. Scoped pages repeat
  // this request-cached check and report their own scope to the shell.

  // Only a workspace being deleted has a deadline. Its notice stands without one too.
  const config = context.state === "offboarding"
    ? await workspaceFetch<WorkspaceConfig>("", workspaceId) : null;

  // `relative` is load-bearing: without it, an absolutely positioned
  // descendant (the native <select> Radix renders for a Select in a <form>,
  // `sr-only` text) has no positioned ancestor, sits outside <main>'s clip,
  // and the window scrolls past the frame
  // (main-containing-block-contract.test.ts).

  return (
    <WorkspaceContextBoundary
      key={workspaceEditorKey(context)}
      scope={context}
      restoreDeadline={config?.ok ? restoreDeadline(config.data) : null}
    >
      <div className="surface-app flex h-dvh">
        <LibraryHistory />
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <ScopedDashboardHeader user={session} />
          <main className="relative flex-1 overflow-y-auto p-4 sm:p-6 lg:px-9 lg:py-8">{children}</main>
          <MobileNavigation />
        </div>
      </div>
    </WorkspaceContextBoundary>
  );
}

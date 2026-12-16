import { requireWorkspacePage } from "@/lib/page-guards";
import { workspaceEditorKey } from "@/lib/workspace-context";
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
  const { session, context } = await requireWorkspacePage();

  // Layout and page segments can render in parallel. Scoped pages repeat
  // this request-cached check and report their own scope to the shell.

  // `relative` is load-bearing: without it, an absolutely positioned
  // descendant (the native <select> Radix renders for a Select in a <form>,
  // `sr-only` text) has no positioned ancestor, sits outside <main>'s clip,
  // and the window scrolls past the frame
  // (main-containing-block-contract.test.ts).

  return (
    <WorkspaceContextBoundary key={workspaceEditorKey(context)} scope={context}>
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

import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { PageHeader } from "@/design/page-header";
import { requireWorkspacePage } from "@/lib/page-guards";
import { StoryReviewPanel } from "./story-review";

export default async function StoryReviewPage() {
  const { context } = await requireWorkspacePage();
  return (
    <WorkspacePageScope scope={context}>
      <div className="max-w-2xl space-y-6 [overflow-wrap:anywhere]">
        <PageHeader title="Story review" description={<>Workspace · <strong>{context.name}</strong></>} />
        <StoryReviewPanel context={context} />
      </div>
    </WorkspacePageScope>
  );
}

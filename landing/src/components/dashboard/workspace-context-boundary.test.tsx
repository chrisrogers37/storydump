import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { WorkspaceContext } from "@/lib/workspace-context";

// Make a client-router link distinguishable from a document navigation.
vi.mock("next/link", () => ({ default: () => <span data-next-link /> }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

import { WorkspaceContextBoundary, WorkspacePageScope } from "./workspace-context-boundary";

const shell: WorkspaceContext = {
  userId: "creator", workspaceId: "a", name: "Sample A", role: "owner", state: "active",
};

const render = (scope: WorkspaceContext) => renderToStaticMarkup(
  <WorkspaceContextBoundary scope={shell}>
    <WorkspacePageScope scope={scope}><button type="button">Fixture edit</button></WorkspacePageScope>
  </WorkspaceContextBoundary>,
);

describe("dashboard shell and page scope", () => {
  it("renders the workspace name and role with content from the matching snapshot", () => {
    const tree = render({ ...shell });
    expect(tree).toContain("Sample A · Owner");
    expect(tree).toContain("Fixture edit");
  });

  it.each([
    { workspaceId: "b", name: "Sample B" },
    { role: "member" as const },
    { userId: "other" },
    { state: "offboarding" as const },
  ])("withholds the editor on a scope mismatch %#", (changed) => {
    const tree = render({ ...shell, ...changed });
    expect(tree).toContain("Your workspace or role changed");
    expect(tree).toContain('<a href="/workspaces"');
    expect(tree).not.toContain("Fixture edit");
    expect(tree).not.toContain("Sample B");
    expect(tree).not.toContain("being deleted");
  });
});

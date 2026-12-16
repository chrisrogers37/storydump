import { redirect } from "next/navigation";
import { Plus } from "lucide-react";
import { resolveEntrySession } from "@/lib/entry-session";
import { listMyInvitations } from "@/lib/workspaces";
import { verifiedMemberships } from "@/lib/workspace-context";
import { WorkspaceList } from "@/components/workspace/workspace-list";
import { InvitationsForYou } from "@/components/workspace/invitations-for-you";
import { CreateWorkspaceForm } from "@/components/workspace/create-workspace-form";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { noindexMetadata } from "@/lib/seo";
import { PageHeader } from "@/design/page-header";
import { Screen } from "@/design/screen";

export const metadata = {
  title: "Workspaces",
  ...noindexMetadata,
};

/**
 * Every workspace this user belongs to.
 *
 * ── Create is at the bottom, not the top ───────────────────────────────────
 *
 * A user reaching this page with workspaces is here to switch, which is the
 * common case by a wide margin; creating another is rare. Putting the form
 * above the list would push the thing they came for below the fold on a phone
 * and make the rare act the first thing they read.
 *
 * A user with NO workspaces never sees this page at all — /welcome owns that
 * state and is a better version of it, so there is no empty state to design.
 */
export default async function WorkspacesPage({ searchParams }: {
  searchParams: Promise<{ context?: string | string[] }>;
}) {
  // Asked beside the session rather than after it: it needs only the cookie,
  // and it never rejects, so a redirect below wastes one call and no more.
  const invitationsRead = listMyInvitations();
  const entry = await resolveEntrySession();
  if (entry.kind === "signed_out") redirect("/login");
  if (entry.kind === "unavailable") {
    return (
      <Screen width="md" align="top">
        <RouterUnavailable what="Your account" detail="Storydump is restarting or briefly unreachable — nothing was lost. Try again in a moment." retryHref="/workspaces" />
      </Screen>
    );
  }
  const session = entry.session;

  const workspaces = verifiedMemberships(session.workspaces);

  if (!workspaces) {
    return (
      <Screen width="md" align="top">
        <RouterUnavailable
          what="Your workspace list"
          detail="We couldn’t verify which workspaces you can access. Try again in a moment."
          retryHref="/workspaces"
        />
      </Screen>
    );
  }

  const recovery = (await searchParams).context;
  if (workspaces.length === 0 && recovery !== "lost" && !session.activeWorkspaceId) redirect("/welcome");

  // An invitation to another workspace, for someone who signed in without the
  // link (invitee invitation functions). Shown above the list: it is the one thing here that is new.
  const invitations = await invitationsRead;

  return (
    <Screen width="md" align="top">
      <PageHeader
        title="Workspaces"
        description="Each workspace has its own media, schedule and connected accounts."
      />

      <InvitationsForYou mine={invitations} email={session.email ?? null} needsVerification={session.emailNeedsVerification} />

      {(recovery === "lost" || recovery === "choose" || recovery === "unavailable") && (
        <p role="status" className="text-sm text-muted-foreground">
          {recovery === "lost" ? "The previous workspace is no longer available. " : ""}
          Choose where to continue. If you followed a saved link, reopen it after choosing.
        </p>
      )}
      {workspaces.length > 0 ? (
        <WorkspaceList workspaces={workspaces} activeId={session.activeWorkspaceId} userId={session.userId} />
      ) : (
        <p className="text-sm text-muted-foreground">You don’t currently have access to any workspaces.</p>
      )}

      {/* Deliberately NOT a card. Given the same border, radius and background
          as the list above it, this reads as a third workspace whose name
          has not loaded — or as an empty text field. Both are worse than
          plain text: the control has to be legible as an action, and the
          cheapest way to make it one is to stop it looking like the data. */}
      <details className="group">
        <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground">
          <Plus className="h-4 w-4 transition-transform group-open:rotate-45" aria-hidden />
          New workspace
        </summary>
        <div className="pt-4">
          <CreateWorkspaceForm />
        </div>
      </details>
    </Screen>
  );
}

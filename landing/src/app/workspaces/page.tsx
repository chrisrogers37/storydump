import { redirect } from "next/navigation";
import { resolveEntrySession } from "@/lib/entry-session";
import { listMyInvitations } from "@/lib/workspaces";
import { verifiedMemberships } from "@/lib/workspace-context";
import { WorkspaceList } from "@/components/workspace/workspace-list";
import { InvitationsForYou } from "@/components/workspace/invitations-for-you";
import { NewWorkspace } from "@/components/workspace/new-workspace";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { HostedOwnerConnections } from "@/components/dashboard/settings/owner-connections";
import { OwnerConnectionRestart } from "@/components/dashboard/settings/owner-connections-restart";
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
 * With no workspace at all, /welcome is the page. Only someone who has just lost
 * their last one stays here, reads that, and finds the form open.
 */
export default async function WorkspacesPage({ searchParams }: {
  searchParams: Promise<{ context?: string | string[] }>;
}) {
  // Asked beside the session rather than after it: it needs only the cookie,
  // and it never rejects, so a redirect below wastes one call and no more.
  const recovery = (await searchParams).context;
  const invitationsRead = recovery === "connections" ? null : listMyInvitations();
  const entry = await resolveEntrySession();
  if (entry.kind === "signed_out") redirect("/login");
  if (entry.kind === "unavailable") {
    return (
      <Screen width="md" align="top">
        <OwnerConnectionRestart />
        <RouterUnavailable what="Your account" detail="Storydump is restarting or briefly unreachable — nothing was lost. Try again in a moment." retryHref="/workspaces" />
      </Screen>
    );
  }
  const session = entry.session;

  // A personal stop needs a live session even after the last workspace is
  // gone. Never gate it on a successful workspace or invitation read.
  if (!invitationsRead) {
    return (
      <Screen width="md" align="top">
        <PageHeader title="Your account" />
        <OwnerConnectionRestart />
        <HostedOwnerConnections userId={session.userId} />
        <a className="text-sm underline" href="/workspaces">Back to workspaces</a>
      </Screen>
    );
  }
  const workspaces = verifiedMemberships(session.workspaces);

  if (!workspaces) {
    return (
      <Screen width="md" align="top">
        <OwnerConnectionRestart />
        <RouterUnavailable
          what="Your workspace list"
          detail="We couldn’t verify which workspaces you can access. Try again in a moment."
          retryHref="/workspaces"
        />
      </Screen>
    );
  }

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

      <OwnerConnectionRestart />
      {(recovery === "lost" || !workspaces.length) &&
        <HostedOwnerConnections userId={session.userId} />}
      <InvitationsForYou mine={invitations} email={session.email ?? null} needsVerification={session.emailNeedsVerification} />

      {workspaces.length > 0 ? (
        <>
          <p role={recovery === "lost" ? "status" : undefined} className="text-sm text-muted-foreground">
            {recovery === "lost" ? "The previous workspace is no longer available. " : ""}
            Choose where to continue. If you followed a saved link, reopen it after choosing.
          </p>
          <WorkspaceList workspaces={workspaces} activeId={session.activeWorkspaceId} userId={session.userId} />
        </>
      ) : (
        <p role="status" className="text-sm text-muted-foreground">
          You no longer have a workspace here. Create one, or ask for a new invitation.
        </p>
      )}

      <NewWorkspace hasNone={workspaces.length === 0} />
    </Screen>
  );
}

import { redirect } from "next/navigation";
import { resolveEntrySession } from "@/lib/entry-session";
import { listMyInvitations } from "@/lib/workspaces";
import { verifiedMemberships } from "@/lib/workspace-context";
import { CreateWorkspaceForm } from "@/components/workspace/create-workspace-form";
import { InvitationsForYou } from "@/components/workspace/invitations-for-you";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { HostedOwnerConnections } from "@/components/dashboard/settings/owner-connections";
import { OwnerConnectionRestart } from "@/components/dashboard/settings/owner-connections-restart";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { noindexMetadata } from "@/lib/seo";
import { Card } from "@/components/ui/card";
import { PageHeader } from "@/design/page-header";
import { Screen } from "@/design/screen";

export const metadata = {
  title: "Welcome",
  ...noindexMetadata,
};

export default async function WelcomePage() {
  const entry = await resolveEntrySession();
  if (entry.kind === "signed_out") redirect("/login");
  if (entry.kind === "unavailable") {
    // Not "signed out": the cookie is fine, the API could not be asked (a
    // deploy in progress, most often). Sending someone to /login here is a
    // bounce that looks like a broken sign-in.
    return (
      <Screen width="md">
        <OwnerConnectionRestart />
        <RouterUnavailable
          what="Your account"
          detail="Storydump is restarting or briefly unreachable — nothing was lost. Try again in a moment."
          retryHref="/welcome"
        />
      </Screen>
    );
  }
  const session = entry.session;

  // Signed in on the way to an invitation: the middleware has already sent
  // them on to its link, spending the cookie that carried it.

  const workspaces = verifiedMemberships(session.workspaces);
  if (!workspaces) redirect("/workspaces?context=unavailable");

  // Middleware also sends saved dashboard links without a selection here.
  // A returning user must choose before reopening the original link.
  if (workspaces.length > 0) {
    redirect("/workspaces?context=choose");
  }

  // Invited, but signed in from the front door rather than the link: say an
  // invitation is waiting before offering a workspace of their own (invitee invitation functions).
  // Without a current mailbox proof the panel shows only the verify link.
  const invitations = session.emailNeedsVerification ? null : await listMyInvitations();

  const name = session.displayName?.trim();
  const leadWithInvitation = session.emailNeedsVerification ||
    invitations === null || invitations.invitations.length > 0;

  return (
    <Screen width="md" className="space-y-8">
      <PageHeader
        size="lg"
        title={name
          ? <span className="wrap-anywhere">Welcome, {name}{name.endsWith(".") ? "" : "."}</span>
          : "Welcome."}
        description={leadWithInvitation
          ? "Here to join a team? Use your invitation to open their workspace."
          : "Create a workspace to connect Instagram, choose sources, and review waiting Stories in Queue."}
      />

      <OwnerConnectionRestart />
      <InvitationsForYou mine={invitations} email={session.email ?? null} needsVerification={session.emailNeedsVerification} />

      {leadWithInvitation ? (
        <Card className="p-6">
          <details className="space-y-3">
            <summary className="cursor-pointer font-medium">Create your own workspace</summary>
            <CreateWorkspaceForm />
          </details>
        </Card>
      ) : (
        <Card className="space-y-3 p-6">
          <h2 className="font-medium">Create your own workspace</h2>
          <CreateWorkspaceForm autoFocus />
        </Card>
      )}

      <HostedOwnerConnections userId={session.userId} />
      <SignOutButton className="inline-block text-sm text-muted-foreground transition-colors hover:text-foreground" />
    </Screen>
  );
}

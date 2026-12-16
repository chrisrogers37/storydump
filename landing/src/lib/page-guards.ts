import { notFound, redirect } from "next/navigation";
import { resolveEntrySession } from "./entry-session";
import type { SessionUser } from "./session";
import { resolveWorkspaceContext, type WorkspaceContext } from "./workspace-context";

/**
 * Every dashboard page's first four lines, and why they exist at all.
 *
 * Middleware already required a selected workspace to reach any route under
 * `/dashboard`. This is repeated because a page is reachable in tests and in
 * a direct render without it, and `activeWorkspaceId!` would be a non-null
 * assertion on a value that is legitimately null for every brand-new user.
 *
 * `getSession` is `cache()`d, so calling it here costs no extra JWT
 * resolution when the layout and page both call it. Each scoped page checks
 * an exact membership from that request before reading workspace data.
 */
export async function requireWorkspacePage(): Promise<{
  session: SessionUser;
  workspaceId: string;
  context: WorkspaceContext;
}> {
  const entry = await resolveEntrySession();
  if (entry.kind === "signed_out") redirect("/login");
  if (entry.kind === "unavailable") redirect("/workspaces?context=unavailable");

  const { session } = entry;
  const selection = resolveWorkspaceContext(session);
  switch (selection.kind) {
    case "choose":
      redirect(selection.empty ? "/welcome" : "/workspaces?context=choose");
    case "lost":
      redirect("/workspaces?context=lost");
    case "unavailable":
      redirect("/workspaces?context=unavailable");
    case "ready":
      return { session, workspaceId: selection.context.workspaceId, context: selection.context };
  }
}

/**
 * The owner area's one gate (#1723): the operator's session, or the
 * site's ordinary 404 for anyone else, a session the API could not resolve
 * included. Never a redirect to /login: sign-in lands on /welcome, so it
 * would not bring the owner back, and it would tell a stranger the area
 * exists.
 *
 * The layout calls it, and so does any page that acts before the API is
 * asked. Next renders a page in parallel with its layout, so a page cannot
 * lean on the layout's 404: `/ops`'s redirect, run beside it, would put its
 * target in a stranger's 404 page. A page that reads leans on the API's answer
 * instead (`require_ops`).
 */
export async function requireOpsPage(): Promise<SessionUser> {
  const entry = await resolveEntrySession();
  if (entry.kind !== "session" || !entry.session.isOps) notFound();
  return entry.session;
}

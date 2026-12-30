import { invitationForLinkFrom, invitationsForYouFrom, type Invited, type MyInvitations } from "./invitations";
import { getSessionToken } from "./session";
import { targetFetch, type TargetResult } from "./target-api";

export type Workspace = {
  id: string;
  name: string;
  role: "owner" | "admin" | "member";
  state: "active" | "suspended" | "offboarding";
};

/**
 * The invitations addressed to this user that they could still accept
 * (`GET /api/v1/me/invitations`, `fn_invitations_for_invitee`), for /welcome and /workspaces, or null
 * when they could not be read: "we couldn't check" and "there are none" are
 * different screens.
 */
export async function listMyInvitations(): Promise<MyInvitations | null> {
  const token = await getSessionToken();
  if (!token) return null;
  const result = await targetFetch<unknown>("/me/invitations", token);
  return result.ok ? invitationsForYouFrom(result.data) : null;
}

/**
 * What the invitation behind a join link says of itself, when it is addressed
 * to this user and they could still accept it (`GET /api/v1/invitations/{token}`).
 * Null for any other link or user, and for a read that fails or takes over
 * three seconds: Accept needs none of it.
 */
export async function invitationForLink(link: string): Promise<Invited | null> {
  const token = await getSessionToken();
  if (!token || link.length > 256) return null;
  const result = await targetFetch<unknown>(`/invitations/${encodeURIComponent(link)}`, token, {
    signal: AbortSignal.timeout(3000),
  });
  return result.ok ? invitationForLinkFrom(result.data) : null;
}

/**
 * Call a workspace-scoped target route.
 *
 * It returns the result, never `null` on failure: a `null` that every caller
 * reads as `data?.field ?? <zeros>` renders an unreachable backend as a
 * dashboard of zeros — "you have posted nothing", "your library is empty",
 * stated with full confidence to someone whose library is full. That is the
 * failure direction nobody reports, because it reads as good news rather than
 * as a fault.
 *
 * So the caller must look at the result. Rendering an unavailable state is two
 * lines; it just has to be possible to tell.
 */
export async function workspaceFetch<T = unknown>(
  path: string,
  workspaceId: string,
  options?: { signal?: AbortSignal },
): Promise<TargetResult<T>> {
  const token = await getSessionToken();
  if (!token) return { ok: false, status: 401, error: "unauthenticated" };

  // An EMPTY path means the workspace itself (`GET /workspaces/{ws}`), which
  // the settings and calendar screens read for the config columns. Without
  // this the concatenation produces a trailing slash and FastAPI answers a
  // redirect rather than the row — a failure that would look like an
  // unreachable router rather than a malformed path.
  const suffix = path ? `/${path}` : "";
  const endpoint = `/workspaces/${workspaceId}${suffix}`;
  return options ? targetFetch<T>(endpoint, token, options) : targetFetch<T>(endpoint, token);
}

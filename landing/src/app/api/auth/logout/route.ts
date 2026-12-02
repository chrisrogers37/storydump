import { expiredCookie, privateHeaders } from "@/lib/browser-auth";
import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE,
  WORKSPACE_COOKIE,
  getSessionToken,
} from "@/lib/session";
import { refuseCrossSite } from "@/lib/route-guards";
import { targetFetch, type TargetResult } from "@/lib/target-api";

/** The `?signout=` notice a sign-out lands on, or null when it fully worked (see `signOut`). */
function signOutNotice(
  everywhere: boolean,
  result: TargetResult<{ revoked?: number }> | null,
): string | null {
  if (!result) return everywhere ? "stale" : null;
  // For "Sign out of all devices" the remote half IS the point: a person
  // securing a lost phone must not be told it worked when it did not.
  if (!result.ok) return everywhere ? "incomplete" : "unconfirmed";
  return everywhere && result.data.revoked === 0 ? "stale" : null;
}

/**
 * Sign out — revoke server-side, THEN clear the cookie.
 *
 * Clearing the cookie is not a logout: a copied token stays valid until it is
 * revoked. `session_tokens.revoked_at` is the column that makes sign-out mean
 * something, and this is the only place that writes it.
 *
 * `POST /auth/signout` lives on the AUTH plane rather than under /api/v1, and
 * the API's own note says why it needs no principal: "an already-dead session
 * is not an error." Naming the plane explicitly is what stops this being
 * assembled against the wrong prefix, a path that does not exist.
 *
 * The cookie is cleared even when revocation fails. The alternative — refusing
 * to sign out because the router is unreachable — leaves someone signed in at a
 * shared machine because of an outage they cannot see. The local half always
 * happens; the durable half is attempted, and when it fails the person is told
 * rather than kept signed in.
 *
 * `?everywhere=1` is "Sign out of all devices" (Settings › General): the API
 * revokes every live session of this person, this one included
 * (`POST /auth/signout?everywhere=true`). The local half is the same either
 * way: this browser's cookies go too.
 *
 * When the durable half did not happen, the browser lands on
 * `/login?signout=<why>` and the page says so (`SIGNOUT_NOTICES`):
 * `unconfirmed` — the API never confirmed this session ended, so a copy of the
 * cookie may still work; `incomplete` — the other devices could not be signed
 * out; `stale` — this browser's session was already dead, so the API could not
 * tell whose devices to sign out and revoked nothing.
 */
async function signOut(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const token = await getSessionToken();
  const everywhere = request.nextUrl.searchParams.get("everywhere") === "1";

  const result = token
    ? await targetFetch<{ revoked?: number }>(
        everywhere ? "/signout?everywhere=true" : "/signout",
        token,
        { method: "POST", plane: "auth" },
      )
    : null;
  const notice = signOutNotice(everywhere, result);

  // 303, NOT Next's default 307. A 307 keeps the method, so the browser's
  // `fetch` follows it with a POST to `/login`, a static page Vercel answers
  // with 405: the cookies are already cleared, but the button sees a failed
  // response and says "Couldn't sign out". A 303 is followed with a GET.
  const response = NextResponse.redirect(
    new URL(notice ? `/login?signout=${notice}` : "/login", request.url),
    303,
  );
  response.cookies.set(SESSION_COOKIE, "", expiredCookie);
  response.cookies.delete(WORKSPACE_COOKIE);
  for (const [name, value] of Object.entries(privateHeaders)) response.headers.set(name, value);
  return response;
}

// POST ONLY, DELIBERATELY. A GET here would revoke sessions for anything that
// speculatively fetches a URL — Next's `<Link>` prefetch among them, ending a
// session about a second after it is minted. Sign-out mutates
// `session_tokens.revoked_at`, so it is not safe as a GET for any caller.
export const POST = signOut;

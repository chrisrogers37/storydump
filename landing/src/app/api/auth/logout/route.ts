import { expiredCookie, privateHeaders } from "@/lib/browser-auth";
import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE,
  WORKSPACE_COOKIE,
  getSessionToken,
} from "@/lib/session";
import { refuseCrossSite } from "@/lib/route-guards";
import { targetFetch, type TargetResult } from "@/lib/target-api";

type Receipt = { signed_out?: unknown; revoked?: unknown; revoked_tokens?: unknown };

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

/** Success counts travel only on the direct, private response to the button. */
function signOutNotice(
  everywhere: boolean,
  result: TargetResult<Receipt> | null,
): string | { revoked: number; revoked_tokens: number | null } | null {
  if (!result) return everywhere ? "stale" : null;
  if (!result.ok || result.data?.signed_out !== true) {
    return everywhere ? "incomplete" : "unconfirmed";
  }
  if (!everywhere) return null;
  const { revoked, revoked_tokens } = result.data;
  // Older APIs report a stale session, but cannot confirm token revocation.
  if (revoked === 0 && (revoked_tokens === 0 || revoked_tokens === undefined)) {
    return "stale";
  }
  if (!count(revoked) || !revoked) return "incomplete";
  // The previous release confirms sessions but supplies no token count.
  if (revoked_tokens === undefined) return { revoked, revoked_tokens: null };
  if (!count(revoked_tokens)) return "incomplete";
  return { revoked, revoked_tokens };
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
 * `?everywhere=1` is "Sign out of all devices" (Account › Signed-in devices): the API
 * revokes this person's sessions, delegated reads and live personal API tokens
 * (`POST /auth/signout?everywhere=true`). The local half is the same either
 * way: this browser's cookies go too.
 *
 * When the durable half did not happen, the browser lands on
 * `/login?signout=<why>` and the page says so (`SIGNOUT_NOTICES`):
 * `unconfirmed` — the API never confirmed this session ended, so a copy of the
 * cookie may still work; `incomplete` — withdrawal was not confirmed;
 * `stale` — this browser's session was already dead, so the API could not
 * tell whose devices to sign out and revoked nothing.
 */
async function signOut(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const token = await getSessionToken();
  const everywhere = request.nextUrl.searchParams.get("everywhere") === "1";

  const result = token
    ? await targetFetch<Receipt>(
        everywhere ? "/signout?everywhere=true" : "/signout",
        token,
        { method: "POST", plane: "auth", expectedStatus: 200 },
      )
    : null;
  const notice = signOutNotice(everywhere, result);

  // 303, NOT Next's default 307. A 307 keeps the method, so the browser's
  // `fetch` follows it with a POST to `/login`, a static page Vercel answers
  // with 405: the cookies are already cleared, but the button sees a failed
  // response and says "Couldn't sign out". A 303 is followed with a GET.
  const counts = typeof notice === "object" && notice !== null;
  const reason = counts ? "incomplete" : notice;
  const response = counts && request.headers.get("accept") === "application/json"
    ? NextResponse.json(notice, { headers: privateHeaders })
    : NextResponse.redirect(
        new URL(reason ? `/login?signout=${reason}` : "/login", request.url),
        { status: 303, headers: privateHeaders },
      );
  response.cookies.set(SESSION_COOKIE, "", expiredCookie);
  response.cookies.delete(WORKSPACE_COOKIE);
  return response;
}

// POST ONLY, DELIBERATELY. A GET here would revoke sessions for anything that
// speculatively fetches a URL — Next's `<Link>` prefetch among them, ending a
// session about a second after it is minted. Sign-out mutates
// `session_tokens.revoked_at`, so it is not safe as a GET for any caller.
export const POST = signOut;

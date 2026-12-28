/**
 * The copy for `/auth/error`, split from the page so the VOCABULARY is
 * testable without a DOM or a React renderer.
 *
 * The page renders; this decides. Kept together, the only way to check that
 * a Drive failure never says "sign in" would be to read it.
 */

/**
 * THREE LEGS REACH THIS PAGE, and they are not interchangeable.
 *
 * `auth.py` sends `flow=drive` on a Drive-connect failure and nothing on
 * sign-in — and its own docstring says why: "the page is sign-in-shaped by
 * default and needs to know which leg it renders for." This page reads it.
 *
 * A page that ignored it would make a false statement about the reader's
 * session at the moment they are trying to work out what went wrong: a
 * declined Drive grant would render "Google did not sign you in." while they
 * are still signed in, and send them to /login to fix it. Nobody who follows
 * that instruction gets their Drive folder connected, and some of them lose
 * the tab they were working in.
 *
 * Every reason the Drive leg sends has its own entry, `grant_incomplete`
 * included, so none falls to the generic copy.
 */
import { PROVIDER_SETTINGS } from "@/lib/provider-settings";

export type Flow = "signin" | "drive" | "instagram";

/** Reasons either leg can send. */
export type SharedReason =
  | "rate_limited"
  | "denied"
  | "missing_params"
  | "state_refused"
  | "exchange_failed";

/** Sign-in only: no Drive grant can collide an identity. */
export type SigninReason = SharedReason | "identity_collision" | "mailbox_unavailable" | "unavailable";

/** Drive only: `google_drive_oauth.REDIRECT_REASON` maps
 *  `no_refresh_token` and `scope_not_granted` onto it. */
export type DriveReason = SharedReason | "grant_incomplete" | "workspace_closing" | "unavailable";

/** Instagram-specific permission, destination and history outcomes. */
export type InstagramReason =
  | SharedReason
  | "already_connected"
  | "wrong_account"
  | "destination_gone"
  | "workspace_closing"
  | "permissions_unconfirmed"
  | "history_setup_failed"
  | "unavailable";

export type Content = {
  heading: string;
  body: string;
  /** One more line, under `body`. */
  note?: string;
  /** The sign-in entry or the provider’s read-only Settings view. */
  href: string;
  primary: string;
  /** Rendered only where a person genuinely cannot self-serve. */
  secondary?: string;
};

/**
 * A sign-in started from `/login` goes without a claim link (`auth.py`,
 * `google_signin`), so a reason that sends people there says to open it again.
 * `rate_limited` and `mailbox_unavailable` say so in their own words, and
 * `identity_collision` sends them to the account that has the address instead.
 */
const REOPEN = "Followed a link in an email? Open it again.";

/**
 * Sign-in copy. Keyed on the union, so adding a reason to `SigninReason`
 * fails `tsc` until copy exists rather than falling silently to `generic`.
 */
export const SIGNIN: Record<SigninReason | "generic", Content> = {
  rate_limited: {
    heading: "Too many sign-in attempts.",
    body: "Wait a minute before signing in again. If you followed an invitation or admission link, reopen it then.",
    href: "/login",
    primary: "Back to sign-in",
  },
  denied: {
    // Says what came back, not what someone did: Google also refuses by itself,
    // and this page cannot tell which it was (`DRIVE.denied`).
    heading: "Google did not sign you in.",
    body: "That happens if you cancelled, and also when Google refuses the request. Nothing was created and nothing was shared.",
    note: REOPEN,
    href: "/login",
    primary: "Try again",
  },
  missing_params: {
    heading: "That sign-in link was incomplete.",
    body: "It looks like the address was cut short somewhere. Start again from the sign-in page.",
    note: REOPEN,
    href: "/login",
    primary: "Back to sign-in",
  },
  state_refused: {
    heading: "That sign-in attempt has expired.",
    body: "A sign-in has to finish in one go, from the browser that started it. Start again and it should work.",
    note: REOPEN,
    href: "/login",
    primary: "Start again",
  },
  exchange_failed: {
    heading: "We could not finish signing you in.",
    body: "Google accepted you but the last step did not complete. This one is on us — try again in a moment.",
    note: REOPEN,
    href: "/login",
    primary: "Try again",
  },
  mailbox_unavailable: {
    heading: "We couldn’t send your verification code.",
    body: "Try again later using the invitation or sign-up link you started with.",
    href: "/login",
    primary: "Back to sign-in",
  },
  identity_collision: {
    // Says WHY, not just what. The reason is a real property of the account
    // model — the API never merges two identities onto one email — and a
    // person who is told "already in use" without that will keep retrying.
    heading: "That email already belongs to another account.",
    body: "Accounts are never merged, so this address cannot be added to a second one. Sign in with the account that already uses it.",
    href: "/login",
    primary: "Sign in with that account",
    secondary: "Contact us if you think this is wrong",
  },
  unavailable: {
    // The site got no usable answer from the API, before Google or after it. The
    // account may exist by then, so this never says that nothing was created.
    heading: "We could not sign you in.",
    body: "Storydump isn’t available right now. Wait a moment, then start again.",
    note: REOPEN,
    href: "/login",
    primary: "Start again",
    secondary: "Contact us if this keeps happening",
  },
  generic: {
    heading: "We could not sign you in.",
    body: "Something went wrong on the way back from Google. Start again from the sign-in page.",
    note: REOPEN,
    href: "/login",
    primary: "Back to sign-in",
    secondary: "Contact us if this keeps happening",
  },
};

/**
 * Drive-connect copy. Same reasons where they are shared, different sentences
 * — because the reader is SIGNED IN and was connecting a folder.
 *
 * Three properties every entry here holds:
 * it never says "sign in" or "session"; it never claims the account is
 * affected; and `href` returns to Settings, where they were, not to /login.
 */
const driveStatus = { href: PROVIDER_SETTINGS.drive.inspectHref, primary: "Check Google Drive status" };
const instagramStatus = { href: PROVIDER_SETTINGS.instagram.inspectHref, primary: "Check Instagram status" };

export const DRIVE: Record<DriveReason | "generic", Content> = {
  rate_limited: {
    heading: "Too many connection attempts.",
    body: "Wait a minute, then reconnect Google Drive from settings.",
    ...driveStatus,
  },
  denied: {
    // Describes the OBSERVABLE, not the cause. `denied` is reached when the
    // person declined AND when Google refused (#1116), and this page
    // cannot tell which — so it says what came back rather than what someone
    // did. "You closed the Google window or declined access" would be the same
    // collapse one leg over.
    heading: "Google Drive was not connected.",
    body: "Google came back without granting access. That happens if the request was declined, and it can also happen when Google refuses it. This return did not change the saved connection.",
    ...driveStatus,
  },
  missing_params: {
    heading: "That Drive connection link was incomplete.",
    body: "The address was cut short on the way back from Google. Check the saved connection in the workspace where you started.",
    ...driveStatus,
  },
  state_refused: {
    heading: "That Drive connection attempt has expired.",
    body: "A connection has to finish in the browser that started it. Check the saved connection in that workspace.",
    ...driveStatus,
  },
  exchange_failed: {
    heading: "We could not finish connecting Drive.",
    body: "Google accepted the request but the last step did not complete. Nothing was connected. This one is on us — try again in a moment.",
    ...driveStatus,
  },
  workspace_closing: {
    heading: "This workspace is inactive.",
    body: "Storydump didn’t save this Google Drive connection. Ask the workspace owner to check the workspace status before trying again.",
    ...driveStatus,
  },
  grant_incomplete: {
    // Says WHY, because the remedy depends on it: this is the one Drive
    // failure a person can fix by doing something DIFFERENT rather than by
    // repeating themselves. Retrying identically reproduces it.
    heading: "Google Drive returned an incomplete grant.",
    body: "Google returned a grant that leaves out either offline access or the Drive permission, so syncing could not be set up. Nothing was connected. Start again and accept both prompts.",
    ...driveStatus,
    secondary: "Contact us if it keeps coming back incomplete",
  },
  unavailable: {
    heading: "We couldn’t confirm the Google Drive connection result.",
    body: "The return response was unavailable. Check the saved Google Drive status in the workspace where you started before trying again.",
    ...driveStatus,
  },
  generic: {
    heading: "We could not connect Google Drive.",
    body: "Something went wrong on the way back from Google. Check the current Google Drive status in the workspace where you started.",
    ...driveStatus,
    secondary: "Contact us if this keeps happening",
  },
};

/**
 * Instagram-connect copy (#1220). The reader is SIGNED IN and was
 * connecting a destination from Settings; the same three properties the Drive
 * table holds — never "sign in", never a claim about the account, `href` back
 * to Settings.
 */
export const INSTAGRAM: Record<InstagramReason | "generic", Content> = {
  rate_limited: {
    heading: "Too many connection attempts.",
    body: "Wait a minute, then reconnect Instagram from settings.",
    ...instagramStatus,
  },
  denied: {
    heading: "Instagram was not connected.",
    body: "Instagram came back without granting access. That happens if the request was declined, and it can also happen when Instagram refuses it — an account that is not a Professional account, or one the app is not yet approved for. Nothing about your workspace changed.",
    ...instagramStatus,
  },
  missing_params: {
    heading: "That Instagram connection link was incomplete.",
    body: "The address was cut short on the way back from Instagram. Check Instagram accounts under Settings › Connections in the workspace where you started.",
    ...instagramStatus,
  },
  state_refused: {
    heading: "This Instagram connection attempt is no longer valid.",
    body: "Instagram may have granted access. Check the saved account under Settings › Connections first. If you still want to connect, a workspace admin can start a new attempt and finish it in the same browser.",
    ...instagramStatus,
  },
  exchange_failed: {
    heading: "We could not finish connecting Instagram.",
    body: "Storydump couldn’t complete this connection. Check the saved account in your workspace before trying again.",
    ...instagramStatus,
  },
  permissions_unconfirmed: {
    heading: "We couldn’t confirm both Instagram permissions.",
    body: "Storydump didn’t save this connection. Instagram may have granted access, and an earlier connection may no longer work. Check Instagram accounts under Settings › Connections first. If you reconnect, review both account access and content publishing permissions.",
    ...instagramStatus,
    secondary: "Contact us for help with Instagram access",
  },
  already_connected: {
    heading: "That Instagram account is already a destination here.",
    body: "This workspace already has a destination for that Instagram account. Storydump didn’t save a second connection. Check Instagram accounts under Settings › Connections. To renew or restore the existing destination, choose Connect Instagram at the top of the section. If you’re unsure, contact us before making changes.",
    ...instagramStatus,
  },
  wrong_account: {
    // Says WHY, because the remedy is "sign in to a different account", not
    // "try again": a destination is for ONE Instagram account, and the one
    // that signed in is not it.
    heading: "That is not the Instagram account this destination is for.",
    body: "Instagram authorised a different account than this destination was set up for. Nothing was connected and the destination was not changed. Switch Instagram to that account and try again — or add the account Instagram authorised as its own destination.",
    ...instagramStatus,
  },
  workspace_closing: {
    heading: "This workspace is being deleted.",
    body: "Nothing new can be connected to a workspace that is closing, so the Instagram account you authorised was not added. Nothing was connected — restore the workspace first if that was a mistake.",
    ...instagramStatus,
  },
  history_setup_failed: {
    // The callback's unit of work rolled back whole (`auth.py`): no
    // destination, credential or source from this connect landed. So it never
    // says the account was connected, though Instagram did grant access.
    heading: "Setting up your past posts failed.",
    body: "Instagram granted access, but Storydump couldn’t set up your past posts. Storydump didn’t save this connection. Check your saved account before trying again.",
    ...instagramStatus,
    secondary: "Contact us if this keeps happening",
  },
  destination_gone: {
    heading: "That destination is no longer here.",
    body: "The destination you were connecting was removed, or its workspace is being deleted, while you were at Instagram. Nothing was connected.",
    ...instagramStatus,
  },
  unavailable: {
    heading: "We couldn’t confirm the Instagram connection result.",
    body: "The return response was unavailable. Check the saved Instagram status in the workspace where you started before trying again.",
    ...instagramStatus,
  },
  generic: {
    heading: "We could not connect Instagram.",
    body: "Something went wrong on the way back from Instagram. Check Instagram accounts under Settings › Connections in the workspace where you started.",
    ...instagramStatus,
    secondary: "Contact us if this keeps happening",
  },
};

/** `auth.py` sends `flow=drive` on the Drive leg, `flow=instagram` on the
 *  Instagram connect leg, and nothing on sign-in. */
export function resolveFlow(flow: string | undefined): Flow {
  if (flow === "drive") return "drive";
  if (flow === "instagram") return "instagram";
  return "signin";
}

export function resolveContent(flow: Flow, reason: string | undefined): Content {
  const table: Record<string, Content> =
    flow === "drive" ? DRIVE : flow === "instagram" ? INSTAGRAM : SIGNIN;
  return reason && reason !== "generic" && Object.hasOwn(table, reason)
    ? table[reason]
    : table.generic;
}


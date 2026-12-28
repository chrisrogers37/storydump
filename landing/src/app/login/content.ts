import { siteConfig } from "@/config/site";

/**
 * The copy `/login` says things in, split from the page so it is testable
 * without a DOM — the `/auth/error` page's `content.ts` arrangement.
 *
 * The page is prerendered, so a refusal reaches it as `?error=<code>` and a
 * client component reads it. Only sign-up's refusals land here: every other
 * sign-in failure has its own page at `/auth/error`, which says what went
 * wrong with the attempt. These are not failed attempts — the person is
 * simply not in yet — so they belong next to the button and the waitlist.
 */

/** The home page's waitlist form. A plain link: /login sends no analytics event. */
export const WAITLIST_HREF = "/#waitlist";

/** A text with one link in it: `lead`, then `link` (to `href`), then `tail`. `\n` starts a new line. */
export type Linked = { lead: string; link: string; href: string; tail: string };

/** For someone who has an account and chose another of their Google accounts. */
export const SIGNED_UP = "Already signed up? Use the Google account you signed up with.";

/** The last way on, where nothing before it helped. */
export const STUCK: Linked = {
  lead: "Still stuck? ",
  link: "Contact us",
  href: `mailto:${siteConfig.contact.email}`,
  tail: ".",
};

/**
 * `auth.py` sends `error=not_admitted` when a NEW Google account's email was
 * neither admitted by the owner nor invited to a workspace (`fn_signup_admitted`),
 * and `error=claim_refused` when such an account came through a claim link
 * from an admission's email that cannot be used: expired, used already, replaced by a
 * newer email, or its spot taken (signup admission functions). The admitted address
 * signs up without its link until someone uses that link. Nothing was created either way,
 * and an existing account sees neither.
 */
export const LOGIN_ERRORS = {
  not_admitted: {
    lead: `${siteConfig.name} is invite-only while in beta. `,
    link: "Join the waitlist",
    href: WAITLIST_HREF,
    tail:
      ` and we’ll email you when your spot is ready.\n${SIGNED_UP}\nInvited by a teammate? Sign in with the Google account your invite went to.`,
  },
  claim_refused: {
    ...STUCK,
    lead:
      `That link didn’t work. It may have expired, been used, or been replaced by a newer email.\n${SIGNED_UP}\nNot yet? Sign in with Google as the address we emailed. That works without the link, unless someone else has used it.\n${STUCK.lead}`,
  },
} satisfies Record<string, Linked>;

export type LoginError = keyof typeof LOGIN_ERRORS;

/** The copy for `?error=`, or null for none or a code this page does not know. */
export function loginError(code: string | null | undefined): Linked | null {
  return pick(LOGIN_ERRORS, code);
}

/** `map[code]` for a code the map owns, else null (never an inherited key). */
function pick<T>(map: Record<string, T>, code: string | null | undefined): T | null {
  return code && Object.hasOwn(map, code) ? map[code] : null;
}

/**
 * `?signout=` from the sign-out route, when the server side of a sign-out did
 * not fully happen. This browser is signed out in every case.
 * - `unconfirmed`: a plain sign-out the API never confirmed.
 * - `incomplete`: "Sign out of all devices" did not confirm both counts.
 * - `stale`: "Sign out of all devices" from a browser whose session had
 * already ended, so there was no session to say whose devices to sign out.
 */
export const SIGNOUT_NOTICES = {
  unconfirmed:
    "This browser is signed out, but we couldn't confirm your session ended. On a shared computer, sign in and use Sign out of all devices.",
  incomplete:
    "This browser is signed out, but we couldn't confirm that your other sessions ended and your personal API tokens and read connections were revoked. Sign in and try Sign out of all devices again.",
  stale:
    "This session had already ended. This request left your other sessions, personal API tokens and read connections unchanged. Sign in and try Sign out of all devices again.",
} satisfies Record<string, string>;

/** The copy for `?signout=`, or null for none or a value this page does not know. */
export function signoutNotice(code: string | null | undefined): string | null {
  return pick(SIGNOUT_NOTICES, code);
}

/** The line under the card, and the button to the waitlist under it. */
export const NEW_HERE = {
  line: `New here? ${siteConfig.name} is invite-only for now.`,
  button: "Join the waitlist",
};

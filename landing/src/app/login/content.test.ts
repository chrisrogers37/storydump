import { describe, expect, it } from "vitest";
import { siteConfig } from "@/config/site";
import { LOGIN_ERRORS, NEW_HERE, WAITLIST_HREF, loginError } from "./content";

const sentence = (c: { lead: string; link: string; tail: string }) =>
  `${c.lead}${c.link}${c.tail}`;

/**
 * Sign-up is gated (`fn_signup_admitted`): a new account nobody admitted or invited
 * lands on `/login?error=not_admitted`. The page must say why, and send the
 * person to the waitlist rather than back to a button that will refuse them
 * again.
 */
describe("the sign-in page explains the sign-up gate", () => {
  it("names the refusal, points at the waitlist, and thinks of a second Google account", () => {
    const copy = loginError("not_admitted");
    expect(copy).toBe(LOGIN_ERRORS.not_admitted);
    expect(sentence(copy!)).toBe(
      [
        "Storydump is invite-only while in beta. Join the waitlist and we’ll email you when your spot is ready.",
        "Already signed up? Use the Google account you signed up with.",
        "Invited by a teammate? Sign in with the Google account your invite went to.",
      ].join("\n"),
    );
    expect(copy!.link).toBe("Join the waitlist");
    expect(copy!.href).toBe(WAITLIST_HREF);
    expect(WAITLIST_HREF).toBe("/#waitlist");
  });

  it("says how to get in when a claim link did not work, and whom to ask", () => {
    //: a claim link from an admission's email that cannot be used. A used one
    //: took the spot, so the address no longer signs up without it either
    //: (`test_signup_gate.py`, `test_an_admitted_address_needs_no_link_until_someone_uses_it`).
    const copy = loginError("claim_refused");
    expect(copy).toBe(LOGIN_ERRORS.claim_refused);
    expect(sentence(copy!)).toBe(
      [
        "That link didn’t work. It may have expired, been used, or been replaced by a newer email.",
        "Already signed up? Use the Google account you signed up with.",
        "Not yet? Sign in with Google as the address we emailed. That works without the link, unless someone else has used it.",
        "Still stuck? Contact us.",
      ].join("\n"),
    );
    expect(copy!.link).toBe("Contact us");
    expect(copy!.href).toBe(`mailto:${siteConfig.contact.email}`);
  });

  it("shows nothing without a code, or for one it does not know", () => {
    expect(loginError(null)).toBeNull();
    expect(loginError(undefined)).toBeNull();
    expect(loginError("")).toBeNull();
    expect(loginError("identity_collision")).toBeNull();
    // an inherited property is not a code
    expect(loginError("toString")).toBeNull();
  });

  it("does not tell a newcomer that signing in creates their account", () => {
    expect(NEW_HERE.line).toBe("New here? Storydump is invite-only for now.");
    expect(NEW_HERE.line.toLowerCase()).not.toContain("creates your account");
  });

  it("follows the line with a Join the waitlist button to the home page's form", () => {
    expect(NEW_HERE.button).toBe("Join the waitlist");
    expect(WAITLIST_HREF).toBe("/#waitlist");
  });
});

/**
 * A declined Drive grant never renders "Google did not sign you in." (#1090).
 *
 * `auth.py` sends `flow=drive` on the Drive leg — its docstring says the page
 * "needs to know which leg it renders for" — and the page reads it. A page
 * that ignored it would make a false statement about the reader's session at
 * the moment they are working out what went wrong, with a CTA sending them to
 * /login to fix a Drive problem.
 *
 * These assert PROPERTIES of the mapping, not the wording. The wording will be
 * edited; the properties are what must survive the edit — and a test that
 * pinned exact strings would pass for any confidently wrong replacement, which
 * is the trap in repairing a file whose job is explaining failures.
 */

import { describe, expect, it } from "vitest";
import { DRIVE, INSTAGRAM, SIGNIN, resolveContent, resolveFlow } from "./content";

const DRIVE_REASONS = [
  "denied",
  "missing_params",
  "state_refused",
  "exchange_failed",
  "grant_incomplete",
  "workspace_closing",
] as const;

describe("the error page knows which leg it is rendering for", () => {
  it("routes a Drive failure to the Drive table", () => {
    expect(resolveFlow("drive")).toBe("drive");
    expect(resolveFlow(undefined)).toBe("signin");
    expect(resolveFlow("something-else")).toBe("signin");
  });

  // THROUGH `resolveContent`, NEVER over the table directly — and that is the
  // difference between a test that catches this defect and one that does not.
  // With `flow` ignored the DRIVE table is still perfectly correct, it is
  // simply never reached. Asserting over `DRIVE` therefore passes while the
  // defect is live. These go through the resolution because the resolution is
  // where that defect lives.
  const asRendered = (reason: string) => resolveContent("drive", reason);

  it("never tells a Drive user anything about their sign-in or session", () => {
    // They are signed in — that is how they started the connect — so any
    // claim about the session is false, and the remedy it implies
    // (re-authenticate) abandons what they were doing.
    for (const reason of [...DRIVE_REASONS, "unrecognised"]) {
      const c = asRendered(reason);
      const prose = `${c.heading} ${c.body}`.toLowerCase();
      expect(prose, reason).not.toContain("sign-in");
      expect(prose, reason).not.toContain("sign in");
      expect(prose, reason).not.toContain("signed out");
      expect(prose, reason).not.toContain("session");
    }
  });

  it("opens read-only Google Drive status without a provider restart", () => {
    for (const reason of [...DRIVE_REASONS, "unrecognised"]) {
      expect(asRendered(reason).href, reason).toBe("/dashboard/settings?task=drive");
    }
  });

  it("covers every reason the Drive leg can send, without falling to generic", () => {
    // A reason missing from the vocabulary lands on the generic copy, so every
    // reason the Drive leg sends, `grant_incomplete` included, is checked.
    for (const reason of DRIVE_REASONS) {
      expect(
        resolveContent("drive", reason),
        `${reason} fell through to the generic fallback`,
      ).not.toBe(DRIVE.generic);
    }
  });

  it("explains why a Drive grant could not be saved while the workspace was inactive", () => {
    const result = asRendered("workspace_closing");
    expect(result.heading).toMatch(/workspace.*inactive/i);
    expect(result.body).toMatch(/didn’t save.*Google Drive/i);
    expect(result.body).toContain("the workspace owner can restore it during the grace period");
    expect(resolveContent("instagram", "workspace_closing").body).toContain("the workspace owner can restore it during the grace period");
    expect(result.body).not.toContain("Instagram");
  });

  it("still renders sign-in copy for the sign-in leg", () => {
    // The positive control. A test that only ever checks the Drive table
    // cannot tell per-leg routing from "everything is Drive now".
    const content = resolveContent("signin", "denied");
    expect(content).toBe(SIGNIN.denied);
    expect(`${content.heading} ${content.body}`.toLowerCase()).toContain("sign");
  });

  it("falls back within the leg, never across it", () => {
    // An unknown reason on the Drive leg must get the DRIVE generic — with one
    // table, any fallback would be a sign-in fallback.
    expect(resolveContent("drive", "not_a_real_reason")).toBe(DRIVE.generic);
    expect(resolveContent("signin", "not_a_real_reason")).toBe(SIGNIN.generic);
    expect(resolveContent("instagram", "__proto__")).toBe(INSTAGRAM.generic);
  });

  it("does not name a single cause for a reason that has two", () => {
    // `denied` is reached when the person declined AND when Google refused
    // (#1116). The page cannot distinguish them, so the copy must not assert
    // one. Checked as: it does not claim the reader performed the action.
    for (const { heading, body } of [DRIVE.denied, SIGNIN.denied]) {
      const prose = `${heading} ${body}`.toLowerCase();
      expect(prose).not.toMatch(/you closed|was cancelled/);
      expect(prose).toContain("google refuses");
    }
  });
});

describe("the Instagram connect leg has its own table", () => {
  it("routes flow=instagram to the Instagram table", () => {
    expect(resolveFlow("instagram")).toBe("instagram");
    expect(resolveContent("instagram", "denied")).toBe(INSTAGRAM.denied);
  });

  it("covers every reason the Instagram leg can send, without falling to generic", () => {
    for (const reason of [
      "denied",
      "missing_params",
      "state_refused",
      "exchange_failed",
      "already_connected",
      "wrong_account",
      "destination_gone",
      "workspace_closing",
      "history_setup_failed",
      "permissions_unconfirmed",
    ]) {
      expect(resolveContent("instagram", reason)).not.toBe(INSTAGRAM.generic);
    }
  });

  it("checks saved access before restarting an expired or superseded Instagram connection", () => {
    const content = resolveContent("instagram", "state_refused");
    expect(content.body).toMatch(/Instagram may have granted access/i);
    expect(content.body).toMatch(/Settings › Connections first.*If you still want to connect/i);
    expect(content.primary).toBe("Check Instagram status");
  });

  it("distinguishes an unsaved connection from access Instagram may have granted", () => {
    const reason = "permissions_unconfirmed";
    const content = resolveContent("instagram", reason);
    expect(content.body).toMatch(/didn’t save|did not save/i);
    expect(content.body).toMatch(/Instagram may have granted access/i);
    expect(content.body).toContain("Settings › Connections");
    expect(content.body).toMatch(/account access and content publishing/i);
    expect(content.primary).toBe("Check Instagram status");
    expect(content.secondary).toMatch(/contact/i);
    expect(resolveContent("drive", reason)).toBe(DRIVE.generic);
    expect(resolveContent("signin", reason)).toBe(SIGNIN.generic);
  });

  it("says a failed past-posts setup left nothing connected, and to try again (#1644)", () => {
    // The callback rolls the whole landing back, so a sentence that called the
    // account connected would be false; the remedy is to connect again.
    const content = resolveContent("instagram", "history_setup_failed");
    expect(content).toBe(INSTAGRAM.history_setup_failed);
    const prose = `${content.heading} ${content.body}`;
    expect(prose).toMatch(/past posts/i);
    expect(prose).toContain("Instagram granted access");
    expect(prose).toContain("Storydump didn’t save this connection");
    expect(content.primary).toBe("Check Instagram status");
    // The reason is the Instagram leg's alone: the other legs fall back.
    expect(resolveContent("drive", "history_setup_failed")).toBe(DRIVE.generic);
    expect(resolveContent("signin", "history_setup_failed")).toBe(SIGNIN.generic);
  });

  it("never tells an Instagram user anything about their sign-in or session, and returns them to Settings", () => {
    for (const content of Object.values(INSTAGRAM) as { heading: string; body: string; href: string }[]) {
      expect(`${content.heading} ${content.body}`).not.toMatch(/sign[- ]in|session|signed out/i);
      expect(content.href).toBe("/dashboard/settings?task=instagram");
    }
  });

  it("helps recover the existing Instagram destination without removing it", () => {
    const { body } = INSTAGRAM.already_connected;
    expect(body).toMatch(/already/i);
    expect(body).toContain("Connect Instagram");
    expect(body).not.toMatch(/remove|delete|disconnect/i);
  });
});

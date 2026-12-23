/**
 * The error page as a person reads it, per leg and reason. `content.test.ts`
 * holds the tables to their properties; this renders the page over them.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DRIVE, INSTAGRAM, SIGNIN } from "./content";
import AuthErrorPage from "./page";

const REOPEN = "Followed a link in an email? Open it again.";

/** What the page says for *reason* on *flow*, its elements set apart by a space. */
async function read(reason: string, flow?: string) {
  const page = await AuthErrorPage({ searchParams: Promise.resolve({ reason, flow }) });
  return renderToStaticMarkup(page).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

/** The reasons of *table* whose page on *flow* has the line about a mailed link. */
async function reopening(table: object, flow?: string) {
  const reasons: string[] = [];
  for (const reason of Object.keys(table)) {
    if ((await read(reason, flow)).includes(REOPEN)) reasons.push(reason);
  }
  return reasons;
}

describe("a sign-in that did not finish", () => {
  it("says that Google did not sign them in, for either of its two causes", async () => {
    expect(await read("denied")).toBe(
      `Google did not sign you in. That happens if you cancelled, and also when Google refuses the request. Nothing was created and nothing was shared. ${REOPEN} Try again`,
    );
  });

  it("says that Storydump isn't available, and to wait", async () => {
    expect(await read("unavailable")).toBe(
      `We could not sign you in. Storydump isn’t available right now. Wait a moment, then start again. ${REOPEN} Start again Contact us if this keeps happening`,
    );
    expect(SIGNIN.unavailable.href).toBe("/login");
  });
});

describe("the line about a mailed link", () => {
  it("stands wherever starting again from /login would leave the link behind", async () => {
    // Two reasons say it in their own words, and an address that belongs to
    // another account needs that account, not the link.
    expect(await reopening(SIGNIN)).toEqual([
      "denied",
      "missing_params",
      "state_refused",
      "exchange_failed",
      "unavailable",
      "generic",
    ]);
    expect(await read("rate_limited")).toContain("reopen it then");
    expect(await read("mailbox_unavailable")).toContain("link you started with");
  });

  it("never stands on the way back from Drive or Instagram", async () => {
    expect(await reopening(DRIVE, "drive")).toEqual([]);
    expect(await reopening(INSTAGRAM, "instagram")).toEqual([]);
  });
});

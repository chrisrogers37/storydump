import { describe, expect, it } from "vitest";
import { emptyLibrary } from "./past-posts-media";
import { RESOLVED_IN } from "./conditions";
import {
  POSTING_MIX_HREF,
  POSTING_MIX_ID,
  fragmentTarget,
} from "./fragment-scroll";

describe("the id a location hash names", () => {
  it("is the text after the #", () => {
    expect(fragmentTarget("#posting-mix")).toBe("posting-mix");
    expect(fragmentTarget(`#${POSTING_MIX_ID}`)).toBe(POSTING_MIX_ID);
  });

  it("reads an escape, as the browser's own fragment lookup does", () => {
    expect(fragmentTarget("#a%20b")).toBe("a b");
  });

  it("is nothing for no hash, a bare #, text that is not a hash, or an escape that cannot be read", () => {
    for (const hash of ["", "#", "posting-mix", "?tab=general", "#%E0%A4%A"]) {
      expect(fragmentTarget(hash), JSON.stringify(hash)).toBeNull();
    }
  });
});

describe("every link to the Posting mix names the id the card carries", () => {
  it("is Settings' General tab at the card", () => {
    expect(POSTING_MIX_HREF).toBe("/dashboard/settings?tab=general#posting-mix");
    expect(POSTING_MIX_HREF.endsWith(`#${POSTING_MIX_ID}`)).toBe(true);
  });

  it("is the one the overview, the connection banner and the empty library all use", () => {
    expect(RESOLVED_IN.mix.href).toBe(POSTING_MIX_HREF);
    // The empty library's "Open Posting mix" lands on the card, not on the
    // General tab a screen above it.
    expect(emptyLibrary("on").action.href).toBe(POSTING_MIX_HREF);
    expect(emptyLibrary("off").action.href).toBe(POSTING_MIX_HREF);
  });
});

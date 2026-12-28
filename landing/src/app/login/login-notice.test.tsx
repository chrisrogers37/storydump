/**
 * The sign-in page's notice: a sign-out that did not fully happen says so, and
 * a refusal still names itself. The first is read as a returned element tree,
 * the second as the markup a person gets, its link included. No DOM.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

const query = { value: "" };
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(query.value),
}));

const { LoginNotice } = await import("./login-notice");
const { SIGNOUT_NOTICES, LOGIN_ERRORS } = await import("./content");

function notice() {
  return LoginNotice() as ReactElement<{ children: unknown }> | null;
}

describe("LoginNotice", () => {
  it.each([
    "complete.2.3", "complete.1", "complete.0.1", "complete.-1.2", "complete.1.2.3",
    "complete.1.9007199254740992", "complete.1.2&signout=stale",
  ])("never claims success for malformed counts (%s)", (code) => {
    query.value = `signout=${code}`;
    expect(notice()?.props.children).toBe(SIGNOUT_NOTICES.incomplete);
  });

  it.each(Object.entries(SIGNOUT_NOTICES))(
    "says what a sign-out left undone (%s)",
    (code, copy) => {
      query.value = `signout=${code}`;
      expect(notice()?.props.children).toBe(copy);
    },
  );

  it("shows nothing on a plain visit", () => {
    query.value = "";
    expect(notice()).toBeNull();
  });

  it.each(Object.entries(LOGIN_ERRORS))(
    "says a refusal from ?error= whole, with its own link (%s)",
    (code, copy) => {
      query.value = `error=${code}`;
      const html = renderToStaticMarkup(<LoginNotice />);
      // Each question starts a new line in the text, and only this class shows it.
      expect(html).toMatch(/^<div [^>]*class="[^"]*\bwhitespace-pre-line\b/);
      expect(html.split(/<[^>]+>/).join("")).toBe(`${copy.lead}${copy.link}${copy.tail}`);
      expect(html.match(/<a [^>]*>[^<]*<\/a>/g)).toEqual([
        expect.stringMatching(new RegExp(`href="${copy.href}"[^>]*>${copy.link}</a>$`)),
      ]);
    },
  );

  it("ignores an unknown error code", () => {
    query.value = "error=whatever";
    expect(notice()).toBeNull();
  });

  it("ignores any other signout value", () => {
    query.value = "signout=whatever";
    expect(notice()).toBeNull();
  });
});

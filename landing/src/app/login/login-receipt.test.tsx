// @vitest-environment jsdom
import { act, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { rememberSignOut, takeSignOutReceipt } from "@/lib/signout-receipt";
import { LoginNotice } from "./login-notice";
import { SIGNOUT_NOTICES } from "./content";

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams("signout=complete") }));

async function visit() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<StrictMode><LoginNotice /></StrictMode>));
  const text = host.textContent;
  await act(async () => root.unmount());
  return text;
}

afterEach(() => {
  takeSignOutReceipt();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("a direct login visit cannot confirm a sign-out", async () => {
  expect(await visit()).toContain(SIGNOUT_NOTICES.incomplete);
});

it("consumes both counts once, then refuses a replay", async () => {
  await rememberSignOut(Response.json({ revoked: 2, revoked_tokens: 0 }));
  expect(await visit()).toContain("2 sessions ended. 0 personal API tokens revoked.");
  expect(await visit()).toContain(SIGNOUT_NOTICES.incomplete);
});

it("discards incomplete and expired receipts", async () => {
  expect(await rememberSignOut(Response.json({ revoked: 2 }))).toBe(false);
  const clock = vi.spyOn(performance, "now").mockReturnValue(1);
  await rememberSignOut(Response.json({ revoked: 1, revoked_tokens: 3 }));
  clock.mockReturnValue(30_001);
  expect(await visit()).toContain(SIGNOUT_NOTICES.incomplete);
});

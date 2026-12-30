// @vitest-environment jsdom

/** Minting from Settings › API tokens, in a DOM: what a refusal leaves on the screen. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiTokensTab } from "./api-tokens-tab";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

// The first dialog a file opens is slow on a busy machine.
vi.setConfig({ testTimeout: 20_000 });

let host: HTMLDivElement;
let root: Root;
const sent = vi.fn();

const answer = (status: number, body: unknown) =>
  sent.mockResolvedValue(new Response(JSON.stringify(body), {
    status, headers: { "Content-Type": "application/json" },
  }));
const button = (label: string) =>
  [...document.querySelectorAll("button")].find((el) => el.textContent === label)!;
const click = (el: HTMLElement) => act(async () => el.click());
const dialog = () => document.querySelector("[role=dialog]");
const nameField = () => dialog()!.querySelector<HTMLInputElement>("input[maxlength]")!;

/** Open the form, type a name, choose Operator by its first letter, and mint. */
async function mintOperator(name: string) {
  await click(button("Mint token"));
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(nameField(), name);
    nameField().dispatchEvent(new Event("input", { bubbles: true }));
  });
  const role = dialog()!.querySelector<HTMLElement>("[role=combobox]")!;
  await act(async () => {
    role.dispatchEvent(new KeyboardEvent("keydown", { key: "o", bubbles: true }));
  });
  expect(role.textContent).toContain("Operator");
  await click(button("Mint"));
  expect(JSON.parse(sent.mock.lastCall![1].body)).toMatchObject({ name, role: "operator" });
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", sent);
  sent.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  act(() => root.render(
    <ApiTokensTab personalTokens={[]} serviceTokens={null} workspaceId="w1" isAdmin={false} />,
  ));
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

it("keeps the typed name beside the way to sign in again", async () => {
  answer(403, { error: "recent_signin_required" });
  await mintOperator("report script on my laptop");
  expect(dialog(), "the form stays open").not.toBeNull();
  expect(nameField().value).toBe("report script on my laptop");
  const alert = dialog()!.querySelector("[role=alert]")!;
  expect(alert.textContent).toContain(
    "An Operator token needs a sign-in from the last 10 minutes. Nothing was created.",
  );
  const link = alert.querySelector("a")!;
  expect(link.textContent).toBe("Sign in again and come back here");
  expect(link.getAttribute("href")).toBe("/auth/google?to=api-tokens");
  expect(host.querySelector("[role=alert]")).toBeNull();
});

it("drops the sentence when the form is opened anew", async () => {
  answer(403, { error: "recent_signin_required" });
  await mintOperator("first");
  expect(dialog(), "the form stays open").not.toBeNull();
  await click(button("Cancel"));
  expect(dialog()).toBeNull();
  await click(button("Mint token"));
  expect(dialog()!.querySelector("[role=alert]")).toBeNull();
});

it("closes on any other refusal and says it above the cards", async () => {
  answer(500, { error: "something_new" });
  await mintOperator("nightly");
  expect(dialog()).toBeNull();
  expect(host.querySelector("[role=alert]")!.textContent).toContain("Nothing was created");
});

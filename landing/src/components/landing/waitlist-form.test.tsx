// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WaitlistForm } from "./waitlist-form";

vi.mock("@/lib/analytics", () => ({ trackEvent: vi.fn() }));

declare const jsdom: { window: Window };

const typo = "name@gmial.com";
const suggestedAddress = "name@gmail.com";
const registrationKey = "storydump-waitlist-registered";
const fetchWaitlist = vi.fn<typeof fetch>();

let host: HTMLDivElement;
let root: Root;

function element<T extends HTMLElement>(selector: string): T {
  const match = host.querySelector<T>(selector);
  if (!match) throw new Error(`Missing rendered element: ${selector}`);
  return match;
}

function emailInput() {
  return element<HTMLInputElement>("#waitlist input[type=email]");
}

function joinButton() {
  return element<HTMLButtonElement>("#waitlist button[type=submit]");
}

async function enterEmail(address: string) {
  const input = emailInput();
  await act(async () => {
    // Use the native setter so React sees a user edit instead of tracking an assignment.
    Reflect.set(HTMLInputElement.prototype, "value", address, input);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function click(button: HTMLButtonElement) {
  await act(async () => button.click());
}

function response(status: number, body: Record<string, string>) {
  return Response.json(body, { status });
}

function success() {
  return response(200, { status: "success", message: "You're on the list!" });
}

function expectRequest(call: number, address: string) {
  expect(fetchWaitlist).toHaveBeenNthCalledWith(call, "/api/waitlist", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: address }),
  });
}

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetchWaitlist.mockReset().mockRejectedValue(new Error("Unexpected fetch")));
  // Use the test window's stores even on Node versions with their own Web Storage.
  vi.stubGlobal("localStorage", jsdom.window.localStorage);
  vi.stubGlobal("sessionStorage", jsdom.window.sessionStorage);
  localStorage.clear();
  sessionStorage.clear();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    root.render(
      <>
        <WaitlistForm />
        <WaitlistForm variant="footer" />
      </>,
    );
  });
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  localStorage.clear();
  sessionStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("rendered waitlist form", () => {
  it.each([
    { name: "busy reply", status: 429, message: "The list is busy.", invalid: false },
    { name: "failed reply", status: 500, message: "Please try again.", invalid: true },
    { name: "network failure", status: null, message: "Something went wrong. Please try again.", invalid: true },
  ])("shows a hint, sends as typed and retries immediately after a $name", async (failure) => {
    const pending = Promise.withResolvers<Response>();
    fetchWaitlist.mockReturnValueOnce(pending.promise).mockResolvedValueOnce(success());

    await enterEmail(typo);
    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(0);
    expect(element("#waitlist [role=alert]").textContent).toContain(suggestedAddress);

    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(1);
    expectRequest(1, typo);
    expect(joinButton().disabled).toBe(true);
    expect(emailInput().disabled).toBe(true);

    await act(async () => {
      if (failure.status === null) {
        pending.reject(new Error("Synthetic network failure"));
      } else {
        const body: Record<string, string> = { status: "error", message: failure.message };
        if (failure.status === 429) body.reason = "busy";
        pending.resolve(response(failure.status, body));
      }
    });
    expect(element("#waitlist [role=alert]").textContent).toBe(failure.message);
    expect(emailInput().getAttribute("aria-invalid")).toBe(failure.invalid ? "true" : null);
    expect(emailInput().value).toBe(typo);
    expect(joinButton().disabled).toBe(false);
    expect(localStorage.length).toBe(0);

    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(2);
    expectRequest(2, typo);
    expect(element("#waitlist[role=status]").textContent).toContain(typo);
  });

  it("asks again after an edit returns to the same typo", async () => {
    await enterEmail(typo);
    await click(joinButton());
    expect(element("#waitlist [role=alert]").textContent).toContain(suggestedAddress);

    await enterEmail("other@example.com");
    expect(host.querySelector("#waitlist [role=alert]")).toBeNull();
    await enterEmail(typo);
    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(0);
    expect(element("#waitlist [role=alert]").textContent).toContain(suggestedAddress);
  });

  it("lets the visitor accept a suggestion before submitting", async () => {
    fetchWaitlist.mockResolvedValueOnce(success());

    await enterEmail(typo);
    await click(joinButton());
    const suggestion = element<HTMLButtonElement>("#waitlist [role=alert] button");
    expect(suggestion.textContent).toBe(suggestedAddress);
    await click(suggestion);
    expect(fetchWaitlist).toHaveBeenCalledTimes(0);
    expect(emailInput().value).toBe(suggestedAddress);
    expect(document.activeElement).toBe(emailInput());

    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(1);
    expectRequest(1, suggestedAddress);
  });

  it("lets a signed-up visitor correct the address without storing either address", async () => {
    const firstAddress = "first@example.com";
    const correctedAddress = "corrected@example.com";
    fetchWaitlist.mockResolvedValueOnce(success()).mockResolvedValueOnce(success());
    const storageWrites = vi.spyOn(Storage.prototype, "setItem");

    await enterEmail(firstAddress);
    await click(joinButton());
    expect(element("#waitlist[role=status]").textContent).toContain(firstAddress);
    expect(element("#waitlist-footer[role=status]").textContent).toContain("already on the list");
    expect(host.querySelector("#waitlist-footer input")).toBeNull();
    expect(element("#waitlist-footer[role=status]").textContent).not.toContain(firstAddress);

    const correction = element<HTMLButtonElement>("#waitlist[role=status] button");
    expect(correction.textContent).toBe("Wrong address?");
    await click(correction);
    expect(emailInput().value).toBe(firstAddress);
    expect(document.activeElement).toBe(emailInput());
    expect(emailInput().disabled).toBe(false);
    expect(fetchWaitlist).toHaveBeenCalledTimes(1);

    await enterEmail(correctedAddress);
    await click(joinButton());
    expect(fetchWaitlist).toHaveBeenCalledTimes(2);
    expectRequest(2, correctedAddress);
    expect(element("#waitlist[role=status]").textContent).toContain(correctedAddress);
    expect(storageWrites.mock.calls).toEqual([
      [registrationKey, "true"],
      [registrationKey, "true"],
    ]);
    expect(localStorage.length).toBe(1);
    expect(localStorage.getItem(registrationKey)).toBe("true");
    expect(sessionStorage.length).toBe(0);
  });
});

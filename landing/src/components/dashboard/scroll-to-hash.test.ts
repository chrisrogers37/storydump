// @vitest-environment jsdom

import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ScrollToHash } from "./scroll-to-hash";
import { PortalScope } from "@/components/ui/portal-scope";

let root: Root;
const scroll = vi.fn();
const heading = (id: string) => document.getElementById(id);

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  document.body.innerHTML = `
    <div id="root"></div>
    <main>
      <h2 id="posting-mix" tabindex="-1">Posting mix</h2>
      <h2 id="approvals" tabindex="-1">Approvals</h2>
      <h1 id="google-drive" tabindex="-1">Google Drive</h1>
      <button id="destructive">Delete</button>
    </main>`;
  root = createRoot(document.getElementById("root")!);
  scroll.mockReset();
  for (const el of document.querySelectorAll("h1, h2, button")) {
    Object.defineProperty(el, "getClientRects", { value: () => [{}] });
    Object.defineProperty(el, "scrollIntoView", { value: scroll });
  }
});

afterEach(() => {
  act(() => root.unmount());
  vi.unstubAllGlobals();
});

function visit(hash: string, target?: string) {
  window.history.replaceState({}, "", `/dashboard/settings${hash}`);
  act(() => root.render(createElement(ScrollToHash, { target })));
}

describe("Settings fragment focus", () => {
  it("focuses and scrolls the visible heading on cold entry", () => {
    visit("#posting-mix");
    expect(document.activeElement).toBe(heading("posting-mix"));
    expect(scroll).toHaveBeenCalledExactlyOnceWith({ block: "start" });
  });

  it("honors hash-only changes and does not steal focus again on an ordinary refresh", () => {
    visit("#posting-mix");
    window.history.replaceState({}, "", "/dashboard/settings#approvals");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(document.activeElement).toBe(heading("approvals"));
    heading("destructive")?.focus();
    visit("#approvals");
    expect(document.activeElement).toBe(heading("destructive"));
    expect(scroll).toHaveBeenCalledTimes(2);
  });

  it("uses the passive task's heading even when a different fragment is supplied", () => {
    visit("#posting-mix", "google-drive");
    expect(document.activeElement).toBe(heading("google-drive"));
    expect(scroll).toHaveBeenCalledTimes(1);
  });

  it("focuses a targeted provider after the scope becomes visible and leaves focus alone on a later recheck", () => {
    const provider = heading("google-drive")!;
    const scope = (held: boolean) => {
      provider.hidden = held;
      act(() => root.render(createElement(
        PortalScope.Provider, { value: { held, label: "Example" } },
        createElement(ScrollToHash, { target: "google-drive" }),
      )));
    };

    scope(true);
    expect(scroll).not.toHaveBeenCalled();
    scope(false);
    expect(document.activeElement).toBe(provider);
    heading("destructive")?.focus();
    scope(true);
    scope(false);
    expect(document.activeElement).toBe(heading("destructive"));
    expect(scroll).toHaveBeenCalledTimes(1);
  });

  it.each(["#destructive", "#%E0%A4%A", "#unknown", "", "#approvals"])(
    "does not focus an unrelated, invalid or hidden target (%s)",
    (hash) => {
      heading("approvals")!.hidden = true;
      visit(hash);
      expect(document.activeElement).toBe(document.body);
      expect(scroll).not.toHaveBeenCalled();
    },
  );
});

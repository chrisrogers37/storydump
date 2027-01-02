// @vitest-environment jsdom

import { webcrypto } from "node:crypto";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { SourceCode } from "./source-code";

it("matches the code shown in a source proposal and hides it when the source changes", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  let pending: Promise<ArrayBuffer>;
  vi.stubGlobal("crypto", { subtle: { digest(algorithm: string, bytes: Uint8Array<ArrayBuffer>) {
    pending = webcrypto.subtle.digest(algorithm, bytes);
    return pending;
  } } });
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    const id = "00000000-0000-4000-8000-000000000001";
    await act(async () => root.render(<SourceCode id={id} />));
    await act(async () => { await pending; });
    expect(host.textContent).toContain("94986cbe");
    expect(host.innerHTML).not.toContain(id);
    vi.stubGlobal("crypto", {});
    await act(async () => root.render(<SourceCode id="different" />));
    expect(host.textContent).toBe("");
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});

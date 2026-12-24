/**
 * The sample's state before the visitor's browser has the page (#1649).
 *
 * The sample is counted from now, so a copy made ahead of the visit goes
 * stale: an hourly rebuild would serve scheduled posts already past. So the
 * server draws no sample at all. Rendered here as the server renders it, to a
 * string, which is all the prerendered page can ever hold.
 */

import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { DemoShell } from "./demo-shell";

vi.mock("next/navigation", () => ({
  usePathname: () => "/demo",
  useSearchParams: () => new URLSearchParams(),
}));

describe("the sample's state, as the server renders it", () => {
  const html = renderToString(<DemoShell><p>the page beneath</p></DemoShell>);

  it("draws a placeholder that says what is loading", () => {
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-label="Loading the sample workspace"');
  });

  it("keeps the loading bars still for reduced motion", () => {
    const bars = html.match(/<div[^>]*data-slot="skeleton"[^>]*>/g) ?? [];
    expect(bars.length).toBeGreaterThan(0);
    for (const bar of bars) expect(bar).toContain("motion-reduce:animate-none");
  });

  it("draws no page and no story: nothing in the prerendered page can go stale", () => {
    expect(html).not.toContain("the page beneath");
    expect(html).not.toMatch(/sample-(waiting|scheduled|finished)-/);
    expect(html).not.toMatch(/\.(jpg|mp4)/);
  });
});

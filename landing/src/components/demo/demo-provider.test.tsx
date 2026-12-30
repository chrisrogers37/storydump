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
import { examples } from "@/lib/demo/creator-examples";
import { DemoShell } from "./demo-shell";

const route = vi.hoisted(() => ({ pathname: "/demo" }));
vi.mock("next/navigation", () => ({
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(),
}));

function render(pathname: string) {
  route.pathname = pathname;
  return renderToString(<DemoShell><p>the page beneath</p></DemoShell>);
}

describe.each(["/demo", "/demo/queue", "/demo/calendar"])("the sample's state, as the server renders %s", (pathname) => {
  const html = render(pathname);

  it("draws a placeholder that says what is loading", () => {
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-label="Loading the sample workspace"');
  });

  it("draws no page and no story: nothing in the prerendered page can go stale", () => {
    expect(html).not.toContain("the page beneath");
    expect(html).not.toMatch(/sample-(waiting|scheduled|finished)-/);
    expect(html).not.toMatch(/\.(jpg|mp4)/);
  });
});

describe("the sample while it loads", () => {
  it("keeps the loading bars still for reduced motion", () => {
    const bars = render("/demo/calendar").match(/<div[^>]*data-slot="skeleton"[^>]*>/g) ?? [];
    expect(bars.length).toBeGreaterThan(0);
    for (const bar of bars) expect(bar).toContain("motion-reduce:animate-none");
  });

  it("stands on the photo's wall already, header and all, where the page will", () => {
    const wall = `style="--wall:${examples[0].wall}"`;
    for (const pathname of ["/demo", "/demo/queue"]) {
      const html = render(pathname);
      expect(html.match(/<header[^>]*>/)![0], pathname).toContain(wall);
      expect(html.match(/<div[^>]*role="status"[^>]*>/)![0], pathname).toContain(wall);
      expect(html, pathname).toContain(`<meta name="theme-color" content="${examples[0].wall}"/>`);
    }
    expect(render("/demo/calendar")).not.toMatch(/--wall|theme-color/);
  });
});

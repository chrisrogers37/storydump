/**
 * The sample workspace's chrome (#1480): the shared sidebar under its own
 * entries, the drawer that carries it below the breakpoint, and the banner.
 *
 * The drawer is the dashboard's own `NavDrawer`, whose pins live in
 * `mobile-nav.test.tsx` (#1363, #1649); here, only that the sample hands it
 * the sample's entries. Check the shared shell before hydration, too.
 */

import { describe, expect, it, vi } from "vitest";
import Link from "next/link";
import { isValidElement, type ReactElement } from "react";

vi.mock("next/navigation", () => ({
  usePathname: () => "/demo",
  useSearchParams: () => new URLSearchParams(),
}));

import { NavDrawer } from "@/components/dashboard/nav-drawer";
import { renderToStaticMarkup } from "react-dom/server";
import { DEMO_SIGN_IN_HREF, DEMO_WAITLIST_HREF } from "@/lib/demo/cta";
import { DemoCta } from "./demo-cta";
import { DemoHeader } from "./demo-header";
import { DemoShell } from "./demo-shell";
import { DEMO_HOME, DEMO_NAV, demoNavigation } from "./nav";

/** Every element in a returned tree, depth-first. */
function* walk(node: unknown): Generator<ReactElement> {
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  if (!isValidElement(node)) return;
  yield node;
  yield* walk((node.props as { children?: unknown }).children);
}

/** The text a tree renders: its strings, in order. */
function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join("");
  if (isValidElement(node)) return text((node.props as { children?: unknown }).children);
  return "";
}

const header = () => DemoHeader({ ready: false, onReset: vi.fn(), navigation: demoNavigation(null) }) as ReactElement;

describe("the sample's drawer", () => {
  it("is the dashboard's drawer, handed the sample's entries", () => {
    const drawer = [...walk(header())].find((el) => el.type === NavDrawer);
    expect(drawer, "the header draws a <NavDrawer>").toBeDefined();
    const props = drawer!.props as Parameters<typeof NavDrawer>[0];
    expect(props.items).toBe(DEMO_NAV);
    expect(props.home).toBe(DEMO_HOME);
  });
});

describe("the sample's banner", () => {
  it("says what the sample is, and offers the one call to action", () => {
    const tree = header();
    expect(text(tree)).toContain(
      "No account needed. Nothing posts.",
    );
    expect(text(tree)).toContain("Sample workspace");
    expect(text(tree)).toContain("Reset sample");
    expect([...walk(tree)].some((el) => el.type === DemoCta)).toBe(true);
  });

  it("leads to the waitlist first and Sign in second", () => {
    const links = [...walk(DemoCta({}))]
      .filter((el) => el.type === Link)
      .map((el) => el.props as { href: string; prefetch: boolean });
    expect(links.map((link) => link.href)).toEqual([DEMO_WAITLIST_HREF, DEMO_SIGN_IN_HREF]);
    expect(links.every((link) => link.prefetch === false)).toBe(true);
    expect(text(DemoCta({}))).toContain("Join the waitlist");
  });
});

describe("the sample's shell", () => {
  it("keeps sample navigation inert while the exit and signup links remain available", () => {
    const html = renderToStaticMarkup(<DemoShell>Sample content</DemoShell>);
    for (const path of ["/demo", "/demo/queue", "/demo/calendar", "/", "/#waitlist", "/login"]) {
      expect(html).toContain(`href="${path}"`);
    }
    expect(html).toMatch(/<aside[^>]* inert=""[^>]*>.*href="\/demo\/queue".*<\/aside>/);
    const header = html.slice(html.indexOf("<header"), html.indexOf("</header>"));
    expect(header).not.toContain("inert");
    expect(header.match(/<button[^>]* disabled=""/g)).toHaveLength(2);
    expect(html).toContain("Library");
    expect(html).not.toContain("/dashboard");
    expect(html).toContain("Loading the sample workspace");
    expect(html).not.toContain("Sample content");
  });
});

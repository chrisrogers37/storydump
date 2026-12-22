/**
 * The dashboard header's Owner link (#1723): `/ops`, for the deployment's
 * operators only. Read as a returned element tree, as `sidebar.test.tsx` reads
 * its links.
 */

import { describe, expect, it, vi } from "vitest";
import Link from "next/link";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { SessionUser } from "@/lib/session";
import { DashboardHeader } from "./header";

vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));

/** Every element in a returned tree, depth-first. */
function* walk(node: ReactNode): Generator<ReactElement<{ href?: string; children?: ReactNode }>> {
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  if (!isValidElement<{ href?: string; children?: ReactNode }>(node)) return;
  yield node;
  yield* walk(node.props.children);
}

const links = (user: Partial<SessionUser>) =>
  [...walk(DashboardHeader({ user: { displayName: "Owner", ...user } as SessionUser }))]
    .filter((el) => el.type === Link || el.type === "a")
    .map((el) => [el.props.href, el.props.children]);

/** What the account menu says about the person, above "Signed-in devices". */
function person(user: Partial<SessionUser>) {
  const texts = renderToStaticMarkup(<DashboardHeader user={{ displayName: "", isOps: false, ...user }} />)
    .split(/<[^>]*>/)
    .filter(Boolean);
  return texts.slice(texts.indexOf("Account") + 1, texts.indexOf("Signed-in devices"));
}

describe("the dashboard header", () => {
  it("shows the person's name with their address, or the address alone", () => {
    expect(person({ displayName: "Sam Rivera", email: "sam@example.com" })).toEqual(["Sam Rivera", "sam@example.com"]);
    expect(person({ email: "sam@example.com" })).toEqual(["sam@example.com"]);
  });

  it("opens the chooser as a document so Back cannot reuse a cached dashboard route", () => {
    const tree = DashboardHeader({
      user: { displayName: "Creator" } as SessionUser,
      workspace: { workspaceId: "a", userId: "creator", name: "Sample A", role: "owner", state: "active" },
    });
    // A Next Link also renders an anchor. Inspect the original element type.
    const switcher = [...walk(tree)].find((el) => el.props.href === "/workspaces");
    expect(switcher?.type).toBe("a");
  });

  it("links an operator to the owner area", () => {
    expect(links({ isOps: true })).toEqual([
      ["/workspaces", "Switch workspace"],
      ["/ops", "Operator area"],
    ]);
  });

  it("shows no Owner link to anyone else", () => {
    expect(links({ isOps: false })).toEqual([["/workspaces", "Switch workspace"]]);
  });
});

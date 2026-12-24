import { describe, expect, it } from "vitest";
import { buttonVariants } from "./button";

/** cva alone concatenates, so a caller's override and the size's own class
 *  would both land and CSS order would pick; buttonVariants merges them. */
describe("buttonVariants", () => {
  it("lets a caller's class replace the size's", () => {
    const classes = buttonVariants({ size: "xl", className: "h-12 px-5" }).split(" ");
    expect(classes).toContain("h-12");
    expect(classes).toContain("px-5");
    expect(classes).not.toContain("h-11");
    expect(classes).not.toContain("px-6");
  });

  it("is at least 44px for a finger, in every size and whatever its caller sets", () => {
    for (const size of ["default", "xs", "sm", "xl", "icon"] as const) {
      const classes = buttonVariants({ size, className: "h-auto min-w-0" }).split(" ");
      expect(classes, size).toContain("pointer-coarse:min-h-11");
      expect(classes, size).toContain("pointer-coarse:min-w-11");
    }
  });

  it("gives every variant the solid focus ring and a forced-colors-safe outline", () => {
    for (const variant of ["default", "destructive", "outline", "secondary", "ghost", "link"] as const) {
      const classes = buttonVariants({ variant }).split(" ");
      expect(classes, variant).toContain("focus-visible:ring-ring");
      expect(classes, variant).toContain("focus-visible:outline-hidden");
      expect(classes, variant).not.toContain("outline-none");
    }
  });

  it("looks held when held with aria-disabled, as when disabled, for every variant", () => {
    // `aria-disabled` keeps the focus a `disabled` button would lose.
    for (const variant of ["default", "destructive", "outline", "secondary", "ghost", "link"] as const) {
      const classes = buttonVariants({ variant }).split(" ");
      expect(classes, variant).toContain("disabled:opacity-50");
      expect(classes, variant).toContain("aria-disabled:opacity-50");
      expect(classes, variant).toContain("aria-disabled:cursor-not-allowed");
    }
  });
});

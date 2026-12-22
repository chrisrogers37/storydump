/**
 * Failures after a create that worked. A throw from a post-create select or
 * `router.push` inside the create's `try` would render "We couldn’t confirm
 * whether your workspace was created" over a created workspace, the worst
 * outcome this flow can produce. Where the person goes from there is
 * `create-workspace-form.dom.test.tsx`'s.
 */

import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

describe("the outage message is scoped to the CREATE only", () => {
  const src = readFileSync(
    new URL("./create-workspace-form.tsx", import.meta.url),
    "utf8",
  );

  it("returns immediately after reporting an unreachable create", () => {
    // Without the return, control would fall through into the success path.
    const i = src.indexOf("We couldn’t confirm whether your workspace was created");
    expect(i).toBeGreaterThan(-1);
    expect(src.slice(i, i + 425)).toContain("return;");
  });

  it("does not perform the select inside the block that reports an outage", () => {
    // The select must sit AFTER the create's catch. If it moves inside, a
    // post-create throw reports failure over a created workspace.
    const catchAt = src.indexOf("We couldn’t confirm whether your workspace was created");
    const selectAt = src.indexOf("/select");
    expect(selectAt).toBeGreaterThan(catchAt);
  });
});

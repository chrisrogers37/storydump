import { describe, expect, it } from "vitest";
import { isSelectedWorkspace } from "./workspace-selection";

describe("selected workspace for read-only navigation", () => {
  it("accepts the matching workspace with other cookies present", () => {
    expect(isSelectedWorkspace("sample=1; storydump_workspace=ws-a; other=2", "ws-a")).toBe(true);
  });

  it.each([
    "",
    "storydump_workspace=",
    "storydump_workspace=ws-b",
    "storydump_workspace=ws-a; storydump_workspace=ws-b",
    "old_storydump_workspace=ws-a",
  ])("requires a fresh explicit selection when reading %s", (cookies) => {
    expect(isSelectedWorkspace(cookies, "ws-a")).toBe(false);
  });
});

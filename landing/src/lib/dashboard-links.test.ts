import { describe, expect, it } from "vitest";
import { resolveSettingsDestination, type SettingsSearch } from "./dashboard-links";

const RESULT = "10000000-0000-4000-8000-000000000001";

describe("Settings destinations", () => {
  it.each([
    ["schedule", "general", "posting-schedule"],
    ["mix", "general", "posting-mix"],
    ["repost", "general", "repost-cadence"],
    ["controls", "general", "posting-controls"],
    ["approvals", "general", "approvals"],
    ["team", "general", "members"],
    ["invite", "general", "invite-member"],
    ["workspace", "general", "workspace"],
    ["telegram-me", "integrations", "telegram-me"],
    ["telegram-groups", "integrations", "telegram-groups"],
    ["personal-tokens", "tokens", "personal-tokens"],
    ["service-tokens", "tokens", "service-tokens"],
  ])("maps %s to its passive heading and existing %s tab", (task, tab, id) => {
    expect(resolveSettingsDestination({ task, tab })).toMatchObject({
      kind: "passive", task: { tab, id }, issue: null,
    });
  });

  it.each([
    ["bare", {}, "general"],
    ["general", { tab: "general" }, "general"],
    ["accounts", { tab: "accounts" }, "accounts"],
    ["integrations", { tab: "integrations" }, "integrations"],
    ["tokens", { tab: "tokens" }, "tokens"],
    ["unknown tab", { tab: "other" }, "general"],
    ["repeated tab", { tab: ["accounts", "accounts"] }, "general"],
  ] satisfies Array<[string, SettingsSearch, string]>)("preserves the %s tab policy", (_, search, tab) => {
    expect(resolveSettingsDestination(search)).toEqual({ kind: "legacy", tab, provider: { kind: "none" } });
  });

  it.each([
    { task: "" },
    { task: "Mix" },
    { task: "__proto__" },
    { task: ["mix", "mix"] },
    { task: ["mix"] },
    { task: "mix", tab: "accounts" },
    { task: "mix", tab: ["general", "general"] },
    { task: "mix", tab: "" },
  ])("does not mount an editor for a malformed or contradictory task selector %j", (search) => {
    expect(resolveSettingsDestination(search)).toEqual({ kind: "passive", task: null, issue: "task" });
  });

  it("recognizes the exact Instagram Settings result and reads legacy flags as inspection", () => {
    expect(resolveSettingsDestination({ connected: "gdrive", tab: "accounts" })).toEqual({
      kind: "inspection", provider: "drive", fromReturn: true,
    });
    expect(resolveSettingsDestination({ connected: "instagram" })).toEqual({
      kind: "inspection", provider: "instagram", fromReturn: true,
    });
    expect(resolveSettingsDestination({ connection: RESULT, tab: "accounts" })).toEqual({
      kind: "legacy", tab: "accounts", provider: { kind: "result", id: RESULT },
    });
  });

  it.each([
    [{ connected: "" }, null],
    [{ connected: "other" }, null],
    [{ connected: ["gdrive", "gdrive"] }, "drive"],
    [{ connected: ["instagram", "gdrive"] }, null],
    [{ connection: "" }, "instagram"],
    [{ connection: "../accounts" }, "instagram"],
    [{ connection: RESULT }, "instagram"],
    [{ connection: [RESULT, RESULT], tab: "accounts" }, "instagram"],
    [{ connection: RESULT, tab: "general" }, "instagram"],
    [{ connection: RESULT, tab: "accounts", task: "drive" }, "instagram"],
    [{ connection: RESULT, tab: "accounts", state: "opaque" }, "instagram"],
    [{ connected: "instagram", connection: RESULT }, "instagram"],
    [{ connected: "gdrive", connection: RESULT }, null],
  ] satisfies Array<[SettingsSearch & { state?: string }, string | null]>)("uses neutral inspection for %j", (search, provider) => {
    expect(resolveSettingsDestination(search)).toEqual({ kind: "inspection", provider, fromReturn: true });
  });

  it.each(["drive", "instagram"] as const)("offers direct read-only inspection for %s", (task) => {
    expect(resolveSettingsDestination({ task })).toEqual({ kind: "inspection", provider: task, fromReturn: false });
  });
});

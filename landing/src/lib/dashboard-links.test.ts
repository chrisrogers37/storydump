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
    ["instagram", "accounts", "instagram"],
    ["drive", "integrations", "google-drive"],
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

  it("recognizes the published callback destinations and preserves the old Drive tab precedence", () => {
    expect(resolveSettingsDestination({ connected: "gdrive", tab: "accounts" })).toEqual({
      kind: "legacy", tab: "integrations", provider: { kind: "drive" },
    });
    expect(resolveSettingsDestination({ connected: "instagram" })).toEqual({
      kind: "legacy", tab: "general", provider: { kind: "instagram" },
    });
    expect(resolveSettingsDestination({ connection: RESULT, tab: "accounts" })).toEqual({
      kind: "legacy", tab: "accounts", provider: { kind: "result", id: RESULT },
    });
  });

  it.each([
    { connected: "" },
    { connected: "facebook" },
    { connected: ["gdrive", "gdrive"] },
    { connected: ["instagram", "gdrive"] },
    { connection: "" },
    { connection: "../accounts" },
    { connection: [RESULT, RESULT] },
    { connected: "instagram", connection: RESULT },
    { connected: "gdrive", connection: "" },
  ])("treats %j as a neutral return without a result lookup", (search) => {
    expect(resolveSettingsDestination(search)).toEqual({ kind: "passive", task: null, issue: "provider" });
  });

  it("chooses the recognized provider's heading but stays passive when a task marker accompanies it", () => {
    expect(resolveSettingsDestination({ task: "mix", connected: "gdrive" })).toMatchObject({
      kind: "passive", task: { id: "google-drive" }, issue: "provider",
    });
    expect(resolveSettingsDestination({ task: "drive", connection: RESULT })).toMatchObject({
      kind: "passive", task: { id: "instagram" }, issue: "provider",
    });
  });
});

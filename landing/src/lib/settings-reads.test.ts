import { describe, expect, it } from "vitest";
import { settingsAccounts, settingsBindings, settingsDrive, settingsLegacyMix, settingsMembers, settingsSources, settingsStats, settingsWorkspace } from "./settings-reads";

describe("Settings server reads", () => {
  it("requires the selected workspace and the same observed lifecycle", () => {
    expect(settingsWorkspace({ id: "a", state: "active" }, "a", "active")).not.toBeNull();
    expect(settingsWorkspace({ id: "b", state: "active" }, "a", "active")).toBeNull();
    expect(settingsWorkspace({ id: "a", state: "offboarding" }, "a", "active")).toBeNull();
  });

  it("keeps an offboarding workspace readable without inventing a restoration date", () => {
    const read = (restorable_until: unknown) =>
      settingsWorkspace({ id: "a", state: "offboarding", restorable_until }, "a", "offboarding");
    for (const deadline of [null, undefined, 12, {}, "unknown", "2026-02-30T00:00:00Z"]) {
      expect(read(deadline)?.restorable_until).toBeNull();
    }
    const deadline = "2026-12-12T23:00:00.123456+00:00";
    expect(read(deadline)?.restorable_until).toBe(deadline);
  });

  it.each([
    ["accounts", settingsAccounts],
    ["sources", settingsSources],
    ["bindings", settingsBindings],
    ["members", settingsMembers],
  ] as const)("distinguishes empty %s from a malformed or partial list", (key, read) => {
    expect(read({ [key]: [] })).toEqual([]);
    expect(read({})).toBeNull();
    expect(read({ [key]: [{}] })).toBeNull();
    expect(read({ [key]: null })).toBeNull();
  });

  it("keeps recoverable Instagram states and refuses a fabricated credential status", () => {
    const row = { id: "sample", state: "reauth_required", handle: null, display_name: "Test", credential_status: "expired" };
    expect(settingsAccounts({ accounts: [row] })).toEqual([row]);
    expect(settingsAccounts({ accounts: [row, row] })).toBeNull();
    expect(settingsAccounts({ accounts: [{ ...row, credential_status: "" }] })).toBeNull();
  });

  it("does not infer Drive access or a mix protocol from an unread response", () => {
    expect(settingsDrive({ drive: { status: "none", connected_at: null } })).not.toBeNull();
    expect(settingsDrive({ drive: { status: "other", connected_at: null } })).toBeNull();
    expect(settingsLegacyMix({ rows: [] })).not.toBeNull();
    expect(settingsLegacyMix({ rows: [{}] })).toBeNull();
    expect(settingsLegacyMix({ protocol_version: "1", rows: [] })).toBeNull();
    expect(settingsLegacyMix({ protocol_version: 2, rows: [] })).toBeNull();
    expect(settingsLegacyMix(undefined)).toBeNull();
  });

  it("allows a proved zero media count and refuses invalid counts", () => {
    expect(settingsStats({ media_by_state: { available: 0 } })).toEqual({ media_by_state: { available: 0 } });
    expect(settingsStats({ media_by_state: { available: "0" } })).toBeNull();
    expect(settingsStats({})).toBeNull();
  });
});

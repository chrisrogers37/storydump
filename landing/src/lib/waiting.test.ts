import { describe, expect, it } from "vitest";
import { overviewWaitingLine, waitingLine, waitsFor, waitsUntil } from "./waiting";

const AT = "2026-12-26T15:01:37.123456+00:00";
const WHEN = "Sat, Dec 26 at 10:01 AM EST (UTC-05:00)";
const NEW_YORK = "America/New_York";

describe("how long a Story waits", () => {
  it.each([
    [1440, "24 hours"], [60, "1 hour"], [2880, "2 days"], [1500, "25 hours"], [90, "90 minutes"], [1, "1 minute"],
  ])("says %i minutes as %s", (approval_ttl_minutes, said) => {
    expect(waitsFor({ approval_ttl_minutes })).toBe(said);
  });

  it("takes the workspace's own limit before the deployment's", () => {
    const defaults = { repost_ttl_days: 30, skip_ttl_days: 45, approval_ttl_minutes: 1440 };
    expect(waitsFor({ approval_ttl_minutes: null, defaults })).toBe("24 hours");
    expect(waitsFor({ approval_ttl_minutes: 120, defaults })).toBe("2 hours");
  });

  it("names no time where the server sent none", () => {
    expect(waitsFor({ approval_ttl_minutes: null })).toBeNull();
    expect(waitsFor({ approval_ttl_minutes: null, defaults: { repost_ttl_days: 30, skip_ttl_days: 45 } })).toBeNull();
  });
});

describe("until when a Story waits", () => {
  const story = { waits_until: AT, origin: "cadence", repeat: null, cancel_requested: false } as const;
  const weekly = { unit: "week", every: 1, days: [1], at: "10:00" } as never;

  it("reads the server's instant on the given clock", () => {
    expect(waitsUntil(AT, NEW_YORK)).toBe(WHEN);
    expect(waitsUntil(AT, "UTC")).toBe("Sat, Dec 26 at 3:01 PM UTC");
  });

  it.each([[undefined], [null], ["soon"]])("says nothing for %j", (value) => {
    expect(waitsUntil(value, NEW_YORK)).toBeNull();
    expect(waitingLine({ ...story, waits_until: value }, NEW_YORK)).toBeNull();
    expect(overviewWaitingLine(1, value, NEW_YORK)).toBeNull();
  });

  it.each([
    ["a Story of the schedule", story, "After that it expires, and Storydump may pick the item again."],
    ["a planned one", { ...story, origin: "planned" }, "After that it expires. The item stays in your Library."],
    ["a series", { ...story, origin: "planned", repeat: weekly }, "After that it expires, and the series continues."],
  ] as const)("says what comes after it for %s", (_, row, after) => {
    expect(waitingLine(row, NEW_YORK)).toBe(`Waits until ${WHEN}. ${after}`);
  });

  it("says nothing for a Story that is being cancelled, or without a clock", () => {
    expect(waitingLine({ ...story, cancel_requested: true }, NEW_YORK)).toBeNull();
    expect(waitingLine(story, null)).toBeNull();
  });

  it("tells Overview how many wait and when the first one expires", () => {
    expect(overviewWaitingLine(1, AT, NEW_YORK)).toBe(
      `A Story waits for your decision in the Queue until ${WHEN}. After that it expires. Its photo or video stays in your Library.`,
    );
    expect(overviewWaitingLine(3, AT, NEW_YORK)).toBe(
      `3 Stories wait for your decision in the Queue. The first one expires on ${WHEN}. Its photo or video stays in your Library.`,
    );
    expect(overviewWaitingLine(0, AT, NEW_YORK)).toBeNull();
  });
});

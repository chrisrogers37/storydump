import { describe, expect, it } from "vitest";
import { restoreDeadline, restoreDeadlineCopy } from "./workspace-deletion";

const AT = "2027-01-23T02:00:45.123456+00:00";

describe("restoreDeadline", () => {
  it.each([
    ["America/New_York", "January 22 at 9:00 PM EST (UTC-05:00)"],
    ["Asia/Tokyo", "January 23 at 11:00 AM GMT+9 (UTC+09:00)"],
    ["UTC", "January 23 at 2:00 AM UTC"],
    [null, "January 23 at 2:00 AM UTC"],
    ["Nowhere/Nothing", "January 23 at 2:00 AM UTC"],
  ])("names the moment on the clock of %s", (tz, words) => {
    expect(restoreDeadline({ restorable_until: AT, tz })).toBe(words);
  });

  it.each([null, "", "soon", "2027-01-23", "2027-02-31T02:00:00Z"])("has no words for %j", (restorable_until) => {
    expect(restoreDeadline({ restorable_until, tz: "America/New_York" })).toBeNull();
  });
});

describe("restoreDeadlineCopy", () => {
  it("states the moment the window closes", () => {
    expect(restoreDeadlineCopy("January 22 at 9:00 PM EST")).toBe("until January 22 at 9:00 PM EST");
  });

  it("says the window exists without inventing a date when the server gave none", () => {
    expect(restoreDeadlineCopy(null)).toBe("until the grace period ends");
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { notBeforeRefusalCopy, rescheduleRefusalCopy, scheduleRefusalCopy } from "./command-client";
import { eligibilityCopy } from "./library-eligibility";
import { dayLabel, notBeforeDay } from "./not-before";
import { refusalFacts } from "./refusal-facts";

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2027-07-14T12:00:00Z")); });
afterEach(() => { vi.useRealTimers(); });

describe("an item's day", () => {
  it("is the one its mark ends on in the workspace's zone", () => {
    const until = "2027-12-01T05:00:00+00:00";
    expect(notBeforeDay({ marks: [{ kind: "reject", until: null }, { kind: "seasonal", until }] }, "America/New_York"))
      .toBe("2027-12-01");
    expect(notBeforeDay({ marks: [{ kind: "seasonal", until }] }, "America/Los_Angeles")).toBe("2027-11-30");
  });

  it.each([[undefined], [[]], [[{ kind: "reject" as const, until: null }]], [[{ kind: "seasonal" as const, until: null }]]])(
    "is none for the marks %o", (marks) => expect(notBeforeDay({ marks }, "UTC")).toBeNull());

  it("is named with its year only where that isn't this one", () => {
    expect([dayLabel("2027-12-01"), dayLabel("2028-03-01")]).toEqual(["Dec 1", "Mar 1, 2028"]);
  });
});

describe("a Story planned for an earlier day", () => {
  const facts = { in_the_way: ["seasonal"], overridable: false, not_before: "2027-12-01" };

  it("is refused with the day and both ways on", () => {
    expect(scheduleRefusalCopy("locked", 409, facts))
      .toBe("Not before Dec 1. Choose a day from then on, or remove the date first.");
    expect(rescheduleRefusalCopy("locked", 409, facts))
      .toBe("Not before Dec 1. Choose a day from then on, or remove the date in the Library first.");
  });

  it("brings its day across, and only as a day", () => {
    expect(refusalFacts(facts)).toStrictEqual(facts);
    for (const bad of ["2027-12-01T00:00:00Z", "Dec 1", "<b>", 20271201, null]) {
      expect(refusalFacts({ overridable: false, not_before: bad }), String(bad)).toStrictEqual({ overridable: false });
    }
  });
});

it("tells the checked account that the item can run from its day on", () => {
  const locked = { eligible: false, reason: "locked", overridable: false };
  // Beside a skip or a recent post too: Schedule only asks about those.
  for (const beside of [[], ["skip"], ["recent"], ["recent", "skip"]]) {
    expect(eligibilityCopy({ ...locked, in_the_way: ["seasonal", ...beside] }), beside.join())
      .toBe("Can be scheduled from its Not before date on.");
  }
  expect(eligibilityCopy({ ...locked, in_the_way: ["reject", "seasonal"] }))
    .toBe("Can't be scheduled: it was rejected and it has a Not before date.");
  expect(eligibilityCopy({ ...locked, in_the_way: ["reject", "seasonal", "skip"] }))
    .toBe("Can't be scheduled: it was rejected and it has a Not before date and it was skipped recently.");
  expect(eligibilityCopy({ ...locked, in_the_way: ["seasonal", "something_new"] }))
    .toBe("Can't be scheduled: it has a Not before date.");
});

describe("a date that is refused", () => {
  const says = (reason: string, facts?: object, status = 409) => notBeforeRefusalCopy(reason, status, facts, "America/New_York");
  const existing = (over: object) => ({ existing: { schedule_slot_at: "2027-11-21T03:00:00+00:00", ...over } });

  it("says which days there are", () => {
    expect(says("invalid_args", { at_rule: "past" }, 422)).toBe("Pick a day from tomorrow on.");
    expect(says("invalid_args", { at_rule: "horizon" }, 422)).toBe("That is more than 365 days ahead. Pick a sooner day.");
    for (const facts of [{ at_rule: "shape" }, { at_rule: "not_a_date" }, undefined]) {
      expect(says("invalid_args", facts, 422)).toBe("Enter a day.");
    }
  });

  it("names the Story in the way by what the Queue can do with it", () => {
    expect(says("illegal_transition", existing({ state: "awaiting_approval", origin: "cadence" })))
      .toBe("It's in the Queue now. Skip it there first.");
    expect(says("illegal_transition", existing({ state: "scheduled", origin: "planned" })))
      .toBe("A Story with it is planned for Nov 20. Move or cancel it first.");
    const wait = "A Story with it is still open in the Queue. Try again once it is done.";
    for (const over of [
      { state: "scheduled", origin: "cadence" }, { state: "publishing" }, { state: "review_required" },
      { state: "awaiting_approval", cancel_requested: true },
      { state: "scheduled", origin: "planned", cancel_requested: true },
      { state: "scheduled", origin: "planned", schedule_slot_at: undefined },
    ]) expect(says("illegal_transition", existing(over)), JSON.stringify(over)).toBe(wait);
    expect(says("illegal_transition")).toBe(wait);
  });

  it("says the same as the card's other commands about everything else", () => {
    expect(says("locked", { in_the_way: ["item_removed"] })).toBe("That item is no longer in the library. Reload the page.");
    expect(says("insufficient_role", undefined, 403)).toBe("You need to be a member of this workspace to change the date.");
    expect(says("something_new", undefined, 500)).toBe("Could not change the date. Nothing changed. Try again shortly.");
  });
});

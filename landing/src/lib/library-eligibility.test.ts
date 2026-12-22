import { readFileSync } from "fs";
import { describe, expect, it } from "vitest";
import { REASON_CLAUSES, eligibilityCopy, pageCheckCopy, readAccountCheck } from "./library-eligibility";

const answer = {
  id: "photo", eligible: false, reason: null as string | null, in_the_way: [] as string[], overridable: false,
};

describe("what an item says about the checked account", () => {
  it.each([
    [{ eligible: true }, "Can be scheduled."],
    [{ reason: "locked", in_the_way: ["recent"], overridable: true },
      "Schedule will ask first: it was posted on this account recently."],
    [{ reason: "locked", in_the_way: ["reject", "skip"] },
      "Can't be scheduled: it was rejected and it was skipped recently."],
    [{ reason: "live_intent" }, "Can't be scheduled: it is already waiting to post on this account."],
    [{ reason: "source_off" }, "Can't be scheduled: its source is Off."],
    [{ reason: "credential_unavailable" }, "Can't be scheduled: its source's Instagram access needs reconnecting."],
    [{ reason: "credited_excluded" },
      "Can't be scheduled: it credits another account, and its source leaves credited posts out."],
  ])("%o", (given, copy) => {
    expect(eligibilityCopy({ ...answer, ...given })).toBe(copy);
  });

  it.each([{ reason: "something_new" }, { reason: "constructor" }, { reason: "locked", in_the_way: ["something_new"] }])(
    "says no more than the verdict for a code it has no words for: %o", (given) => {
      expect(eligibilityCopy({ ...answer, ...given })).toBe("Can't be scheduled.");
    });

  it("has words only for reasons the database gives", () => {
    const ddl = readFileSync(new URL("../../../src/models/target/ddl/04_functions.sql", import.meta.url), "utf8");
    // The last definition: the one before it only passes its arguments on to this one.
    const relation = ddl.split("CREATE FUNCTION fn_source_asset_suitability(").at(-1)!.split("\n$$;")[0];
    const given = [...relation.matchAll(/'([a-z_]+)'/g)].map(([, code]) => code);
    // The API's own, for an item the relation has no row for.
    expect([...given, "not_found"]).toEqual(expect.arrayContaining(Object.keys(REASON_CLAUSES)));
  });
});

describe("the page's line", () => {
  const can = { ...answer, eligible: true };
  const asks = { ...answer, reason: "locked", in_the_way: ["recent"], overridable: true };

  it.each([
    [{ a: can, b: asks, c: answer, d: asks }, "1 of 4 can be scheduled on Example now, plus 2 after you confirm."],
    [{ a: answer, b: asks }, "0 of 2 can be scheduled on Example now, plus 1 after you confirm."],
    [{ a: can, b: answer }, "1 of 2 can be scheduled on Example now."],
  ])("counts what can go now, and apart from it what Schedule asks about first %#", (answers, copy) => {
    expect(pageCheckCopy(answers, "Example")).toBe(copy);
  });
});

describe("the check's answer", () => {
  it("is kept by item", () => {
    const { id, ...able } = { ...answer, eligible: true };
    expect(readAccountCheck({ ok: true, data: { items: [{ id, ...able }] } })).toEqual({ [id]: able });
  });

  it.each([
    null, {}, { items: null }, { items: [null] }, { items: [{ ...answer, id: 7 }] },
    { items: [{ ...answer, eligible: "yes" }] }, { items: [{ ...answer, reason: "<b>" }] },
    { items: [{ ...answer, in_the_way: "recent" }] }, { items: [{ ...answer, overridable: null }] },
  ])("is not read from a malformed body: %j", (data) => {
    expect(readAccountCheck({ ok: true, data })).toBe("unread");
  });

  it("tells an account no Story can be planned onto from a check that did not finish", () => {
    expect(readAccountCheck({ ok: false, status: 404, error: "http_404" })).toBe("account");
    expect(readAccountCheck({ ok: false, status: 503, error: "http_503" })).toBe("unread");
  });
});

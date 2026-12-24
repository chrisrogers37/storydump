/**
 * The owner area's waitlist (#1723): the read's rows, each row's one action,
 * what stands beside its state, the line over the table, the outcome an
 * admission's answer names, and the line every answer leaves.
 *
 * A read the page cannot trust is null, never `[]`: an empty list would tell
 * the owner no one is waiting. The states, the list's limit and a link's days
 * are the API's, read from its source as `claim/[token]/page.test.tsx` reads
 * the token's shape.
 * AN UNREADABLE SOURCE IS A FAILURE, NEVER A SKIP.
 */

import { readFileSync } from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { afterEach, describe, expect, it } from "vitest";
import type { BffResult } from "./bff";
import {
  ADMIT_OUTCOMES,
  admissionLine,
  admissionOutcome,
  countLine,
  joinedLabel,
  LINK_DAYS,
  LOST_ANSWER,
  rowAction,
  stateDetail,
  STATE_LABELS,
  WAITLIST_COPY,
  WAITLIST_LIMIT,
  WAITLIST_STATES,
  waitlistRows,
  type WaitlistRow,
} from "./ops-waitlist";

/** One of the API's source files, by its path from the repository's root. */
function apiSource(file: string): string {
  const source = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..", file);
  try {
    return readFileSync(source, "utf8");
  } catch (err) {
    throw new Error(`cannot read the API's ${file} at ${source}: ${err}`);
  }
}

/** A row as `GET /api/v1/ops/waitlist` sends it. */
function wire(over: Record<string, unknown> = {}) {
  return {
    email: "person@example.com",
    on_waitlist: true,
    joined_at: "2026-10-12T09:30:00.123456+00:00",
    state: "waiting",
    admitted_at: null,
    emailed_at: null,
    ...over,
  };
}

/** A row as the page reads it. */
const listed = (over: Partial<WaitlistRow> = {}): WaitlistRow => ({
  email: "person@example.com",
  joinedAt: null,
  admittedAt: null,
  emailedAt: null,
  state: "waiting",
  ...over,
});

const envelope = (rows: unknown) => ({ v: 1, kind: "waitlist", data: { rows }, error: null });

describe("the waitlist read", () => {
  it("reads each row's address, its three times and where it stands", () => {
    const rows = waitlistRows(
      envelope([
        wire(),
        wire({
          email: "off@example.com",
          on_waitlist: false,
          joined_at: null,
          state: "emailed",
          admitted_at: "2026-10-13T09:30:00.123456+00:00",
          emailed_at: "2026-10-13T09:31:00.123456+00:00",
        }),
      ]),
    );
    expect(rows).toEqual([
      listed({ joinedAt: "2026-10-12T09:30:00.123456+00:00" }),
      {
        email: "off@example.com",
        joinedAt: null,
        admittedAt: "2026-10-13T09:30:00.123456+00:00",
        emailedAt: "2026-10-13T09:31:00.123456+00:00",
        state: "emailed",
      },
    ]);
  });

  it("is an empty list only when the API answered one", () => {
    expect(waitlistRows(envelope([]))).toEqual([]);
  });

  it.each([
    ["no envelope", null],
    ["no rows", { v: 1, kind: "waitlist", data: {}, error: null }],
    ["rows that are not a list", envelope({})],
    ["a row that is not an object", envelope([wire(), 7])],
    ["a row with no address", envelope([wire({ email: null })])],
    ["a state the page does not know", envelope([wire({ state: "declined" })])],
    ["a day that is not a time", envelope([wire({ joined_at: "yesterday" })])],
    ["a day that is missing", envelope([wire({ joined_at: undefined })])],
    ["a let-in time that is not a time", envelope([wire({ admitted_at: "yesterday" })])],
    ["a let-in time that is missing", envelope([wire({ admitted_at: undefined })])],
    ["an email time that is not a time", envelope([wire({ emailed_at: 7 })])],
    ["an email time that is missing", envelope([wire({ emailed_at: undefined })])],
  ])("is null, never a shorter list, for %s", (_why, body) => {
    expect(waitlistRows(body)).toBeNull();
  });
});

describe("a row", () => {
  it("offers Admit while waiting, Send again once admitted or emailed, and nothing once signed up", () => {
    expect(WAITLIST_STATES.map((state) => [state, rowAction(state)])).toEqual([
      ["waiting", "admit"],
      ["admitted", "resend"],
      ["emailed", "resend"],
      ["signed_up", null],
    ]);
  });

  it("names every state", () => {
    expect(Object.keys(STATE_LABELS).sort()).toEqual([...WAITLIST_STATES].sort());
  });

  it("says the day it joined in UTC, or that it never joined", () => {
    const joined = listed({ joinedAt: "2026-10-12T23:30:00+00:00" });
    expect(joinedLabel(joined)).toBe("Oct 12, 2026");
    expect(joinedLabel({ ...joined, joinedAt: null })).toBe("not on the waitlist");
  });

  it("says the read failed in one fixed sentence", () => {
    expect(WAITLIST_COPY.unreadable).toBe("We couldn't read the waitlist just now.");
  });
});

describe("what stands beside a row's state", () => {
  // Just before and just after midnight UTC, so a zone to either side names another day.
  const LET_IN = "2026-10-12T23:50:00.123456+00:00";
  const EMAILED = "2026-10-13T00:10:00.123456+00:00";
  const now = new Date("2026-10-15T12:00:00Z");

  it.each<[string, Partial<WaitlistRow>, string[]]>([
    ["nothing while it waits", { state: "waiting", joinedAt: LET_IN }, []],
    [
      "since when it is let in, and that no email has gone out",
      { state: "admitted", admittedAt: LET_IN },
      ["let in Oct 12, 2026", "not emailed yet"],
    ],
    [
      "since when it is let in, and when its link ends",
      { state: "emailed", admittedAt: LET_IN, emailedAt: EMAILED },
      ["let in Oct 12, 2026", "link ends Oct 20, 2026"],
    ],
    [
      "since when it is let in, once it has signed up",
      { state: "signed_up", admittedAt: LET_IN, emailedAt: EMAILED },
      ["let in Oct 12, 2026"],
    ],
    ["nothing when it signed up without being let in", { state: "signed_up" }, []],
  ])("says %s", (_what, over, detail) => {
    expect(stateDetail(listed(over), now)).toEqual(detail);
  });

  it("says a link has ended from the moment it stops working", () => {
    const row = listed({ state: "emailed", admittedAt: LET_IN, emailedAt: "2026-10-13T09:30:00Z" });
    expect(stateDetail(row, new Date("2026-10-20T09:29:59.999Z"))).toContain("link ends Oct 20, 2026");
    expect(stateDetail(row, new Date("2026-10-20T09:30:00.000Z"))).toContain("link ended Oct 20, 2026");
  });

  it("keeps the day it was let in when the email goes out again, and moves the link's end", () => {
    const row = listed({ state: "emailed", admittedAt: "2026-10-01T00:10:00Z", emailedAt: "2026-10-14T23:50:00Z" });
    expect(stateDetail(row, now)).toEqual(["let in Oct 1, 2026", "link ends Oct 21, 2026"]);
  });
});

describe("a row's days", () => {
  const zone = process.env.TZ;
  afterEach(() => {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  });

  // Half past ten in UTC: on the first of these clocks it is the next day
  // already, and on the second still the day before.
  it.each(["Pacific/Kiritimati", "Pacific/Pago_Pago"])("are UTC's on a server whose clock is %s's", (clock) => {
    process.env.TZ = clock;
    const at = "2026-10-12T10:30:00.123456+00:00";
    expect(new Date(at).getDate()).not.toBe(12);
    const row = listed({ joinedAt: at, admittedAt: at, emailedAt: at, state: "emailed" });
    expect(joinedLabel(row)).toBe("Oct 12, 2026");
    expect(stateDetail(row, new Date("2026-10-15T12:00:00Z"))).toEqual(["let in Oct 12, 2026", "link ends Oct 19, 2026"]);
  });
});

describe("the line over the table", () => {
  const LET_IN = "2026-10-01T09:30:00Z";

  it("counts who was let in, who of them signed up and who hasn't, and who still waits", () => {
    const rows = [
      listed({ state: "waiting" }),
      listed({ state: "waiting" }),
      listed({ state: "admitted", admittedAt: LET_IN }),
      // Its link has ended. It was let in all the same, and hasn't signed up.
      listed({ state: "emailed", admittedAt: LET_IN, emailedAt: LET_IN }),
      listed({ state: "signed_up", admittedAt: LET_IN, emailedAt: LET_IN }),
      // Signed up without being let in, by an invitation say: in none of the four.
      listed({ state: "signed_up" }),
    ];
    expect(countLine(rows)).toBe("3 let in (1 signed up, 2 not yet) · 2 still waiting");
  });

  it("says that it counts the newest once the API may have left some out", () => {
    const rows = Array.from({ length: 200 }, () => listed());
    expect(countLine(rows)).toBe("Of the newest 200: 0 let in (0 signed up, 0 not yet) · 200 still waiting");
    expect(countLine(rows.slice(1))).toBe("0 let in (0 signed up, 0 not yet) · 199 still waiting");
  });
});

const answered = (outcome: string): BffResult => ({ ok: true, status: 200, data: { outcome } });
const refused = (error: string, status: number): BffResult => ({ ok: false, error, status, body: { error } });

describe("an admission's line", () => {
  it.each([
    [answered("admitted"), "Admitted. Their sign-up email is queued.", true],
    [answered("resent"), "Sent again. The email is queued, and its new link replaces the last.", true],
    [answered("admitted_before"), "Already admitted. Use Send again to email the link again.", true],
    [
      refused("signed_up", 409),
      "Already signed up: an account was created at or holds this address, or its link was used.",
      false,
    ],
    [refused("invalid_email", 400), "That isn't an address an admission can hold.", false],
    [
      refused("not_configured", 503),
      "Can't admit yet: the API has no WEB_APP_URL to build the email's link from.",
      false,
    ],
    [refused("not_ops", 403), "Only the site's operators can admit.", false],
    [
      refused("cross_site", 403),
      "That didn't come from this page, so nothing changed. Reload it and try again.",
      false,
    ],
    [refused("malformed_body", 400), "That didn't go through. Nothing changed — try again.", false],
  ])("is the answer's own (%#)", (result, text, ok) => {
    expect(admissionLine(result)).toEqual({ text, ok });
  });

  it.each([
    ["the route", refused("unauthenticated", 401)],
    ["the API", refused("http_401", 401)],
  ])("says the session was not accepted by %s, and that nothing changed", (_who, result) => {
    const { text, ok } = admissionLine(result);
    expect(ok).toBe(false);
    expect(text).toContain("You are not signed in");
    expect(text).toContain("Nothing changed.");
  });

  it.each([
    ["no answer", refused("unreachable", 0)],
    ["an unreachable API", refused("target_router_unreachable", 503)],
    ["a server error", refused("http_500", 500)],
  ])("after %s, says to look before trying again: it may have gone", (_why, result) => {
    expect(admissionLine(result)).toEqual({ text: LOST_ANSWER, ok: false });
  });

  it("names no outcome it does not know as one it does, and calls it no success", () => {
    expect(admissionLine(answered("toString"))).toEqual({ text: LOST_ANSWER, ok: false });
  });

  it.each([
    ["no outcome", {}],
    ["a null outcome", { outcome: null }],
    ["an empty outcome", { outcome: "" }],
    ["an outcome that is not a string", { outcome: 1 }],
    ["an outcome it does not know", { outcome: "approved" }],
    ["a refusal's reason in a success", { error: "malformed_response" }],
  ])("says a success that names %s could not be confirmed (#1740)", (_why, data) => {
    expect(admissionLine({ ok: true, status: 200, data })).toEqual({ text: LOST_ANSWER, ok: false });
  });

  // Written out, never derived from the module: only the three that leave the
  // address admitted went as asked, however the outcome arrives.
  const WENT_AS_ASKED = {
    admitted: true,
    resent: true,
    admitted_before: true,
    signed_up: false,
    invalid_email: false,
    not_configured: false,
    enrollment_paused: false,
    enrollment_full: false,
    enrollment_stale: false,
    enrollment_forbidden: false,
    enrollment_unavailable: false,
  } as const;

  it("decides every outcome the vocabulary has", () => {
    expect(Object.keys(WENT_AS_ASKED).sort()).toEqual([...ADMIT_OUTCOMES].sort());
  });

  it.each(Object.entries(WENT_AS_ASKED))("says whether %s went as asked: %s", (outcome, ok) => {
    expect(admissionLine(answered(outcome)).ok).toBe(ok);
    expect(admissionLine(answered(outcome)).text).not.toBe(LOST_ANSWER);
  });
});

describe("an admission's outcome", () => {
  it.each([...ADMIT_OUTCOMES])("is %s when the answer names it", (outcome) => {
    expect(admissionOutcome({ outcome })).toBe(outcome);
    expect(admissionOutcome({ outcome, job_id: "j-1" })).toBe(outcome);
  });

  it.each([
    ["no answer", undefined],
    ["null", null],
    ["a list", []],
    ["a list holding an answer", [{ outcome: "admitted" }]],
    ["a list that carries an outcome", Object.assign([], { outcome: "admitted" })],
    ["a bare string naming an outcome", "admitted"],
    ["a number", 7],
    ["true", true],
    ["an empty object", {}],
    ["an empty outcome", { outcome: "" }],
    ["a null outcome", { outcome: null }],
    ["an outcome that is a number", { outcome: 1 }],
    ["an outcome that is a list", { outcome: ["admitted"] }],
    ["an outcome that is an object", { outcome: { admitted: true } }],
    ["an outcome it does not know", { outcome: "approved" }],
    ["a known outcome in capitals", { outcome: "Admitted" }],
    ["toString", { outcome: "toString" }],
    ["constructor", { outcome: "constructor" }],
    ["__proto__", JSON.parse('{"outcome":"__proto__"}')],
  ])("is null for %s", (_why, body) => {
    expect(admissionOutcome(body)).toBeNull();
  });
});

describe("what is the API's to say", () => {
  const ADMISSIONS = "src/services/target/signup_admissions.py";

  it("the states are `_state`'s answers", () => {
    const python = apiSource(ADMISSIONS);
    const body = python.match(/^def _state\([\s\S]*?(?=^\S)/m)?.[0];
    expect(body, "signup_admissions._state").toBeDefined();
    const answers = [...body!.matchAll(/return "([a-z_]+)"/g)].map((m) => m[1]);
    expect(answers.sort()).toEqual([...WAITLIST_STATES].sort());
  });

  it("the list ends at `LIST_LIMIT` rows", () => {
    const limit = apiSource(ADMISSIONS).match(/^LIST_LIMIT = (\d+)$/m)?.[1];
    expect(limit, "signup_admissions.LIST_LIMIT").toBe(String(WAITLIST_LIMIT));
  });

  it("a link works for as many days as `fn_signup_claim` takes it", () => {
    const sql = apiSource("src/models/target/ddl/04_functions.sql");
    const door = sql.match(/^CREATE FUNCTION fn_signup_claim\([\s\S]*?^\$\$;/m)?.[0];
    expect(door, "fn_signup_claim").toBeDefined();
    const days = door!.match(/emailed_at > now\(\) - interval '(\d+) days'/)?.[1];
    expect(days, "fn_signup_claim's interval").toBe(String(LINK_DAYS));
  });
});

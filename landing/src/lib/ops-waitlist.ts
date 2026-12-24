import { callBff, postJson, type BffResult } from "./bff";
import { notAuthenticatedCopy } from "./refusal-copy";
import { formatInZone, instant } from "./zoned-dates";

/**
 * The owner area's waitlist (#1723): what its page reads, server-side
 * (`GET /api/v1/ops/waitlist`), and what its actions post (`POST
 * /api/admissions`, which relays to `POST /api/v1/admissions`). The API
 * decides who may do either (`require_ops`) and what an address is; this
 * module reads its answers.
 */

/** Where a listed address stands: `signup_admissions._state`'s answers (pinned). */
export const WAITLIST_STATES = ["waiting", "admitted", "emailed", "signed_up"] as const;
export type WaitlistState = (typeof WAITLIST_STATES)[number];

/** The most rows a read answers, the newest (`signup_admissions.LIST_LIMIT`, pinned). */
export const WAITLIST_LIMIT = 200;

/** The days an emailed link works, from when its email went out (`fn_signup_claim`, pinned). */
export const LINK_DAYS = 7;

export type WaitlistRow = {
  email: string;
  /** When it joined the waitlist; null for an admission made off it. */
  joinedAt: string | null;
  /** When it was let in; null when it never was, signed up or not. */
  admittedAt: string | null;
  /** When its email last went out, with the link that works; null before the first. */
  emailedAt: string | null;
  state: WaitlistState;
};

function isState(value: unknown): value is WaitlistState {
  return (WAITLIST_STATES as readonly unknown[]).includes(value);
}

/** One of a row's times: an instant, or null for what hasn't happened. */
function isTime(value: unknown): value is string | null {
  return value === null || (typeof value === "string" && !Number.isNaN(instant(value).getTime()));
}

/**
 * The API's waitlist envelope as rows, or null when the answer is not one. A
 * row that cannot be read fails the read whole: a list short of a row would
 * read as complete.
 */
export function waitlistRows(body: unknown): WaitlistRow[] | null {
  const rows = (body as { data?: { rows?: unknown } } | null)?.data?.rows;
  if (!Array.isArray(rows)) return null;
  const out: WaitlistRow[] = [];
  for (const row of rows as unknown[]) {
    const {
      email,
      joined_at: joinedAt,
      admitted_at: admittedAt,
      emailed_at: emailedAt,
      state,
    } = (row ?? {}) as Record<string, unknown>;
    if (typeof email !== "string" || !isState(state)) return null;
    if (!isTime(joinedAt) || !isTime(admittedAt) || !isTime(emailedAt)) return null;
    out.push({ email, joinedAt, admittedAt, emailedAt, state });
  }
  return out;
}

/** A row's one action: Admit a waiting address, Send again an admitted or emailed one, none once it has signed up. */
export function rowAction(state: WaitlistState): "admit" | "resend" | null {
  switch (state) {
    case "waiting":
      return "admit";
    case "admitted":
    case "emailed":
      return "resend";
    case "signed_up":
      return null;
  }
}

export const STATE_LABELS: Record<WaitlistState, string> = {
  waiting: "Waiting",
  admitted: "Admitted",
  emailed: "Emailed",
  signed_up: "Signed up",
};

export const WAITLIST_COPY = {
  title: "Waitlist",
  description: "The waitlist and anyone admitted off it, newest first.",
  unreadable: "We couldn't read the waitlist just now.",
  empty: "No one is on the waitlist yet.",
  clock: "Dates are in UTC.",
  offList: "not on the waitlist",
  admitHeading: "Admit an address",
  admitHint:
    "On the waitlist or not. They're emailed a one-time link to sign up with any Google account.",
  admitLabel: "Email address",
  admit: "Admit",
  admitting: "Admitting…",
  resend: "Send again",
  resending: "Sending…",
} as const;

/**
 * The line over the table: how many of the listed addresses were let in, with
 * how many of those signed up and how many haven't, and how many still wait.
 * An address that signed up without being let in is in none of these. A read
 * that answers its most rows may have left out some older ones, so
 * the line then says what it counts.
 */
export function countLine(rows: readonly WaitlistRow[]): string {
  const letIn = rows.filter((row) => row.admittedAt !== null);
  const signedUp = letIn.filter((row) => row.state === "signed_up").length;
  const waiting = rows.filter((row) => row.state === "waiting").length;
  const counted = rows.length < WAITLIST_LIMIT ? "" : `Of the newest ${WAITLIST_LIMIT}: `;
  return `${counted}${letIn.length} let in (${signedUp} signed up, ${letIn.length - signedUp} not yet) · ${waiting} still waiting`;
}

const DAY: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric" };

/** The day an address joined, in UTC, or that it never did. */
export function joinedLabel(row: WaitlistRow): string {
  return row.joinedAt === null ? WAITLIST_COPY.offList : formatInZone(row.joinedAt, "UTC", DAY);
}

/**
 * What stands beside a row's state: the day it was let in, in UTC, and until
 * it signs up what became of its email, each a part of its own. Nothing for a
 * row that was never let in.
 */
export function stateDetail({ state, admittedAt, emailedAt }: WaitlistRow, now: Date): string[] {
  if (admittedAt === null) return [];
  const letIn = `let in ${formatInZone(admittedAt, "UTC", DAY)}`;
  if (state === "admitted") return [letIn, "not emailed yet"];
  if (state !== "emailed" || emailedAt === null) return [letIn];
  const end = new Date(instant(emailedAt).getTime() + LINK_DAYS * 24 * 60 * 60 * 1000);
  return [letIn, `link ${end <= now ? "ended" : "ends"} ${formatInZone(end, "UTC", DAY)}`];
}

/** The longest address an admission can hold, in characters (`vocabulary.MAX_EMAIL_LENGTH`, pinned). */
export const MAX_EMAIL_CHARS = 254;

/** What admitting an address can come to (`vocabulary.ADMIT_OUTCOMES`, pinned). */
export const ADMIT_OUTCOMES = [
  "admitted",
  "resent",
  "admitted_before",
  "signed_up",
  "invalid_email",
  "not_configured",
  "enrollment_paused",
  "enrollment_full",
  "enrollment_stale",
  "enrollment_forbidden",
  "enrollment_unavailable",
] as const;
type AdmitOutcome = (typeof ADMIT_OUTCOMES)[number];

/** Admit *email*, or with *resend* email it again: one call to this tier's route. */
export function postAdmission(email: string, resend: boolean, expectedRevision?: number): Promise<BffResult> {
  return callBff("/api/admissions", postJson({ email, resend, expected_revision: expectedRevision }));
}

/** The line a control leaves after its answer, and whether it went as asked. */
export type AdmissionLine = { text: string; ok: boolean };

const OUTCOME_LINES: Record<AdmitOutcome, AdmissionLine> = {
  admitted: { text: "Admitted. Their sign-up email is queued.", ok: true },
  resent: { text: "Sent again. The email is queued, and its new link replaces the last.", ok: true },
  admitted_before: { text: "Already admitted. Use Send again to email the link again.", ok: true },
  signed_up: {
    text: "Already signed up: an account was created at or holds this address, or its link was used.",
    ok: false,
  },
  invalid_email: { text: "That isn't an address an admission can hold.", ok: false },
  not_configured: {
    text: "Can't admit yet: the API has no WEB_APP_URL to build the email's link from.",
    ok: false,
  },
  enrollment_paused: { text: "New admissions are paused.", ok: false },
  enrollment_full: { text: "This intake wave is full or closed.", ok: false },
  enrollment_stale: { text: "The intake policy changed. Check the current wave before admitting.", ok: false },
  enrollment_forbidden: { text: "Only the designated owner can admit new people in this wave.", ok: false },
  enrollment_unavailable: { text: "We couldn't confirm intake availability. Reload and try again.", ok: false },
};

/**
 * Not a refusal: the admission may have been made and its email queued, so it
 * says to look before trying again. Two Send agains are two emails. An answer
 * that names no outcome this tier knows says it too (#1740).
 */
export const LOST_ANSWER =
  "We couldn't confirm whether that went through. Reload the page before trying again.";

function isOutcome(value: unknown): value is AdmitOutcome {
  return (ADMIT_OUTCOMES as readonly unknown[]).includes(value);
}

/**
 * The outcome an admission's answer names, or null when it names none this
 * tier knows: the answer must be an object, not null and not a list, whose
 * `outcome` is one of `ADMIT_OUTCOMES` (#1740). The route reads the API's
 * answer through it and the page reads the route's, so an answer that cannot
 * be read is never taken for a success.
 */
export function admissionOutcome(body: unknown): AdmitOutcome | null {
  if (typeof body !== "object" || body === null || Array.isArray(body)) return null;
  const { outcome } = body as { outcome?: unknown };
  return isOutcome(outcome) ? outcome : null;
}

/**
 * The line for one answer of `postAdmission`: the outcome's, or the refusal's.
 * A success that names no outcome this tier knows is no success: like an
 * answer that never came, it says to look before trying again.
 */
export function admissionLine(result: BffResult): AdmissionLine {
  if (result.ok) {
    const outcome = admissionOutcome(result.data);
    return outcome === null ? { text: LOST_ANSWER, ok: false } : OUTCOME_LINES[outcome];
  }
  if (isOutcome(result.error)) return OUTCOME_LINES[result.error];
  if (result.error === "not_ops") return { text: "Only the site's operators can admit.", ok: false };
  if (result.status === 401) return { text: notAuthenticatedCopy("Nothing changed."), ok: false };
  if (result.status === 0 || result.status >= 500) return { text: LOST_ANSWER, ok: false };
  if (result.error === "cross_site") {
    return { text: "That didn't come from this page, so nothing changed. Reload it and try again.", ok: false };
  }
  return { text: "That didn't go through. Nothing changed — try again.", ok: false };
}

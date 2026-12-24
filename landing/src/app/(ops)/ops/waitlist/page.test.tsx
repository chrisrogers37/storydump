/**
 * The owner's waitlist page (#1723): each state's row and its one action, an
 * admission made off the waitlist, the counts and the field above the table,
 * the read that failed, and the 404 on the API's 401, 403 and 404, which is
 * what holds: Next renders the layout and this page in parallel.
 *
 * The page, an async server component, is called directly with the session
 * token and the API stubbed, and rendered to a string (`environment:
 * "node"`), its client controls with it. `notFound` throws, so a 404 cannot
 * pass as a page.
 */

import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  token: "tok-ops" as string | null,
  upstream: null as unknown,
  policy: null as unknown,
  asked: [] as Array<[string, string | null]>,
}));

vi.mock("@/lib/session", async (actual) => ({
  ...(await actual<typeof import("@/lib/session")>()),
  getSessionToken: async () => world.token,
}));
vi.mock("@/lib/target-api", () => ({
  targetFetch: async (path: string, token: string | null) => {
    world.asked.push([path, token]);
    return path === "/ops/enrollment" ? { ok: true, data: world.policy } : world.upstream;
  },
}));
vi.mock("next/navigation", async (original) => ({
  ...(await original<typeof import("next/navigation")>()),
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
  useRouter: () => ({ refresh: () => {} }),
}));

const { default: OpsWaitlistPage } = await import("./page");

const JOINED = "2026-10-12T09:30:00.123456+00:00";
const LET_IN = "2026-10-14T09:30:00.123456+00:00";

/** A row as the API sends it, let in and emailed at *letIn* where its state says it was. */
function row(email: string, state: string, joinedAt: string | null = JOINED, letIn = LET_IN) {
  return {
    email,
    on_waitlist: joinedAt !== null,
    joined_at: joinedAt,
    state,
    admitted_at: state === "waiting" ? null : letIn,
    emailed_at: state === "emailed" || state === "signed_up" ? letIn : null,
  };
}

const listed = (rows: unknown[]) => ({
  ok: true,
  data: { v: 1, kind: "waitlist", data: { rows }, error: null },
});

const ROWS = [
  row("waiting@example.com", "waiting"),
  row("off.list@example.com", "admitted", null),
  row("emailed@example.com", "emailed"),
  row("signed.up@example.com", "signed_up"),
  row("second@example.com", "waiting"),
  row("ended@example.com", "emailed", "2026-09-28T09:30:00+00:00", "2026-10-01T09:30:00+00:00"),
];

const render = async () => renderToString(await OpsWaitlistPage());

/** The table row that holds *email*. */
function rowFor(html: string, email: string): string {
  const found = html.split("<tr").find((segment) => segment.includes(`>${email}<`));
  if (!found) throw new Error(`no row for ${email}`);
  return found;
}

/** A part of a line that stays in one piece. */
const PART = /<span class="whitespace-nowrap">([^<]*)<\/span>/g;

/** The text of each of a row's cells, a bar where one element ends and the next begins; a line's parts are one text. */
const cells = (tr: string) =>
  tr
    .split("<td")
    .slice(1)
    .map((td) =>
      td
        .slice(td.indexOf(">") + 1)
        .replace(/<!-- -->/g, "")
        .replace(PART, "$1")
        .split(/<[^>]*>/)
        .filter(Boolean)
        .join(" | "),
    );

/** The labels of the buttons in a piece of HTML. */
const buttons = (html: string) => [...html.matchAll(/<button[^>]*>(?:<svg[\s\S]*?<\/svg>)?([^<]*)<\/button>/g)].map((m) => m[1]);

afterEach(() => vi.useRealTimers());

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-15T12:00:00Z") });
  world.token = "tok-ops";
  world.upstream = listed(ROWS);
  world.policy = {
    mode: "compatibility", revision: 1, wave: null, limit: null, used: 0, remaining: null,
    closes_at: null, effective_at: JOINED, reason: null,
    admission_state: "open", can_admit: true, actions: [],
  };
  world.asked.length = 0;
});

describe("the waitlist, read", () => {
  it("is read from the API with the session", async () => {
    await render();
    expect(world.asked).toEqual([["/ops/waitlist", "tok-ops"], ["/ops/enrollment", "tok-ops"]]);
  });

  it.each([
    [
      "waiting@example.com",
      "Waiting · joined Oct 12, 2026",
      ["Oct 12, 2026", "Waiting", "Admit"],
    ],
    [
      "off.list@example.com",
      "Admitted · let in Oct 14, 2026 · not emailed yet · not on the waitlist",
      ["not on the waitlist", "Admitted | let in Oct 14, 2026 · not emailed yet", "Send again"],
    ],
    [
      "emailed@example.com",
      "Emailed · let in Oct 14, 2026 · link ends Oct 21, 2026 · joined Oct 12, 2026",
      ["Oct 12, 2026", "Emailed | let in Oct 14, 2026 · link ends Oct 21, 2026", "Send again"],
    ],
    [
      "ended@example.com",
      "Emailed · let in Oct 1, 2026 · link ended Oct 8, 2026 · joined Sep 28, 2026",
      ["Sep 28, 2026", "Emailed | let in Oct 1, 2026 · link ended Oct 8, 2026", "Send again"],
    ],
    [
      "signed.up@example.com",
      "Signed up · let in Oct 14, 2026 · joined Oct 12, 2026",
      ["Oct 12, 2026", "Signed up | let in Oct 14, 2026", ""],
    ],
  ])("lists %s: when it joined, where it stands and its one action", async (email, folded, columns) => {
    // A phone folds the two columns beside the address into one line under it.
    expect(cells(rowFor(await render(), email))).toEqual([`${email} | ${folded}`, ...columns]);
  });

  it("breaks a row's line between its parts, never inside one", async () => {
    const parts = [...rowFor(await render(), "emailed@example.com").matchAll(PART)].map((m) => m[1]);
    expect(parts).toEqual([
      // under the address, on a phone
      "Emailed ·",
      "let in Oct 14, 2026 ·",
      "link ends Oct 21, 2026 ·",
      "joined Oct 12, 2026",
      // under the state, beside it
      "let in Oct 14, 2026 ·",
      "link ends Oct 21, 2026",
    ]);
  });

  it("shows managed capacity, reason, and a responder's pause confirmation", async () => {
    Object.assign(world.policy as object, {
      mode: "managed", revision: 3, wave: "pilot", limit: 4, used: 1, remaining: 3,
      reason: "planned_review", can_admit: false, actions: ["pause"],
    });
    const html = (await render()).replace(/<!-- -->/g, "");
    expect(html).toContain("Revision 3");
    expect(html).toContain("Wave pilot · 3 of 4 spots remaining");
    expect(html).toContain("Last reason: Planned review");
    expect(html).toContain("Confirm this change");
    expect(html).toContain("Pause new admissions");
    expect(html).not.toContain("Open a new wave");
    expect(rowFor(html, "waiting@example.com")).toMatch(/<button[^>]* disabled=""/);
    expect(rowFor(html, "emailed@example.com")).not.toMatch(/<button[^>]* disabled=""/);
  });

  it("offers the paused owner a new wave and an eligible resume", async () => {
    Object.assign(world.policy as object, {
      mode: "paused", revision: 4, wave: "pilot", limit: 4, used: 1, remaining: 3,
      reason: "incident", admission_state: "paused", can_admit: false, actions: ["open", "resume"],
    });
    const html = await render();
    expect(html).toContain("Open a new wave");
    expect(html).toContain("Resume this wave");
    expect(html).toContain("New admission limit");
    expect(html).toContain('name="confirm"');
    expect(rowFor(html, "waiting@example.com")).toMatch(/<button[^>]* disabled=""/);
  });

  it("counts over the table who was let in, who signed up, who hasn't and who still waits", async () => {
    expect(await render()).toContain(">4 let in (1 signed up, 3 not yet) · 2 still waiting<");
  });

  it("says that it counts the newest when the list may be longer", async () => {
    world.upstream = listed(Array.from({ length: 200 }, (_, i) => row(`${i}@example.com`, "waiting")));
    expect(await render()).toContain(">Of the newest 200: 0 let in (0 signed up, 0 not yet) · 200 still waiting<");
  });

  it("says over the table which clock its dates are on", async () => {
    const html = await render();
    const said = html.indexOf(">Dates are in UTC.<");
    expect(said).toBeGreaterThan(-1);
    expect(said).toBeLessThan(html.indexOf("<table"));
  });

  it("puts the field that admits any address above the table, with one field and one button", async () => {
    const html = await render();
    const field = html.slice(html.indexOf("Admit an address"), html.indexOf("<table"));
    expect(html.indexOf("Admit an address")).toBeGreaterThan(-1);
    expect(field.match(/<input/g)).toHaveLength(1);
    expect(buttons(field)).toEqual(["Admit"]);
  });

  it("says when no one is on the waitlist", async () => {
    world.upstream = listed([]);
    const html = await render();
    expect(html).toContain("No one is on the waitlist yet.");
    expect(html).not.toContain("<table");
  });

  it.each([
    ["a server error", { ok: false, status: 500, error: "http_500" }],
    ["an unreachable API", { ok: false, status: 503, error: "target_router_unreachable" }],
    ["an answer that is not the waitlist", { ok: true, data: { v: 1, kind: "waitlist", data: {} } }],
  ])("says the read failed after %s, never an empty list", async (_why, upstream) => {
    world.upstream = upstream;
    const html = await render();
    expect(html).toContain("We couldn&#x27;t read the waitlist just now.");
    expect(html).not.toContain("<table");
    expect(html).not.toContain("No one is on the waitlist");
  });
});

describe("the waitlist, refused", () => {
  it.each([401, 403, 404])("is the site's 404 when the API answers %s", async (status) => {
    world.upstream = { ok: false, status, error: status === 403 ? "not_ops" : `http_${status}` };
    await expect(OpsWaitlistPage()).rejects.toThrow(/^NEXT_NOT_FOUND$/);
  });

  it("is the site's 404 with no session, and asks the API nothing", async () => {
    world.token = null;
    await expect(OpsWaitlistPage()).rejects.toThrow(/^NEXT_NOT_FOUND$/);
    expect(world.asked).toEqual([]);
  });
});

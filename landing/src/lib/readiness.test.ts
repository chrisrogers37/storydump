/**
 * Destination readiness on the overview (#1644): the server's
 * `destinations` and `guidance` read and said, never derived. The fixtures are
 * the mix resource's own shape (`versioned_mix.resource` with
 * `category_mix.destination_projection`), one per case:
 * A-only with B's past posts Off, a handle-only B, a shared Drive folder, an
 * inactive B, every source Off, no source at all, partial coverage beside
 * ready, and an admin beside a member. Protocol 1 keeps row existence.
 * Every handle is synthetic.
 */

import { describe, expect, it } from "vitest";
import { RESOLVED_IN, nextSetupStep } from "./conditions";
import type { DestinationSourceView } from "./source-mix";
import {
  exclusionSentence,
  indexedBackLine,
  overviewSetup,
  parseReadiness,
  readinessStateLabel,
  readinessTone,
  readinessView,
  runwayNotes,
  sourceStatusBadges,
  sourceZeroLine,
  type Readiness,
} from "./readiness";

const A = "55555555-5555-4555-8555-555555555555";
const B = "66666666-6666-4666-8666-666666666666";
const C = "88888888-8888-4888-8888-888888888888";
const IG_A = "22222222-2222-4222-8222-222222222222";
const IG_B = "44444444-4444-4444-8444-444444444444";
const DRIVE = "33333333-3333-4333-8333-333333333333";

function igRow(id: string, handle: string, enabled = true) {
  return {
    source_id: id,
    provider: "instagram_past_posts",
    state: "active",
    origin_account_id: id === IG_A ? A : B,
    origin_handle: handle,
    name: handle,
    enabled,
    ratio: enabled ? "1" : "0",
    target_share: enabled ? "1" : "0",
    media_count: 700,
    indexed: 680,
  };
}

function driveRow(over: Record<string, unknown> = {}) {
  return {
    source_id: DRIVE,
    provider: "gdrive",
    state: "active",
    origin_account_id: null,
    origin_handle: null,
    name: "Event photos",
    enabled: true,
    ratio: "1",
    target_share: "1",
    media_count: 40,
    indexed: null,
    ...over,
  };
}

function source(id: string, over: Record<string, unknown> = {}) {
  return {
    source_id: id,
    assignable: true,
    candidates: 0,
    eligible: 0,
    effective_share: "0",
    exclusions: {},
    indexing: false,
    partial_coverage: false,
    stalled: false,
    needs_reconnect: false,
    oldest_observed_at: null,
    ...over,
  };
}

function destination(account_id: string, handle: string, over: Record<string, unknown> = {}) {
  return {
    account_id,
    handle,
    display_name: null,
    state: "ready",
    tone: "active",
    partial_coverage: false,
    candidates: 124,
    eligible: 3,
    leading_exclusion: null,
    remedy: null,
    sources: [],
    ...over,
  };
}

function mix(rows: unknown[], destinations: unknown[], guidance: unknown) {
  return {
    protocol_version: 2,
    policy_version: 1,
    revision: 8,
    mode: "equal",
    supported_actions: ["reset_equal", "set_enabled", "save_custom"],
    conversion: { state: "complete", kind: "new_equal" },
    past_posts_available: true,
    rows,
    destinations,
    guidance,
    reset_explanation: null,
  };
}

function read(data: unknown): Readiness {
  const readiness = parseReadiness(data);
  if (!readiness) throw new Error("fixture did not parse");
  return readiness;
}

/** A's past-posts source On and ready; B's past-posts source Off; no Drive. */
const A_ONLY_B_OFF = mix(
  [igRow(IG_A, "example_a"), igRow(IG_B, "example_b", false)],
  [
    destination(A, "example_a", { sources: [source(IG_A, { candidates: 124 }), source(IG_B, { assignable: false })] }),
    destination(B, "example_b", {
      state: "no_assignable_source",
      tone: "attention",
      remedy: "enable_history",
      candidates: 0,
      sources: [source(IG_A, { assignable: false }), source(IG_B)],
    }),
  ],
  {
    active: 2,
    ready: 1,
    intentional: null,
    incomplete: [{ account_id: B, state: "no_assignable_source", remedy: "enable_history" }],
  },
);

describe("reading the resource", () => {
  it("reads a protocol-2 answer's readiness, and nothing else", () => {
    const readiness = read(A_ONLY_B_OFF);
    expect(readiness.guidance).toEqual({ active: 2, ready: 1, intentional: null, incomplete: [B] });
    expect(readiness.destinations.map((d) => [d.handle, d.state, d.tone, d.remedy])).toEqual([
      ["example_a", "ready", "active", null],
      ["example_b", "no_assignable_source", "attention", "enable_history"],
    ]);
    expect(parseReadiness({ rows: [] })).toBeNull();
    expect(parseReadiness({ protocol_version: 1, rows: [] })).toBeNull();
    // A protocol-2 answer with no guidance keeps the setup step.
    expect(parseReadiness({ ...A_ONLY_B_OFF, guidance: undefined })).toBeNull();
    expect(parseReadiness({ ...A_ONLY_B_OFF, guidance: { active: 2, ready: 1, intentional: "maybe", incomplete: [] } })).toBeNull();
  });

  it("reads the post named as a possible match, and none it could not show", () => {
    const post = {
      media_item_id: "m1",
      file_name: "Instagram post, slide 2 of 3",
      media_kind: "video",
      has_thumbnail: true,
      thumbnail_version: "g1.3",
      provenance: { provider: "instagram_past_posts", origin_handle: "example_a", original_at: "2020-01-01T00:00:00+00:00" },
    };
    const named = (possible_match: unknown) =>
      read(mix([igRow(IG_A, "example_a")], [destination(A, "example_a", { possible_match })], A_ONLY_B_OFF.guidance))
        .destinations[0].possibleMatch;
    expect(named(post)).toEqual(post);
    expect(named({ ...post, media_kind: "image" })?.media_kind).toBe("image");
    const from = (over: Record<string, unknown>) => ({ ...post, provenance: { ...post.provenance, ...over } });
    // A handle or a day it cannot read is left out, not the post.
    expect(named(from({ origin_handle: 7, original_at: "soon" }))).toEqual(from({ origin_handle: null, original_at: null }));
    for (const unreadable of [
      undefined,
      null,
      "m1",
      {},
      { ...post, media_item_id: 7 },
      { ...post, file_name: null },
      { ...post, has_thumbnail: false },
      { ...post, thumbnail_version: null },
      { ...post, provenance: null },
      from({ provider: "gdrive" }),
    ]) {
      expect(named(unreadable)).toBeNull();
    }
  });

  it("maps the server's tones onto the badge tones through a closed table", () => {
    for (const tone of ["inert", "attention", "progress", "active", "problem"]) {
      expect(readinessTone(tone)).toBe(tone);
    }
    expect(readinessTone("green")).toBe("attention");
    expect(readinessTone(undefined)).toBe("attention");
    expect(readinessStateLabel("indexing")).toBe("Indexing");
    expect(readinessStateLabel("launching")).toBe("Unknown state");
  });
});

describe("the guidance, for an admin and for a member", () => {
  it("A-only with B's past posts Off: B needs its history enabled, and one ready account does not finish setup", () => {
    const view = readinessView(read(A_ONLY_B_OFF), { isAdmin: true })!;
    expect(view.title).toBe("1 of 2 accounts ready");
    expect(view.intentional).toBe(false);
    expect(view.lines).toEqual([
      {
        key: B,
        name: "@example_b",
        badges: [{ label: "No source", tone: "attention" }],
        detail: "@example_b's past posts are Off, and no Google Drive folder is on.",
        coverage: null,
        action: { href: RESOLVED_IN.mix.href, label: "Turn on @example_b's past posts" },
        ask: null,
      },
    ]);
    const member = readinessView(read(A_ONLY_B_OFF), { isAdmin: false })!;
    expect(member.lines[0].action).toBeNull();
    expect(member.lines[0].ask).toBe("Ask an admin to enable @example_b's past posts or add a Drive folder.");
  });

  it("a handle-only B needs a connection, and the remedy opens Accounts", () => {
    const data = mix(
      [igRow(IG_A, "example_a")],
      [
        destination(A, "example_a"),
        destination(B, "example_b", { state: "needs_connection", tone: "attention", remedy: "connect", candidates: 0 }),
      ],
      { active: 2, ready: 1, intentional: null, incomplete: [{ account_id: B, state: "needs_connection", remedy: "connect" }] },
    );
    const [line] = readinessView(read(data), { isAdmin: true })!.lines;
    expect(line.badges).toEqual([{ label: "Not connected", tone: "attention" }]);
    expect(line.action).toEqual({ href: RESOLVED_IN.accounts.href, label: "Connect @example_b" });
    expect(readinessView(read(data), { isAdmin: false })!.lines[0].ask).toBe("Ask an admin to connect @example_b.");
  });

  it("an enabled shared Drive folder with matching posts makes both ready: nothing to say", () => {
    const data = mix(
      [driveRow()],
      [
        destination(A, "example_a", { sources: [source(DRIVE, { candidates: 12 })] }),
        destination(B, "example_b", { sources: [source(DRIVE, { candidates: 12 })] }),
      ],
      { active: 2, ready: 2, intentional: null, incomplete: [] },
    );
    expect(readinessView(read(data), { isAdmin: true })).toBeNull();
    expect(overviewSetup(read(data), { accounts: [{}, {}], sources: [] }, { isAdmin: true })).toEqual({
      setupStep: null,
      readiness: null,
    });
  });

  it("an inactive B is left out of the count and the list", () => {
    const data = mix(
      [igRow(IG_A, "example_a")],
      [
        destination(A, "example_a", { state: "indexing", tone: "progress", candidates: 0 }),
        destination(B, "example_b", { state: "inactive", tone: "inert", candidates: 0 }),
      ],
      { active: 1, ready: 0, intentional: null, incomplete: [{ account_id: A, state: "indexing", remedy: null }] },
    );
    const view = readinessView(read(data), { isAdmin: true })!;
    expect(view.title).toBe("0 of 1 account ready");
    expect(view.lines.map((l) => l.name)).toEqual(["@example_a"]);
    // Indexing is progress, with no remedy to press.
    expect(view.lines[0].badges).toEqual([{ label: "Indexing", tone: "progress" }]);
    expect(view.lines[0].action).toBeNull();
  });

  it("every source Off is an intentional state: a choice with an optional control, no setup pressure", () => {
    const data = mix(
      [igRow(IG_A, "example_a", false), driveRow({ enabled: false, ratio: "0", target_share: "0" })],
      [
        destination(A, "example_a", { state: "sources_off", tone: "inert", candidates: 0 }),
        destination(B, "example_b", { state: "sources_off", tone: "inert", candidates: 0 }),
      ],
      { active: 2, ready: 0, intentional: "all_sources_off", incomplete: [] },
    );
    const admin = readinessView(read(data), { isAdmin: true })!;
    expect(admin).toEqual({
      intentional: true,
      title: "Every source is Off",
      detail: "Nothing is drawn while every source is Off. Turn one on in Posting mix whenever you want posts again.",
      action: { href: RESOLVED_IN.mix.href, label: "Open Posting mix" },
      lines: [],
    });
    expect(readinessView(read(data), { isAdmin: false })).toEqual({
      ...admin,
      detail: "Nothing is drawn while every source is Off. An admin can turn one on in Posting mix.",
      action: null,
    });
    expect(JSON.stringify(admin)).not.toMatch(/get started|set up your/i);
  });

  it("every account inactive is intentional too", () => {
    const data = mix(
      [driveRow()],
      [destination(A, "example_a", { state: "inactive", tone: "inert" })],
      { active: 0, ready: 0, intentional: "all_inactive", incomplete: [] },
    );
    const view = readinessView(read(data), { isAdmin: true })!;
    expect(view.title).toBe("Every account is inactive");
    expect(view.action).toEqual({ href: RESOLVED_IN.accounts.href, label: "Open Connections" });
  });

  it("no source at all is setup, not a choice: add a Drive folder, in the server's order", () => {
    const data = mix(
      [],
      [
        destination(A, "example_a", { state: "no_assignable_source", tone: "attention", remedy: "add_source", candidates: 0 }),
        destination(C, "example_c", { state: "needs_connection", tone: "attention", remedy: "connect", candidates: 0 }),
      ],
      {
        active: 2,
        ready: 0,
        intentional: null,
        incomplete: [
          { account_id: C, state: "needs_connection", remedy: "connect" },
          { account_id: A, state: "no_assignable_source", remedy: "add_source" },
        ],
      },
    );
    const view = readinessView(read(data), { isAdmin: true })!;
    expect(view.intentional).toBe(false);
    expect(view.lines.map((l) => [l.name, l.action])).toEqual([
      ["@example_c", { href: RESOLVED_IN.accounts.href, label: "Connect @example_c" }],
      ["@example_a", { href: RESOLVED_IN.integrations.href, label: "Add a Drive folder for @example_a" }],
    ]);
    expect(view.lines[1].detail).toBe("@example_a has nothing to post from yet.");
  });

  it("partial coverage is its own badge beside ready, with the oldest post as evidence only", () => {
    const data = mix(
      [igRow(IG_A, "example_a")],
      [
        destination(A, "example_a", {
          partial_coverage: true,
          sources: [source(IG_A, { candidates: 124, partial_coverage: true, oldest_observed_at: "2024-03-03T09:00:00+00:00" })],
        }),
      ],
      { active: 1, ready: 1, intentional: null, incomplete: [] },
    );
    const view = readinessView(read(data), { isAdmin: true })!;
    expect(view.title).toBe("1 of 1 account ready");
    expect(view.lines).toEqual([
      {
        key: A,
        name: "@example_a",
        badges: [
          { label: "Ready", tone: "active" },
          { label: "Partial coverage", tone: "attention" },
        ],
        detail: "124 matching posts. Media is checked when used. Not every past post is indexed yet.",
        coverage: "Oldest post indexed so far: March 3, 2024.",
        action: null,
        ask: null,
      },
    ]);
    // No percentage, and no claim that the history is complete.
    expect(JSON.stringify(view)).not.toMatch(/%|all (of )?your past posts|fully indexed|complete/i);
  });

  it("says what is left out so far while indexing, and leads with it when nothing matches", () => {
    const leading = { reason: "too_recent", count: 42 };
    const indexing = mix(
      [igRow(IG_A, "example_a")],
      [destination(A, "example_a", { state: "indexing", tone: "progress", candidates: 0, leading_exclusion: leading })],
      { active: 1, ready: 0, intentional: null, incomplete: [{ account_id: A, state: "indexing", remedy: null }] },
    );
    expect(readinessView(read(indexing), { isAdmin: true })!.lines[0].detail).toBe(
      "Indexing @example_a's past posts. Matching posts appear as indexing continues. So far, 42 items are left out because they are newer than the minimum age.",
    );
    const none = mix(
      [igRow(IG_A, "example_a")],
      [destination(A, "example_a", { state: "zero_eligible", tone: "attention", remedy: "review_policy", candidates: 0, leading_exclusion: leading })],
      { active: 1, ready: 0, intentional: null, incomplete: [{ account_id: A, state: "zero_eligible", remedy: "review_policy" }] },
    );
    const [line] = readinessView(read(none), { isAdmin: true })!.lines;
    expect(line.detail).toMatch(/^No posts match for @example_a yet\. 42 items are left out because they are newer than the minimum age\./);
    expect(line.action).toEqual({ href: RESOLVED_IN.mix.href, label: "Review @example_a's past-posts settings" });
  });

  const FOLDER = { href: RESOLVED_IN.integrations.href, label: "Add a Drive folder" };

  it("offers a younger minimum age and a folder while posts only have to get older", () => {
    const over = { remedy: "review_policy", leading_exclusion: { reason: "too_recent", count: 42 } };
    const recent = zero([igRow(IG_A, "example_a")], over, { first_old_enough_on: "2027-03-04" });
    const [admin] = readinessView(recent, { isAdmin: true })!.lines;
    expect(admin.detail).toMatch(/on March 4, 2027\. To get a Story sooner, lower the minimum age or add a Google Drive folder\.$/);
    expect([admin.action?.label, admin.also]).toEqual(["Review @example_a's past-posts settings", FOLDER]);
    // A member is told whom to ask, and gets no button to a page that refuses them.
    const [member] = readinessView(recent, { isAdmin: false })!.lines;
    expect(member).toMatchObject({ action: null, ask: "Ask an admin to review @example_a's past-posts settings or add a Drive folder." });
    expect(JSON.stringify(member)).not.toMatch(/sooner|"also"/);
    // With a folder, on or Off, and for another reason, the settings alone are the way.
    for (const other of [
      zero([driveRow(), igRow(IG_A, "example_a")], over),
      zero([driveRow({ enabled: false }), igRow(IG_A, "example_a")], over),
      zero([igRow(IG_A, "example_a")], { ...over, leading_exclusion: { reason: "credited_excluded", count: 42 } }),
    ]) {
      expect(JSON.stringify(readinessView(other, { isAdmin: true }))).not.toMatch(/sooner|"also"/);
      expect(readinessView(other, { isAdmin: false })!.lines[0].ask).toBe("Ask an admin to review @example_a's past-posts settings.");
    }
  });

  it("says the day the next one is free once everything was used, and the way not to wait", () => {
    const over = { remedy: null, leading_exclusion: { reason: "locked", count: 22 }, next_free_on: "2027-01-25" };
    const said =
      `Nothing is free for @example_a right now. The next one is free on January 25, 2027. ${exclusionSentence(over.leading_exclusion)}`;
    const used = zero([igRow(IG_A, "example_a")], over);
    const [admin] = readinessView(used, { isAdmin: true })!.lines;
    expect(admin.detail).toBe(`${said} To go on sooner, add a Google Drive folder.`);
    expect([admin.action?.label, admin.also]).toEqual(["Open the Library", FOLDER]);
    expect(runwayNotes(used)[A]).toBe(said);
    // No button for a member, and none where a folder is there already.
    for (const [view, isAdmin] of [[used, false], [zero([driveRow(), igRow(IG_A, "example_a")], over), true]] as const) {
      const [line] = readinessView(view, { isAdmin })!.lines;
      expect(line.detail).toBe(said);
      expect(line.also).toBeUndefined();
    }
    // Whatever leaves out the most, the day is the next one's, and it is the only one named.
    const young = zero(
      [igRow(IG_A, "example_a")],
      { ...over, remedy: "review_policy", leading_exclusion: { reason: "too_recent", count: 40 } },
      { first_old_enough_on: "2027-03-04" },
    );
    expect(readinessView(young, { isAdmin: true })!.lines[0].detail).toBe(
      "Nothing is free for @example_a right now. The next one is free on January 25, 2027. " +
      "40 items are left out because they are newer than the minimum age. " +
      "To get a Story sooner, lower the minimum age or add a Google Drive folder.",
    );
    for (const next_free_on of [undefined, null, "", "soon", 20270125]) {
      const [line] = readinessView(zero([igRow(IG_A, "example_a")], { ...over, next_free_on }), { isAdmin: true })!.lines;
      expect(line.detail).toBe(`No posts match for @example_a yet. ${exclusionSentence(over.leading_exclusion)}`);
      expect(line.also).toBeUndefined();
    }
  });

  it("says that there are no past posts only once they were all read", () => {
    const row = [igRow(IG_A, "example_a")];
    const none = zero(row, { remedy: "add_source" });
    expect(readinessView(none, { isAdmin: true })!.lines[0]).toMatchObject({
      detail: "@example_a has no past posts to reuse.", action: { ...FOLDER, label: "Add a Drive folder for @example_a" },
    });
    expect(runwayNotes(none)[A]).toBe("@example_a has no past posts to reuse.");
    for (const some of [
      zero(row, { partial_coverage: true }),
      zero(row, { leading_exclusion: { reason: "locked", count: 1 } }),
      zero(row, {}, { oldest_observed_at: "2026-12-01T00:00:00Z" }),
      zero([driveRow(), ...row], {}),
    ]) {
      expect(readinessView(some, { isAdmin: true })!.lines[0].detail).toMatch(/^No posts match for @example_a yet\./);
    }
  });

  /** A with nothing that matches, drawing on `rows`, each with its entry's facts. */
  function zero(rows: { source_id: string }[], over: Record<string, unknown>, entry: Record<string, unknown> = {}) {
    return read(
      mix(
        rows,
        [
          destination(A, "example_a", {
            state: "zero_eligible",
            tone: "attention",
            candidates: 0,
            sources: rows.map((row) => source(row.source_id, entry)),
            ...over,
          }),
        ],
        { active: 1, ready: 0, intentional: null, incomplete: [{ account_id: A, state: "zero_eligible", remedy: null }] },
      ),
    );
  }

  it("says the day the first post is old enough, as the API's own calendar day", () => {
    const over = { remedy: "review_policy", leading_exclusion: { reason: "too_recent", count: 9 } };
    const detail =
      "No posts match for @example_a yet. 9 items are left out because they are newer than the minimum age. " +
      "The first one is old enough to match on March 4, 2027.";
    const day = { first_old_enough_on: "2027-03-04" };
    const dated = zero([driveRow(), igRow(IG_A, "example_a")], over, day);
    expect(readinessView(dated, { isAdmin: true })!.lines[0].detail).toBe(detail);
    expect(runwayNotes(dated)[A]).toBe(detail);
    // The earliest day of the sources it draws on.
    const two = [source(IG_A, { first_old_enough_on: "2027-03-09" }), source(IG_B, day)];
    const both = zero([igRow(IG_A, "example_a"), igRow(IG_B, "example_b")], { ...over, sources: two });
    expect(readinessView(both, { isAdmin: false })!.lines[0].detail).toBe(detail);
    const undated = [
      ...[undefined, null, "", "soon", 20270304].map((first_old_enough_on) =>
        zero([igRow(IG_A, "example_a")], over, { first_old_enough_on }),
      ),
      // Beside another reason it would read as the day that one ends.
      zero([igRow(IG_A, "example_a")], { leading_exclusion: { reason: "locked", count: 9 } }, day),
      // A source that is Off, and one that serves another account.
      zero([igRow(IG_A, "example_a", false)], over, day),
      zero([igRow(IG_B, "example_b")], over, { ...day, assignable: false }),
    ];
    for (const readiness of undated) {
      expect(readinessView(readiness, { isAdmin: true })!.lines[0].detail).not.toContain("old enough");
    }
  });

  it.each([
    ["locked", { href: "/dashboard/media", label: "Open the Library" }],
    ["live_intent", { href: RESOLVED_IN.queue.href, label: "Open Queue" }],
  ])("opens the page where %s posts are dealt with, for every member", (reason, action) => {
    const readiness = zero([driveRow()], { leading_exclusion: { reason, count: 3 } });
    for (const isAdmin of [true, false]) {
      expect(readinessView(readiness, { isAdmin })!.lines[0]).toMatchObject({ action, ask: null });
    }
    // An account with matches has nothing to go and deal with.
    const ready = zero([driveRow()], {
      state: "ready", tone: "active", candidates: 5, partial_coverage: true, leading_exclusion: { reason, count: 3 },
    });
    expect(readinessView(ready, { isAdmin: true })!.lines[0].action).toBeNull();
  });

  it("asks for something to post from: the folder it has, or a first one", () => {
    const connections = RESOLVED_IN.integrations.href;
    const withFolder = zero([driveRow()], { remedy: "add_source" });
    const [admin] = readinessView(withFolder, { isAdmin: true })!.lines;
    expect([admin.detail, admin.action]).toEqual([
      "No posts match for @example_a yet.",
      { href: connections, label: "Check @example_a's Drive folder" },
    ]);
    expect(readinessView(withFolder, { isAdmin: false })!.lines[0]).toMatchObject({
      action: null,
      ask: "Ask an admin to check @example_a's Drive folder.",
    });
    const without = zero([igRow(IG_A, "example_a")], { remedy: "add_source" });
    expect(readinessView(without, { isAdmin: true })!.lines[0].action).toEqual({
      href: connections,
      label: "Add a Drive folder for @example_a",
    });
    expect(readinessView(without, { isAdmin: false })!.lines[0].ask).toBe(
      "Ask an admin to add a Drive folder for @example_a.",
    );
  });

  /** The line of one account the server says to retry, over the sources it draws on. */
  const retryLine = (state: "stalled" | "error", rows: { source_id: string }[], isAdmin = true) =>
    readinessView(zero(rows, { state, tone: "problem", remedy: "retry" }), { isAdmin })!.lines[0];
  const stoppedFolder = driveRow({ state: "error" });

  it("sends a retry where the stopped source is: Drive to Integrations, past posts to Posting mix", () => {
    const stoppedPosts = { ...igRow(IG_A, "example_a"), state: "error" };
    expect(retryLine("error", [stoppedPosts]).action).toEqual({ href: RESOLVED_IN.mix.href, label: "Check @example_a's past posts" });
    expect(retryLine("error", [stoppedPosts], false).ask).toBe("Ask an admin to check the source @example_a posts from.");
    expect(retryLine("error", [stoppedFolder]).action).toEqual({
      href: RESOLVED_IN.integrations.href,
      label: "Check @example_a's Drive folder",
    });
  });

  it.each([true, false])("says when a stalled scan runs again, and sends nobody to it (admin: %s)", (isAdmin) => {
    expect(retryLine("stalled", [igRow(IG_A, "example_a")], isAdmin)).toMatchObject({
      badges: [{ label: "Indexing stalled", tone: "problem" }],
      detail: "Indexing @example_a's past posts has stalled. Storydump tries again within a day.",
      action: null,
      ask: null,
    });
  });

  it("still sends someone to a Drive folder that stopped beside a stalled scan", () => {
    const sources = [igRow(IG_A, "example_a"), stoppedFolder];
    expect(retryLine("stalled", sources).action?.label).toBe("Check @example_a's Drive folder");
    expect(retryLine("stalled", sources, false).ask).toBe("Ask an admin to check the source @example_a posts from.");
  });

  it("names an unknown exclusion plainly rather than inventing a cause", () => {
    expect(exclusionSentence({ reason: "something_new", count: 1 })).toBe(
      "1 item is left out because they cannot be used right now.",
    );
  });
});

describe("the switch between the two protocols", () => {
  const progress = { accounts: [{}], sources: [] };

  it("keeps row existence for protocol 1, and for an API that predates the field", () => {
    for (const data of [{ rows: [] }, { protocol_version: 1, rows: [] }, { ...A_ONLY_B_OFF, guidance: null }]) {
      const { setupStep, readiness } = overviewSetup(parseReadiness(data), progress, { isAdmin: true });
      expect(readiness).toBeNull();
      expect(setupStep).toEqual(nextSetupStep(progress));
      expect(setupStep?.title).toBe("Connect Google Drive and pick a folder");
    }
  });

  it("guides a converted workspace by readiness: no Drive step where an account's own past posts serve", () => {
    const { setupStep, readiness } = overviewSetup(read(A_ONLY_B_OFF), progress, { isAdmin: true });
    expect(setupStep).toBeNull();
    expect(readiness).toEqual(readinessView(read(A_ONLY_B_OFF), { isAdmin: true }));
  });

  it("asks a converted workspace with no account for one, and counts no Drive step after it", () => {
    const empty = mix([driveRow()], [], { active: 0, ready: 0, intentional: null, incomplete: [] });
    const setup = (isAdmin: boolean) => overviewSetup(read(empty), { accounts: [], sources: [] }, { isAdmin });
    expect(setup(true)).toEqual({
      setupStep: {
        title: "Connect your Instagram account to get started",
        detail: "That's the account your Stories will be posted to.",
        ...RESOLVED_IN.accounts,
      },
      readiness: null,
    });
    expect(setup(false).setupStep).toEqual({
      title: "Waiting on an admin to connect Instagram",
      detail: "That's the account your Stories will be posted to.",
    });
  });
});

describe("runwayNotes", () => {
  it("explains every account that is not ready, and no other", () => {
    expect(runwayNotes(read(A_ONLY_B_OFF))).toEqual({
      [B]: "@example_b's past posts are Off, and no Google Drive folder is on.",
    });
    expect(runwayNotes(null)).toEqual({});
  });
});

describe("a source's own status on the Posting mix, as the viewed account's entry sent it", () => {
  /** A destination's entry for a source with none of the progress facts sent. */
  const view = (over: Partial<DestinationSourceView> = {}): DestinationSourceView => ({
    sourceId: IG_A,
    assignable: true,
    candidates: 124,
    effectiveShare: "1",
    indexing: null,
    partialCoverage: null,
    stalled: null,
    needsReconnect: null,
    oldestObservedAt: null,
    ...over,
  });

  it("draws one badge per fact, in the destination badges' own words and tones", () => {
    expect(sourceStatusBadges(view({ indexing: true }))).toEqual([{ label: "Indexing", tone: "progress" }]);
    expect(sourceStatusBadges(view({ stalled: true }))).toEqual([{ label: "Indexing stalled", tone: "problem" }]);
    expect(sourceStatusBadges(view({ needsReconnect: true }))).toEqual([
      { label: "Reconnect needed", tone: "attention" },
    ]);
    expect(sourceStatusBadges(view({ partialCoverage: true }))).toEqual([
      { label: "Partial coverage", tone: "attention" },
    ]);
  });

  it("uses the words the overview's badges use for the same states", () => {
    for (const [status, state] of [
      ["indexing", "indexing"],
      ["stalled", "stalled"],
      ["needsReconnect", "needs_reconnect"],
    ] as const) {
      const [badge] = sourceStatusBadges(view({ [status]: true }));
      expect(badge.label, status).toBe(readinessStateLabel(state));
    }
  });

  it("draws partial coverage beside the status, since it is a separate fact", () => {
    expect(sourceStatusBadges(view({ indexing: true, partialCoverage: true }))).toEqual([
      { label: "Indexing", tone: "progress" },
      { label: "Partial coverage", tone: "attention" },
    ]);
  });

  it("draws the one status that says most, never a contradicting pair", () => {
    // Stalled is indexing past its budget: the API sends both, and "Indexing"
    // beside "Indexing stalled" would say two things about one source.
    expect(sourceStatusBadges(view({ indexing: true, stalled: true }))).toEqual([
      { label: "Indexing stalled", tone: "problem" },
    ]);
    // A source that needs reconnecting is not progressing until it does.
    expect(sourceStatusBadges(view({ indexing: true, stalled: true, needsReconnect: true }))).toEqual([
      { label: "Reconnect needed", tone: "attention" },
    ]);
    expect(sourceStatusBadges(view({ stalled: true, needsReconnect: true, partialCoverage: true }))).toEqual([
      { label: "Reconnect needed", tone: "attention" },
      { label: "Partial coverage", tone: "attention" },
    ]);
  });

  it("draws nothing for a fact that is false, was not sent, or has no account to be viewed for", () => {
    expect(
      sourceStatusBadges(
        view({ indexing: false, partialCoverage: false, stalled: false, needsReconnect: false }),
      ),
    ).toEqual([]);
    // Nothing is worked out from what else the entry says: zero matching posts
    // and a share of 0 are not "indexing".
    expect(sourceStatusBadges(view({ candidates: 0, effectiveShare: "0", assignable: false }))).toEqual([]);
    expect(sourceStatusBadges(view())).toEqual([]);
    expect(sourceStatusBadges(null)).toEqual([]);
  });

  it("says how far back the index reaches, on UTC's clock, and nothing more", () => {
    expect(indexedBackLine(view({ oldestObservedAt: "2020-03-15T10:00:00+00:00" }))).toBe(
      "Indexed back to March 15, 2020",
    );
    // The day is UTC's, so a post at 23:30 UTC the night before is that day, wherever it is read.
    expect(indexedBackLine(view({ oldestObservedAt: "2020-03-14T23:30:00+00:00" }))).toBe(
      "Indexed back to March 14, 2020",
    );
    const line = indexedBackLine(view({ oldestObservedAt: "2020-03-15T10:00:00+00:00" }))!;
    expect(line).not.toMatch(/all|complete|full|history|%|progress/i);
  });

  it("says why it has nothing for the viewed account, and the day that ends", () => {
    const leadingExclusion = { reason: "too_recent", count: 7 };
    const why = "7 items are left out because they are newer than the minimum age.";
    expect(sourceZeroLine(view({ candidates: 0, leadingExclusion }))).toBe(why);
    expect(sourceZeroLine(view({ candidates: 0, leadingExclusion, firstOldEnoughOn: "2027-03-04" }))).toBe(
      `${why} The first one is old enough to match on March 4, 2027.`,
    );
    expect(sourceZeroLine(view({ candidates: 0, leadingExclusion, indexing: true }))).toBe(`So far, ${why}`);
    // Something matches, nothing is left out, or there is no count to go by.
    expect(sourceZeroLine(view({ candidates: 1, leadingExclusion }))).toBeNull();
    expect(sourceZeroLine(view({ candidates: null, leadingExclusion }))).toBeNull();
    expect(sourceZeroLine(view({ candidates: 0 }))).toBeNull();
    expect(sourceZeroLine(null)).toBeNull();
  });

  it("says nothing without evidence of how far back it reaches", () => {
    expect(indexedBackLine(view())).toBeNull();
    expect(indexedBackLine(view({ oldestObservedAt: "not a time" }))).toBeNull();
    expect(indexedBackLine(null)).toBeNull();
  });
});

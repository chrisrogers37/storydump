/**
 * Which Posting mix card the settings page draws.
 *
 * The category-mix read says which protocol the workspace's mix speaks, and the
 * page picks the card by that and by nothing else: `SourceMixCard` for protocol
 * 2, the protocol-1 `CategoryWeightsCard` for protocol 1 and
 * for an API that predates the field, and NEITHER editor for a protocol this
 * page does not know, since a card that wrote a mix in a shape the API does not
 * take would be refused, or worse, taken for another one.
 *
 * Two properties of the protocol-2 branch are the design, not details. The card
 * is not keyed on the rows: a refresh after a conflict hands it the new read
 * without remounting it, and a key would throw away the draft the conflict
 * kept. And an unreadable protocol-2 read still draws that card (which says the
 * mix could not be loaded) rather than falling back to the protocol-1 card,
 * whose save would write the wrong shape.
 *
 * As in `invite-admin-gate.test.tsx`, the page, an async server component, is
 * called directly with its doors mocked and the returned element tree is read
 * without rendering it.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { isValidElement, type ReactElement, type ReactNode } from "react";

const { workspaceFetch, viewer, mixRead } = vi.hoisted(() => ({
  workspaceFetch: vi.fn(),
  viewer: { role: "admin", statsAvailable: true },
  mixRead: { current: undefined as unknown },
}));

vi.mock("@/lib/page-guards", () => ({
  requireWorkspacePage: async () => ({
    workspaceId: "ws-1",
    context: { userId: "u-1", workspaceId: "ws-1", name: "WS", role: viewer.role, state: "active" },
    session: {
      userId: "u-1",
      workspaces: [{ id: "ws-1", name: "WS", role: viewer.role, state: "active" }],
    },
  }),
}));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session")>()),
  getSessionToken: async () => "tok",
}));

import SettingsPage from "./page";
import { OwnerStopScope } from "@/components/dashboard/settings/owner-connections";
import { MixDrafts } from "@/components/dashboard/settings/mix-drafts";
import { SettingsEditorReads } from "@/components/dashboard/settings/editor-read-state";
import { CategoryWeightsCard } from "@/components/dashboard/settings/category-weights-card";
import { ScrollToHash } from "@/components/dashboard/scroll-to-hash";
import { IntegrationsTab } from "@/components/dashboard/settings/integrations-tab";
import { SourceMixCard } from "@/components/dashboard/settings/source-mix-card";
import { RESOLVED_IN } from "@/lib/conditions";
import { POSTING_MIX_ID } from "@/lib/fragment-scroll";
import { parseSourceMix } from "@/lib/source-mix";

/**
 * Every element in a returned tree. It also enters element-valued props: the
 * card reaches the page's tree as `GeneralTab`'s `categoryMix` prop, not as a
 * child.
 */
function* walk(node: ReactNode): Generator<ReactElement> {
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  if (!isValidElement(node)) return;
  yield node;
  for (const value of Object.values(node.props as Record<string, unknown>)) {
    if (isValidElement(value) || Array.isArray(value)) yield* walk(value as ReactNode);
  }
}

const ok = (data: unknown) => ({ ok: true, data });

const SOURCE = "22222222-2222-4222-8222-222222222222";

/** The protocol-1 read: folders weighed as explicit, Automatic or Off. */
const LEGACY_ROWS = [
  {
    source_id: SOURCE,
    provider: "gdrive",
    name: "Event photos",
    state: "active",
    media_count: 12,
    ratio: 0.5,
    effective: 50,
  },
];

/** The protocol-2 read, as far as the page needs it to be one the card can read. */
const CONVERTED = {
  protocol_version: 2,
  revision: 8,
  mode: "equal",
  supported_actions: ["reset_equal", "set_enabled", "save_custom"],
  conversion: { state: "complete", kind: "new_equal" },
  rows: [
    {
      source_id: SOURCE,
      provider: "gdrive",
      name: "Event photos",
      state: "active",
      enabled: true,
      ratio: "1",
      target_share: "1",
    },
  ],
  destinations: [],
};

/** Answer each read by its path; the Posting mix's read is the one under test. */
function answer(path: string) {
  switch (path) {
    case "":
      return ok({ id: "ws-1", name: "WS", state: "active", tz: "UTC" });
    case "accounts":
      return ok({ accounts: [] });
    case "sources":
      return ok({ sources: [] });
    case "bindings":
      return ok({ bindings: [] });
    case "members":
      return ok({ members: [] });
    case "stats":
      if (!viewer.statsAvailable) return { ok: false, status: 503 };
      return ok({ intents_by_state: {}, media_by_state: {}, posts_by_day: [], accounts: 0, sources: 0 });
    case "drive":
      return ok({ drive: null });
    case "category-mix":
      return mixRead.current;
    case "tokens":
      return ok({ tokens: [] });
    case "invitations":
      return ok({ invitations: [] });
  }
  return { ok: false, status: 404, error: "http_404" };
}

async function draw(read: unknown, role = "admin") {
  viewer.role = role;
  mixRead.current = read;
  const account = await SettingsPage({ searchParams: Promise.resolve({}) });
  expect(account.type).toBe(OwnerStopScope);
  expect(account.key).toBe("u-1");
  expect(account.props.userId).toBe("u-1");
  const tree = account.props.children;
  // Match the initial render. The page also passes the editor subtree on
  // failed refreshes so that already mounted drafts can be held in place.
  const mix = tree.props.children.props.children;
  expect(mix.type).toBe(MixDrafts);
  if (!viewer.statsAvailable) expect(mix.props).toMatchObject({ source: null, legacy: null });
  const reads = mix.props.children;
  expect(reads.type).toBe(SettingsEditorReads);
  expect(reads.props.ready).toBe(viewer.statsAvailable);
  const elements = [...walk(reads.props.ready ? reads.props.children : reads.props.fallback)];
  return {
    elements,
    source: elements.filter((el) => el.type === SourceMixCard),
    legacy: elements.filter((el) => el.type === CategoryWeightsCard),
    integrations: elements.filter((el) => el.type === IntegrationsTab),
  };
}

beforeEach(() => {
  viewer.statsAvailable = true;
  workspaceFetch.mockReset();
  workspaceFetch.mockImplementation(async (path: string) => answer(path));
});

describe("a converted workspace (protocol 2)", () => {
  it("draws the source card from the parsed read, and not the protocol-1 card", async () => {
    const seen = await draw(ok(CONVERTED));
    expect(seen.source).toHaveLength(1);
    expect(seen.legacy).toHaveLength(0);
    const props = seen.source[0].props as {
      workspaceId: string;
      data: ReturnType<typeof parseSourceMix>;
      editable: boolean;
    };
    expect(props.workspaceId).toBe("ws-1");
    expect(props.data).toEqual(parseSourceMix(CONVERTED));
    expect(props.data?.revision).toBe(8);
    expect(props.data?.rows.map((r) => r.sourceId)).toEqual([SOURCE]);
  });

  it("does not key the card, so a refresh after a conflict cannot remount it and drop the draft", async () => {
    const seen = await draw(ok(CONVERTED));
    expect(seen.source).toHaveLength(1);
    expect(seen.source[0].key).toBeNull();
  });

  it("still draws the source card, with nothing to show, when the read cannot be parsed", async () => {
    for (const broken of [
      { ...CONVERTED, revision: "8" },
      { ...CONVERTED, mode: "automatic" },
      { ...CONVERTED, rows: "none" },
      { ...CONVERTED, rows: [{ source_id: SOURCE, provider: "gdrive", enabled: true, ratio: 1, target_share: 1 }] },
    ]) {
      const seen = await draw(ok(broken));
      expect(seen.legacy, JSON.stringify(broken)).toHaveLength(0);
      expect(seen.source).toHaveLength(1);
      expect((seen.source[0].props as { data: unknown }).data).toBeNull();
    }
  });

  it("is editable for an admin and the owner, and read-only for a member", async () => {
    for (const [role, editable] of [
      ["owner", true],
      ["admin", true],
      ["member", false],
    ] as const) {
      const seen = await draw(ok(CONVERTED), role);
      expect((seen.source[0].props as { editable: boolean }).editable, role).toBe(editable);
    }
  });
});

describe("a workspace that has not converted (protocol 1)", () => {
  it.each([
    ["names protocol 1", { protocol_version: 1, rows: LEGACY_ROWS }],
    ["predates the field", { rows: LEGACY_ROWS }],
  ])("supplies a complete legacy read without keying draft ownership when it %s", async (_label, data) => {
    const seen = await draw(ok(data));
    expect(seen.source).toHaveLength(0);
    expect(seen.legacy).toHaveLength(1);
    expect(seen.elements.filter((el) => (el.props as { id?: string }).id === POSTING_MIX_ID)).toHaveLength(1);
    const card = seen.legacy[0];
    const props = card.props as { workspaceId: string; data: unknown; editable: boolean };
    expect(props.workspaceId).toBe("ws-1");
    expect(props.data).toEqual({ rows: LEGACY_ROWS });
    expect(props.editable).toBe(true);
    expect(card.key).toBeNull();
  });

  it("is editable for an admin and read-only for a member", async () => {
    for (const [role, editable] of [
      ["owner", true],
      ["admin", true],
      ["member", false],
    ] as const) {
      const seen = await draw(ok({ protocol_version: 1, rows: LEGACY_ROWS }), role);
      expect((seen.legacy[0].props as { editable: boolean }).editable, role).toBe(editable);
    }
  });

  it("says the mix could not be loaded when the read failed or its rows are not a list", async () => {
    for (const read of [
      { ok: false, status: 503, error: "target_router_unreachable" },
      ok({ protocol_version: 1, rows: "none" }),
      ok({}),
    ] as const) {
      const seen = await draw(read);
      expect(seen.source).toHaveLength(0);
      expect(seen.legacy).toHaveLength(1);
      expect((seen.legacy[0].props as { data: unknown }).data).toBeNull();
      expect(seen.legacy[0].key).toBeNull();
    }
  });
});

describe("a protocol this page does not know", () => {
  it.each([
    ["a later version", 3],
    ["version 0", 0],
    ["a string that looks like 2", "2"],
    ["null", null],
    ["a boolean", true],
  ])("draws neither editor for %s: the protocol-1 card with nothing to write", async (_label, protocol_version) => {
    const seen = await draw(ok({ protocol_version, revision: 8, mode: "equal", rows: LEGACY_ROWS }));
    expect(seen.source).toHaveLength(0);
    expect(seen.legacy).toHaveLength(1);
    // No rows are handed over, so there is nothing for it to save.
    expect((seen.legacy[0].props as { data: unknown }).data).toBeNull();
  });
});

describe("the Drive card writes against the mix this page read", () => {
  // Picking or removing a folder moves a converted workspace's mix, and the API
  // refuses the write unless it names the revision it was made against: the
  // Integrations tab is handed the very mix the Posting mix card draws.
  const mixOf = (seen: Awaited<ReturnType<typeof draw>>) =>
    (seen.integrations[0].props as { mix: ReturnType<typeof parseSourceMix> }).mix;

  it("hands the Integrations tab the converted mix, its revision included", async () => {
    const seen = await draw(ok(CONVERTED));
    expect(seen.integrations).toHaveLength(1);
    expect(mixOf(seen)).toEqual(parseSourceMix(CONVERTED));
    expect(mixOf(seen)?.revision).toBe(8);
    // The same read the card was given, not a second one.
    expect(mixOf(seen)).toEqual((seen.source[0].props as { data: unknown }).data);
  });

  it("hands it nothing on protocol 1, which has no revision to write against", async () => {
    for (const read of [
      ok({ protocol_version: 1, rows: LEGACY_ROWS }),
      ok({ rows: LEGACY_ROWS }),
      { ok: false, status: 503, error: "target_router_unreachable" },
    ]) {
      expect(mixOf(await draw(read))).toBeNull();
    }
  });

  it("hands it nothing for a protocol-2 read it cannot parse, as it hands the card", async () => {
    const seen = await draw(ok({ ...CONVERTED, revision: "8" }));
    expect(mixOf(seen)).toBeNull();
    expect((seen.source[0].props as { data: unknown }).data).toBeNull();
  });
});

describe("a link to the Posting mix reaches the card", () => {
  it("uses one focusable heading before the protocol-2 card", async () => {
    const seen = await draw(ok(CONVERTED));
    const anchors = seen.elements.filter((el) => (el.props as { id?: string }).id === POSTING_MIX_ID);
    expect(anchors).toHaveLength(1);
    expect(anchors[0]).toMatchObject({ type: "h2", props: { children: expect.arrayContaining(["Posting mix"]), tabIndex: -1 } });
    expect(seen.elements.indexOf(anchors[0])).toBeLessThan(seen.elements.indexOf(seen.source[0]));
    expect(RESOLVED_IN.mix.href.split("#")[1]).toBe(POSTING_MIX_ID);
    expect(seen.elements.filter((el) => el.type === ScrollToHash)).toHaveLength(1);
  });

  it("keeps both named destinations available for focus when a critical read fails", async () => {
    viewer.statsAvailable = false;
    const seen = await draw(ok(CONVERTED));
    expect(seen.source).toHaveLength(0);
    expect(seen.legacy).toHaveLength(0);
    for (const id of [POSTING_MIX_ID, "approvals"]) {
      const anchors = seen.elements.filter((el) => (el.props as { id?: string }).id === id);
      expect(anchors).toHaveLength(1);
      expect(anchors[0]).toMatchObject({ type: "h2", props: { tabIndex: -1 } });
    }
  });

  it("mounts the scroller whichever card is drawn, since a document load can name the fragment on either", async () => {
    const seen = await draw(ok({ protocol_version: 1, rows: LEGACY_ROWS }));
    expect(seen.elements.filter((el) => el.type === ScrollToHash)).toHaveLength(1);
  });
});

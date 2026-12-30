import { beforeEach, describe, expect, it, vi } from "vitest";
import { isValidElement, type ReactElement } from "react";
import type { SourceRow } from "@/lib/dashboard-payloads";
import { Button } from "@/components/ui/button";
import { DriveCard } from "./drive-card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => [initial, vi.fn()],
  useId: () => "drive-hint",
  useRef: (initial: unknown) => ({ current: initial }),
  useEffect: () => {},
  useLayoutEffect: () => {},
  useContext: () => null,
  useTransition: () => [false, vi.fn()],
}));

vi.mock("./editor-read-state", () => ({
  useSettingsWrite: (_key: string, value: unknown) => ({ blocked: value === undefined }),
  SettingWriteStatus: () => null,
}));

function* walk(node: unknown): Generator<ReactElement> {
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
  } else if (isValidElement(node)) {
    yield node;
    yield* walk((node.props as { children?: unknown }).children);
  }
}
function text(node: unknown): string {
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(text).join("");
  if (isValidElement(node)) return text((node.props as { children?: unknown }).children);
  return "";
}
const source: SourceRow = {
  id: "22222222-2222-4222-8222-222222222222", provider: "gdrive",
  state: "paused", approval_mode: "auto", removed: false,
  folder_name: "Tips", folder_ref: "folder-1", next_sync_at: null,
  last_sync_success_at: null, alerted_at: null, created_at: "2026-10-01T13:00:00Z",
};

beforeEach(() => vi.clearAllMocks());
describe("Drive folders after disconnect", () => {
  it("shows the paused folder and its badge while keeping sync held on a dead grant", () => {
    const tree = DriveCard({
      workspaceId: "11111111-1111-4111-8111-111111111111",
      sources: [source, { ...source, id: "removed", folder_name: "Removed folder", state: "active", removed: true }],
      drive: { status: "revoked", connected_at: null },
      tz: "UTC", mix: null, mixEstablished: true, isAdmin: true, canSync: true,
      onError: vi.fn(), onNotice: vi.fn(),
    });
    expect(text(tree)).toContain("Tips");
    expect(text(tree)).toContain("Paused");
    expect(text(tree)).not.toContain("Removed folder");
    const sync = [...walk(tree)].find((el) => el.type === Button && text(el) === "Sync Now");
    expect((sync!.props as { disabled: boolean }).disabled).toBe(true);
  });
});

it("keeps an eligible member's independent Sync and withholds grant or folder changes", async () => {
  const fetchMock = vi.fn(async () => Response.json({
    outcome: "enqueued", source_id: source.id, job: "sync_media_source", job_id: "44444444-4444-4444-8444-444444444444",
  }));
  vi.stubGlobal("fetch", fetchMock);
  try {
    const tree = DriveCard({
      workspaceId: "11111111-1111-4111-8111-111111111111",
      sources: [{ ...source, state: "active" }],
      drive: { status: "active", connected_at: null },
      tz: "UTC", mix: null, mixEstablished: false, isAdmin: false, canSync: true,
      onError: vi.fn(), onNotice: vi.fn(),
    });
    const buttons = [...walk(tree)].filter((el) => el.type === Button);
    const sync = buttons.find((el) => text(el) === "Sync Now");
    expect((sync!.props as { disabled: boolean }).disabled).toBe(false);
    expect(buttons.map(text)).not.toContain("Disconnect");
    expect(buttons.map(text)).not.toContain("Remove");
    await (sync!.props as { onClick: () => Promise<void> }).onClick();
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      expect.stringMatching(/\/commands\/sync_now$/),
      expect.objectContaining({ body: expect.stringContaining(source.id) }),
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

it("says when a folder last synced on the workspace's clock, not the machine's", () => {
  const drawn = (synced: string) => text(DriveCard({
    workspaceId: "workspace", tz: "Asia/Tokyo",
    sources: [{ ...source, state: "active", last_sync_success_at: synced }],
    drive: { status: "active", connected_at: null },
    mix: null, mixEstablished: true, isAdmin: true, canSync: true, onError: vi.fn(), onNotice: vi.fn(),
  }));
  expect(drawn("2026-12-24T16:05:00.123456+00:00")).toContain("Last synced Dec 25, 2026 at 1:05 AM GMT+9 (UTC+09:00)");
  // A time that can't be read is none.
  expect(drawn("soon")).toContain("No sync has completed yet");
});

describe("Drive consent guidance", () => {
  it.each([
    ["none", true, true, "You can skip Drive", "Connect Google Drive, then choose Add folder."],
    ["none", false, true, "You can skip Drive", "An owner or admin can connect Drive"],
    ["active", false, true, "Connected. The folders below sync", "An owner or admin can add a folder."],
    ["active", true, false, "Check the posting mix", "No folder is picked yet."],
    ["revoked", false, true, "An owner or admin can reconnect", "Check the Drive connection"],
  ] as const)("explains the available next step for %s, admin=%s, mix known=%s", (status, isAdmin, mixEstablished, first, second) => {
    const copy = text(DriveCard({
      workspaceId: "workspace", sources: [], drive: { status, connected_at: "2026-12-01T12:00:00Z" },
      tz: "UTC", mix: null, mixEstablished, isAdmin, canSync: true, onError: vi.fn(), onNotice: vi.fn(),
    }));
    expect(copy).toContain(first);
    expect(copy).toContain(second);
    if (!isAdmin || !mixEstablished) expect(copy).not.toMatch(/Add one to start|choose Add folder|Reconnect to resume/);
  });

  it.each([
    ["none", true, "Connect Google Drive", true],
    ["expired", true, "Reconnect Google Drive", true],
    ["revoked", true, "Reconnect Google Drive", true],
    ["active", true, "Reconnect Google Drive", false],
    ["none", false, null, false],
    [null, true, null, false],
  ] as const)("describes consent for %s and admin=%s", (status, isAdmin, label, warned) => {
    const tree = DriveCard({
      workspaceId: "workspace", sources: [],
      drive: status === null ? null : { status, connected_at: null },
      tz: "UTC", mix: null, mixEstablished: true, isAdmin, canSync: true,
      onError: vi.fn(), onNotice: vi.fn(),
    });
    const links = [...walk(tree)].filter((el) => el.type === Button && /^(Connect|Reconnect) Google Drive$/.test(text(el)));
    const hint = [...walk(tree)].find((el) => el.type === "p" && text(el).includes("read-only access"));
    expect(links.map(text)).toEqual(label ? [label] : []);
    expect(Boolean(hint)).toBe(warned);
    expect((links[0]?.props as { "aria-describedby"?: string } | undefined)?.["aria-describedby"])
      .toBe(warned ? (hint!.props as { id: string }).id : undefined);
    if (warned) expect(text(hint)).toContain("choose Advanced");
  });
});

describe("Drive sync acknowledgment", () => {
  it.each([
    [{ outcome: "enqueued", source_id: source.id, job: "sync_media_source", job_id: "job-fixture" }, "Sync queued for that folder."],
    [{ outcome: "executed", source_id: source.id, sync: "already_pending" }, "A sync is already queued for that folder."],
    [{ outcome: "enqueued", source_id: source.id, job: "sync_media_source" }, null],
    [{ outcome: "enqueued", source_id: source.id, job: "other_job", job_id: "job-fixture" }, null],
    [{ outcome: "enqueued", source_id: source.id, job: "sync_media_source", job_id: "  " }, null],
    [{ outcome: "executed", source_id: "other-source", sync: "already_pending" }, null],
    [{ outcome: "executed", source_id: source.id }, null],
    [{ outcome: "enqueued", source_id: source.id, sync: "already_pending" }, null],
    [{}, null],
  ] as const)("validates the acknowledgment %j", async (reply, message) => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(reply)));
    const onNotice = vi.fn();
    const onError = vi.fn();
    try {
      const tree = DriveCard({
        workspaceId: "workspace", sources: [{ ...source, state: "active" }],
        drive: { status: "active", connected_at: null },
        tz: "UTC", mix: null, mixEstablished: true, isAdmin: false, canSync: true, onError, onNotice,
      });
      const sync = [...walk(tree)].find((el) => el.type === Button && text(el) === "Sync Now")!;
      await (sync.props as { onClick: () => Promise<void> }).onClick();
      if (message) {
        expect(onNotice).toHaveBeenLastCalledWith(message);
        expect(onError).toHaveBeenLastCalledWith(null);
      } else {
        expect(onNotice).toHaveBeenCalledExactlyOnceWith(null);
        expect(onError).toHaveBeenLastCalledWith(expect.stringContaining("couldn’t confirm"));
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

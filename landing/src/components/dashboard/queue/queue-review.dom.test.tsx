// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { actionsFor, type Intent } from "@/lib/intents";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { DeviceCheckTime } from "@/components/dashboard/device-check-time";
import QueuePage from "@/app/(dashboard)/dashboard/queue/page";
import { QueueView } from "./queue-view";

const { refresh, requirePage, read } = vi.hoisted(() => ({
  refresh: vi.fn(), requirePage: vi.fn(), read: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: requirePage }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch: read }));

const WORKSPACE = "ws-example";
const story: Intent = {
  id: "story-example", state: "awaiting_approval", ig_account_id: "ig-example",
  media_item_id: "older-photo", schedule_slot_at: "2027-11-07T06:30:00Z",
  approval_mode: "manual", approval_rule: null, published_via: "api", publish_step: null,
  cancel_requested: false, ig_permalink: null, entered_state_at: "2027-11-07T06:31:00Z",
  created_at: "2027-11-07T06:30:00Z", origin: "cadence", scheduled_by_user_id: null,
  scheduled_by: null, tz: "America/New_York", miss_reason: null, repeat: null,
  file_name: "Instagram post", media_kind: "image", has_thumbnail: true, thumbnail_version: "generation.2",
  provenance: {
    provider: "instagram_past_posts", origin_handle: "example_creator", original_at: "2020-10-01T12:00:00Z",
  },
  caption: null, category: null, link_url: null, account_handle: "example_creator", account_display_name: null,
};
let host: HTMLDivElement;
let root: Root;
const send = vi.fn();

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  refresh.mockReset();
  send.mockReset();
  HTMLElement.prototype.scrollIntoView = vi.fn();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function render(row: Intent, api: boolean | null = false, dryRun: boolean | null = false, tz: string | null = "UTC") {
  act(() => root.render(
    <QueueView intents={[row]} workspaceId={WORKSPACE} tz={tz} truncatedAt={null} pending={null}
      actionsOf={(intent) => actionsFor(intent, api === true)}
      reviewSettings={{ apiPublishingEnabled: api, dryRun }}
      noteFor={() => null} onAction={send} />,
  ));
}

/** The Story's buttons by their words. The one on the photo has none. */
const buttonNames = () => [...host.querySelectorAll("button")].map((button) => button.textContent).filter(Boolean);
const buttonNamed = (name: string, scope: ParentNode = host) =>
  [...scope.querySelectorAll("button")].find((button) => button.textContent === name)!;

it("lets long planner names, repeat details and approval bylines wrap inside the Queue row", () => {
  const name = "Planner".repeat(12);
  render({
    ...story, state: "approved", approval_rule: "auto", origin: "planned", scheduled_by: name,
    repeat: { unit: "day", every: 1, days: null, at: "01:30" },
  });
  const details = [...host.querySelectorAll('[data-slot="badge"][data-variant="outline"]')];
  expect(details.map((badge) => badge.textContent)).toEqual([
    `Planned by ${name} · Repeats every day at 1:30 AM (America/New_York)`,
    "Approved by Approve everything",
  ]);
  for (const badge of details) {
    expect([...badge.classList]).toEqual(expect.arrayContaining(["max-w-full", "whitespace-normal", "wrap-anywhere"]));
    expect(badge.classList.contains("whitespace-nowrap")).toBe(false);
  }
});

it("says until when the Story waits, on the workspace's clock, before anything else", () => {
  render({ ...story, waits_until: "2027-11-08T06:31:00Z" });
  const [title, first] = [...host.querySelectorAll("p")].filter((line) => /Review this Story|Waits until/.test(line.textContent ?? ""));
  expect(title.nextElementSibling).toBe(first);
  expect(first.textContent).toMatch(/^Waits until .+\. After that it expires, and Storydump may pick the item again\.$/);
  render({ ...story, waits_until: null });
  expect(host.textContent).not.toContain("Waits until");
});

it("keeps the real manual review and source visible with a missing version, without offering a pretend Retry", () => {
  render({ ...story, has_thumbnail: false, thumbnail_version: null });

  expect(host.textContent).toContain("Review this Story");
  expect(host.textContent).toContain("From @example_creator · Instagram, posted Oct 1, 2020");
  expect(host.textContent).toContain("Preview unavailable. Find the original in Instagram before posting, or come back to this Story.");
  expect(host.textContent).toContain("Post it in Instagram, then choose Posted myself.");
  expect(host.textContent).toContain("Reject excludes the item from rotation across this workspace until someone allows it again in the Library.");
  expect(host.querySelector("img")).toBeNull();
  expect(host.querySelector('button[aria-label="Retry Instagram preview"]')).toBeNull();
  expect(buttonNames()).toEqual(["Posted myself", "Skip", "Reject"]);
  expect(send).not.toHaveBeenCalled();
});

it("keeps actual levers and exposes the existing Retry only after a retryable preview fails", () => {
  render(story, true, false);
  const image = host.querySelector("img")!;
  expect(image.getAttribute("src")).toContain("/thumbnail?v=generation.2");
  expect(host.textContent).not.toContain("Find the original");
  act(() => { image.dispatchEvent(new Event("error")); });
  expect(host.textContent).toContain("Find the original in Instagram before posting");
  const retry = host.querySelector<HTMLButtonElement>('button[aria-label="Retry Instagram preview"]')!;
  expect(retry).not.toBeNull();
  expect(buttonNames()).toContain("Approve");
  act(() => retry.click());
  expect(host.querySelector("img")).not.toBeNull();
  expect(host.textContent).not.toContain("Find the original");
  expect(send).not.toHaveBeenCalled();
});

it.each([
  [true, false, "With the current settings, Approve would queue this Story for Instagram."],
  [true, true, "With the current settings, Approve would simulate publishing."],
  [true, null, "Check publishing settings."],
  [null, null, "Check publishing settings."],
] as const)("describes only the current offered approvals (API %s, dry run %s)", (api, dryRun, copy) => {
  render(story, api, dryRun);
  expect(host.textContent).toContain(copy);
  expect(buttonNames().includes("Approve")).toBe(api === true);
});

async function drawQueue(intents: Intent[], dryRun: boolean, scope: Partial<WorkspaceContext> = {}) {
  const context = { workspaceId: WORKSPACE, userId: "person", role: "admin", name: "Example", state: "active", ...scope };
  requirePage.mockResolvedValue({ context, workspaceId: context.workspaceId });
  read.mockImplementation(async (path: string) => ({ ok: true, data: path === ""
    ? { id: context.workspaceId, tz: "UTC", dry_run_mode: dryRun, api_publishing_enabled: true }
    : { intents, limit: 200 } }));
  const page = await QueuePage({ searchParams: Promise.resolve({}) });
  await act(async () => root.render(page.props.children));
}

const pendingStory = { ...story, has_thumbnail: false };
async function approve(reply: unknown) {
  const command = vi.fn(async () => Response.json(reply));
  vi.stubGlobal("fetch", command);
  const button = [...host.querySelectorAll("button")].find((button) => button.textContent === "Approve")!;
  await act(async () => button.click());
  expect(refresh).toHaveBeenCalledOnce();
  expect(command).toHaveBeenCalledExactlyOnceWith(
    `/api/workspaces/${WORKSPACE}/commands/approve`,
    expect.objectContaining({ method: "POST", body: JSON.stringify({ intent_id: story.id }) }),
  );
}

it.each([
  { before: true, warning: "If dry run is off at approval, Storydump can publish to Instagram.",
    confirmation: "This Story was queued for Instagram publishing.", otherScope: { userId: "other-person" } },
  { before: false, warning: "If dry run is on at approval, Storydump only simulates publishing.",
    confirmation: "This Story was queued for simulation only.", otherScope: { workspaceId: "other-workspace" } },
])("shows the returned approval mode after a change from dry run $before, scoped to this person and workspace",
  async ({ before, warning, confirmation, otherScope }) => {
    const other = { ...pendingStory, id: "other", media_item_id: "different-item", state: "approved" as const };
    await drawQueue([pendingStory, other], before);
    const otherRow = host.querySelectorAll("li")[1];
    expect(host.textContent).toContain(warning);
    await approve({ outcome: "enqueued", job: "publish_pipeline", state: "approved", intent_id: story.id,
      paused: false, dry_run: !before });
    const statuses = [...host.querySelectorAll("li [role=status]")].map((node) => node.textContent);
    expect(statuses).toContainEqual(expect.stringContaining(confirmation));
    await drawQueue([other], before);
    // The line stands where the Story stood, and the other row stays the one it was.
    const [line, row] = host.querySelectorAll("li");
    expect(line.textContent).toContain(confirmation);
    expect(row).toBe(otherRow);
    expect(row.textContent).not.toContain(confirmation);
    expect(host.querySelector("[role=status]")?.textContent).toContain(confirmation);
    await drawQueue([], before);
    expect(host.textContent).toContain("Nothing to review is visible here");
    expect(host.querySelector("[role=status]")?.textContent).toContain(confirmation);
    expect(host.querySelector("[role=status]")?.textContent).toContain("Instagram post");
    expect(fetch).toHaveBeenCalledOnce();
    await drawQueue([], before, otherScope);
    expect(host.textContent).not.toContain(confirmation);
    expect(host.textContent).not.toContain("Instagram post");
  });

it("does not claim an approval when another decision already settled the Story", async () => {
  await drawQueue([pendingStory], true);
  await approve({ outcome: "answered", intent_id: story.id, state: "skipped", outcome_text: "private reply" });
  await drawQueue([], true);
  expect(host.querySelector("[role=status]")?.textContent).toContain("This Story had already changed.");
  expect(host.textContent).not.toMatch(/private reply|Approval recorded|queued for|simulation/);
});

it("guides a link-bearing item to manual posting even if API approvals simulate", () => {
  render({ ...story, link_url: "https://example.com/fixture" }, true, true);
  expect(host.textContent).toContain("Post it in Instagram, then choose Posted myself.");
  expect(host.textContent).not.toContain("simulate publishing");
  expect(buttonNames()).not.toContain("Approve");
});

it.each([
  { state: "approved", approval_rule: "auto" },
  { state: "prompt_pending" },
  { state: "publishing" },
  { state: "review_required", publish_step: "publish_called" },
  { state: "awaiting_approval", cancel_requested: true },
  { state: "scheduled", origin: "planned" },
] as const)("keeps existing and non-actionable activity neutral %j", (patch) => {
  render({ ...story, ...patch }, true, true);
  expect(host.textContent).not.toMatch(/Review this Story|Approve asks|Post it in Instagram/);
  if (patch.state === "approved") {
    expect(host.textContent).toContain("Approved by Approve everything");
    expect(host.textContent).not.toContain("dry run");
  }
  if (patch.state === "review_required") expect(host.textContent).toContain("needs attention");
});

it("distinguishes a stopped retry from a publish with an uncertain receipt", () => {
  const row = { ...story, state: "review_required", publish_step: "publish_called" } as const;
  render(row, false);
  expect(buttonNames()).toContain("It posted");
  render({ ...row, stopped_by_switch: true }, false);
  expect(host.textContent).toContain("choose Give up, wait for confirmation and check Instagram first");
  expect(buttonNames()).toContain("Give up");
  expect(buttonNames()).not.toContain("It posted");
  expect(buttonNames()).not.toContain("Post again");
  render({ ...row, stopped_by_switch: true }, true);
  expect(buttonNames()).toContain("Post again");
  expect(buttonNames()).not.toContain("It posted");
  expect(send).not.toHaveBeenCalled();
});

it("says why a Story was never posted, and asks nothing before Post again or I posted it myself", async () => {
  const line = "Not posted: its file could not be handed to Instagram.";
  render({ ...story, state: "review_required", publish_step: "publish_called", not_posted_line: line }, true);
  expect(host.textContent).toContain(line);
  expect(buttonNames()).toEqual(["I posted it myself", "Post again", "Give up"]);

  await act(async () => buttonNamed("Give up").click());
  const dialog = document.querySelector("[role=dialog]")!;
  expect(dialog.textContent).toContain(
    "It was not posted. If you posted it yourself, choose I posted it myself instead.",
  );
  await act(async () => buttonNamed("Keep it", dialog).click());
  expect(send).not.toHaveBeenCalled();

  await act(async () => buttonNamed("Post again").click());
  expect(document.querySelector("[role=dialog]")).toBeNull();
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ id: story.id }), "retry");

  await act(async () => buttonNamed("I posted it myself").click());
  expect(document.querySelector("[role=dialog]")).toBeNull();
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ id: story.id }), "resolve_posted");
  expect(send).toHaveBeenCalledTimes(2);
});

it("still asks about a Story that Instagram may have posted", async () => {
  render({ ...story, state: "review_required", publish_step: "publish_called", not_posted_line: null }, true);
  expect(host.textContent).not.toContain("Not posted");
  expect(buttonNames()).toEqual(["It posted", "Post again", "Give up"]);
  await act(async () => buttonNamed("Post again").click());
  expect(document.querySelector("[role=dialog]")?.textContent).toContain("Is it on your story?");
  expect(send).not.toHaveBeenCalled();
});

it.each([
  { reply: { outcome: "executed", state: "cancelled", intent_id: story.id }, tone: "status", copy: "Storydump cancelled this Story. Check Instagram" },
  { reply: { outcome: "answered", state: "posted", intent_id: story.id }, tone: "alert", copy: "already marked as posted. Don’t post it again" },
  { reply: { outcome: "answered", state: "posted", published_via: "dry_run", intent_id: story.id }, tone: "alert", copy: "finished as a simulation. Check Instagram" },
  { reply: { outcome: "answered", state: "publishing", intent_id: story.id }, tone: "alert", copy: "Cancellation wasn’t confirmed" },
  { reply: { outcome: "executed", state: "cancelled", intent_id: "other" }, tone: "alert", copy: "Cancellation wasn’t confirmed" },
  { reply: { outcome: "replayed" }, tone: "alert", copy: "Cancellation wasn’t confirmed" },
  { reply: null, tone: "alert", copy: "Cancellation wasn’t confirmed" },
])("keeps the stopped Story’s Give up result visible even after the last row leaves Queue ($reply)",
  async ({ reply, tone, copy }) => {
    await drawQueue([{ ...pendingStory, state: "review_required", stopped_by_switch: true }], false);
    const command = vi.fn(async () => {
      if (!reply) throw new Error("offline");
      return Response.json(reply);
    });
    vi.stubGlobal("fetch", command);
    const giveUp = (scope: ParentNode) => [...scope.querySelectorAll("button")]
      .find((button) => button.textContent === "Give up")!;
    await act(async () => giveUp(host).click());
    const dialog = document.querySelector("[role=dialog]")!;
    expect(dialog.textContent).toContain("Give up cancels only this attempt. Storydump may pick Instagram post again in a later slot.");
    expect(dialog.textContent).toContain("Wait for confirmation and check Instagram");
    await act(async () => giveUp(dialog).click());
    expect(refresh).toHaveBeenCalledOnce();
    await drawQueue([], false);
    const notice = host.querySelector(`[role=${tone}]`);
    expect(notice?.textContent).toContain("Instagram post");
    expect(notice?.textContent).toContain(copy);
    expect(command).toHaveBeenCalledOnce();
  });

it("closes the old decision dialog if the same Story reaches review again", async () => {
  const row = { ...pendingStory, state: "review_required", stopped_by_switch: true } as const;
  await drawQueue([row], false);
  const cancel = [...host.querySelectorAll("button")].find((button) => button.textContent === "Give up")!;
  await act(async () => cancel.click());
  expect(document.querySelector("[role=dialog]")).toBeTruthy();
  await drawQueue([{ ...row, entered_state_at: "2027-11-07T07:00:00Z", stopped_by_switch: false }], false);
  expect(document.querySelector("[role=dialog]")).toBeNull();
});

it.each(["manual_mode", "not_connected", "unreachable"])("guides a stopped Story after a retry error (%s)", async (error) => {
  await drawQueue([{ ...pendingStory, state: "review_required", stopped_by_switch: true }], false);
  vi.stubGlobal("fetch", vi.fn(async () => {
    if (error === "unreachable") throw new Error("lost response");
    return Response.json({ error }, { status: 409 });
  }));
  const retry = [...host.querySelectorAll("button")].find((button) => button.textContent === "Post again")!;
  await act(async () => retry.click());
  const confirm = [...document.querySelectorAll<HTMLButtonElement>("[role=dialog] button")]
    .find((button) => button.textContent === "Not there — post again")!;
  await act(async () => confirm.click());
  expect(refresh).toHaveBeenCalledOnce();
  if (error === "unreachable") {
    await drawQueue([], false);
    expect(host.querySelector("[role=alert]")?.textContent).toContain("Check the Queue and Instagram before posting yourself");
    expect(host.textContent).not.toContain("Nothing changed");
    return;
  }
  expect(host.querySelector("[role=alert]")?.textContent).toContain("The retry was refused. Check Instagram");
  expect(host.textContent).not.toContain("Posted myself");
});

it("renders both known clocks and offsets across the repeated hour", () => {
  render(story, false, false, "America/Los_Angeles");
  expect(host.textContent).toContain("Sat, Nov 6, 2027 at 11:30 PM PDT (UTC-07:00) · workspace time");
  expect(host.textContent).toContain("Sun, Nov 7, 2027 at 1:30 AM EST (UTC-05:00) · account time");
  render({ ...story, schedule_slot_at: "2027-11-07T05:30:00Z" }, false, false, "America/Los_Angeles");
  expect(host.textContent).toContain("Sun, Nov 7, 2027 at 1:30 AM EDT (UTC-04:00) · account time");
  render({ ...story, tz: "Unknown/Zone" }, false, false, null);
  expect(host.textContent).toContain("Slot time unavailable");
  expect(host.textContent).not.toContain("posted Oct 1");
  expect(buttonNames()).toContain("Posted myself");
});

function onADeviceIn(timeZone: string) {
  const actual = Intl.DateTimeFormat.prototype.resolvedOptions;
  vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockImplementation(function (this: Intl.DateTimeFormat) {
    return { ...actual.call(this), timeZone };
  });
}

it("gives an empty Queue's next check on the account's clock and on this device's", async () => {
  onADeviceIn("America/Los_Angeles");
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2027-11-06T12:00:00Z") });
  try {
    const context = { workspaceId: WORKSPACE, userId: "person", role: "owner", name: "Example", state: "active" };
    requirePage.mockResolvedValue({ context, workspaceId: WORKSPACE });
    const answers: Record<string, unknown> = {
      "": { id: WORKSPACE, state: "active", tz: "America/New_York", is_paused: false },
      accounts: { accounts: [{ id: "ig-example", state: "active", credential_status: "active", tz: null,
        next_slot_at: "2027-11-07T06:30:00Z" }] },
      runway: { accounts: [{ id: "ig-example", state: "active", posting: true }] },
      "category-mix": { protocol_version: 2, rows: [], destinations: [{ account_id: "ig-example", state: "ready" }],
        guidance: { active: 1, ready: 1, intentional: null, incomplete: [] } },
    };
    read.mockImplementation(async (path: string) => ({ ok: true, data: answers[path] ?? { intents: [], limit: 200 } }));
    const page = await QueuePage({ searchParams: Promise.resolve({}) });
    await act(async () => root.render(page.props.children));
    expect(host.textContent).toContain("Next scheduled check is Sunday, Nov 7, 2027 at 1:30 AM EST (UTC-05:00).");
    expect(host.textContent).toContain("On this device (America/Los_Angeles), Saturday, Nov 6, 2027 at 11:30 PM PDT (UTC-07:00).");
  } finally {
    vi.useRealTimers();
  }
});

it("adds the device date separately when the browser knows a different zone", () => {
  onADeviceIn("America/Los_Angeles");
  act(() => root.render(<DeviceCheckTime instant="2027-11-07T06:30:00Z" zone="America/New_York" />));
  expect(host.textContent).toContain("On this device (America/Los_Angeles), Saturday, Nov 6, 2027 at 11:30 PM PDT (UTC-07:00).");
  act(() => root.render(<DeviceCheckTime instant="2027-11-07T06:30:00Z" zone="America/Los_Angeles" />));
  expect(host.textContent).toBe("");
});

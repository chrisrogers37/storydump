// @vitest-environment jsdom

/** The posting schedule and a check's time, on a device whose clock isn't the workspace's. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { deriveSettings } from "@/lib/dashboard-payloads";
import { DeviceCheckTime } from "@/components/dashboard/device-check-time";
import { GeneralTab } from "./general-tab";
import { ScheduleDraftProvider } from "./schedule-draft";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

const SAVED = { posts_per_day: 3, posting_hours_start: 14, posting_hours_end: 2, tz: "UTC" };
const DEVICE = "America/New_York";
const USE = "Use this device’s zone";
const send = vi.fn<typeof fetch>();
let host: HTMLDivElement;
let root: Root;

const { resolvedOptions } = Intl.DateTimeFormat.prototype;
/** The zone the browser reports for this device. */
function deviceReports(timeZone: string | undefined) {
  vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockImplementation(function (this: Intl.DateTimeFormat) {
    return { ...resolvedOptions.call(this), timeZone: timeZone as string };
  });
}

function draw({ read = SAVED, editable = true } = {}) {
  act(() => root.render(
    <ScheduleDraftProvider actorId="person" workspaceId="workspace" editable={editable} read={read}>
      <GeneralTab settings={deriveSettings(null, [], null)} workspaceId="workspace"
        workspaceState="active" isOwner={editable} isAdmin={editable} />
    </ScheduleDraftProvider>,
  ));
}

const zoneField = () => host.querySelector<HTMLButtonElement>("#schedule-zone")!;
const button = (label: string) => [...host.querySelectorAll("button")].find((el) => el.textContent === label);
const press = (label: string) => act(async () => button(label)!.click());
const typePostsPerDay = (value: string) => act(() => {
  const field = host.querySelector<HTMLInputElement>("#posts-per-day")!;
  Reflect.set(HTMLInputElement.prototype, "value", value, field);
  field.dispatchEvent(new Event("input", { bubbles: true }));
});

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  send.mockReset().mockImplementation(async () => Response.json({ outcome: "executed" }));
  vi.stubGlobal("fetch", send);
  // The picker draws every zone the browser lists, which is slow and not under test.
  vi.spyOn(Intl, "supportedValuesOf").mockReturnValue([DEVICE, "UTC"]);
  deviceReports(DEVICE);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("puts the device's zone in the form with one tap, and sends nothing until Save Schedule", async () => {
  draw();
  expect(host.textContent).toContain(`Workspace time uses UTC. This device uses ${DEVICE}.`);
  await press(USE);

  expect(zoneField().textContent).toBe(DEVICE);
  expect(host.textContent).toContain("Saved workspace check times are 2:00 PM, 6:00 PM, 10:00 PM (UTC).");
  expect(host.textContent).toContain(`Unsaved draft check times are 2:00 PM, 6:00 PM, 10:00 PM (${DEVICE}).`);
  expect(send).not.toHaveBeenCalled();

  await press("Save Schedule");
  expect(send).toHaveBeenCalledOnce();
  expect(JSON.parse(String(send.mock.calls[0][1]?.body)).settings).toEqual({ ...SAVED, tz: DEVICE });
});

it("leaves with its tap and hands the focus to the Time zone field", async () => {
  draw();
  button(USE)!.focus();
  await press(USE);
  expect(host.textContent).not.toContain("This device uses");
  expect(document.activeElement).toBe(zoneField());
});

it.each([
  ["on the workspace's own zone", DEVICE, DEVICE],
  ["on the same clock under another name", "Asia/Kolkata", "Asia/Calcutta"],
  ["whose zone the browser can't name", "Europe/London", undefined],
])("says nothing to a device %s", (_device, tz, reported) => {
  deviceReports(reported);
  draw({ read: { ...SAVED, tz } });
  expect(zoneField().textContent).toBe(tz);
  expect(host.textContent).not.toContain("This device uses");
});

it("offers the change only to someone who can save it", () => {
  draw({ editable: false });
  expect(host.textContent).toContain("Only a workspace admin or owner can change this schedule.");
  expect(button(USE)).toBeUndefined();
});

it("waits with the other fields while a newer saved schedule needs a review", () => {
  draw();
  typePostsPerDay("4");
  expect(button(USE)!.disabled).toBe(false);
  draw({ read: { ...SAVED, posts_per_day: 5 } });
  expect(host.textContent).toContain("Compare the latest saved schedule with your draft below.");
  expect(button(USE)!.disabled).toBe(true);
});

it("waits with the other fields while a save is running", async () => {
  send.mockReturnValue(new Promise(() => {}));
  draw();
  typePostsPerDay("4");
  await press("Save Schedule");
  expect(button("Saving...")).toBeDefined();
  expect(button(USE)!.disabled).toBe(true);
});

it("gives a check's time once to a device on the same clock under another name", () => {
  deviceReports("Asia/Calcutta");
  act(() => root.render(<DeviceCheckTime instant="2026-12-16T03:30:00Z" zone="Asia/Kolkata" />));
  expect(host.textContent).toBe("");
});

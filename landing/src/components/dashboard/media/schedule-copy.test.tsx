import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import type { Destination } from "@/lib/types";

const { values } = vi.hoisted(() => ({ values: [] as unknown[] }));
vi.mock("react", async (load) => {
  const react = await load<typeof import("react")>();
  return { ...react, useState: (initial: unknown) => [values.length ? values.shift() : initial, () => {}] };
});
vi.mock("@/components/ui/dialog", () => {
  const wrapper = ({ children, className }: { children: ReactNode; className?: string }) =>
    <div className={className}>{children}</div>;
  return {
    Dialog: wrapper, DialogClose: wrapper, DialogContent: wrapper, DialogDescription: wrapper,
    DialogFooter: wrapper, DialogHeader: wrapper, DialogTitle: wrapper,
  };
});
vi.mock("@/components/dashboard/media/repeat-fields", () => ({ RepeatFields: () => null }));

import { ScheduleDialog } from "./schedule-dialog";
const plan = { id: "item", file_name: "Fixture photo" };
const account = { id: "account", display_name: "Fixture destination", state: "active", tz: null } as Destination;

function draw(repeat: unknown, phase: unknown, loadingTargets = false) {
  values.splice(0, values.length, "", "2027-03-09T18:00", repeat, phase, false);
  return renderToStaticMarkup(<ScheduleDialog
    workspaceId="fixture" item={plan} onClose={() => {}} targets={loadingTargets ? null : { accounts: [account], workspaceTz: "America/New_York" }}
    loadingTargets={loadingTargets} returnFocusTo={{ current: null }}
  />);
}

it("discloses one extra and current due-time rules on the ordinary Schedule screen", () => {
  const markup = draw({ unit: "never", every: 1, days: [] }, { kind: "form", notice: null });
  expect(markup).toContain("Adds one extra Story.");
  expect(markup).not.toContain("sent for approval");
  expect(markup).toContain("posts without another tap only if Post to Instagram for me is on and an approval rule, such as Approve everything, covers it");
  expect(markup).toContain("Stories waiting for review appear in Queue");
});
it("shows the first occurrence in the scheduling zone on the weekly form", () => {
  const markup = draw({ unit: "week", every: 1, days: [2, 4] }, { kind: "form", notice: null });
  expect(markup).toContain("First occurrence: 2027-03-09 18:00 (America/New_York)");
  expect(markup).toContain('type="submit"');
  expect(markup).toContain("max-h-[calc(100dvh-2rem)] overflow-y-auto");
});
it("shows the repeat and first date in the override confirmation", () => {
  const markup = draw({ unit: "day", every: 2, days: [] }, { kind: "confirm", copy: "Fixture lock" });
  expect(markup).toContain("Schedule anyway");
  expect(markup).toContain("Each occurrence adds a Story alongside your regular schedule.");
  expect(markup).toContain("First occurrence: 2027-03-09 18:00 (America/New_York)");
  expect(markup).toContain("Repeats every 2 days");
  expect(markup).toContain("without another tap");
});
it("distinguishes a saved series and acknowledges Queue without Telegram", () => {
  const markup = draw({ unit: "day", every: 2, days: [] }, {
    kind: "done", accountName: "Fixture destination",
    outcome: { when: "March 9 at 18:00", repeats: "every 2 days at 6:00 PM", noChat: true },
  });
  expect(markup).toContain("Series saved");
  expect(markup).toContain("First occurrence March 9 at 18:00");
  expect(markup).toContain("Web Queue is available without a chat");
  expect(markup).toContain('href="/dashboard/settings?tab=connections#telegram"');
  expect(markup).not.toContain("nothing is asked until");
});
it("keeps scheduling controls out of an unresolved account read", () => {
  const markup = draw({ unit: "never", every: 1, days: [] }, { kind: "form", notice: null }, true);
  expect(markup).toContain("Loading scheduling accounts");
  expect(markup).not.toContain('type="submit"');
});

// @vitest-environment jsdom

/** Removing the member who connected Google Drive: what the card says before and after. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { submitRemoveMember } from "@/lib/command-client";
import { CONNECTED_DRIVE_NOTE, driveDisconnectedCopy, stillInTelegramGroupCopy } from "@/lib/members";
import type { WorkspaceMember } from "@/lib/types";
import { MembersCard } from "./members-card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/command-client", async (load) => ({
  ...(await load<typeof import("@/lib/command-client")>()),
  submitRemoveMember: vi.fn(),
}));

const person = (user_id: string, role: string, connected_drive: boolean): WorkspaceMember => ({
  user_id, role, connected_drive, added_by_user_id: null, created_at: "2026-01-01T10:00:00Z",
  primary_email: `${user_id}@example.com`, user_state: "active",
});

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const show = (members: WorkspaceMember[], canRemove = true) => act(async () => root.render(
  <MembersCard workspaceId="ws-1" members={members} currentUserId="olga" canRemove={canRemove} telegramGroupLinked />,
));

async function removeSam(drive_disconnected: boolean) {
  vi.mocked(submitRemoveMember).mockResolvedValue({ ok: true, data: { outcome: "executed", drive_disconnected } });
  const button = [...host.querySelectorAll("button")].find((one) => one.textContent === "Remove");
  await act(async () => button!.click());
}

it("says before and after that Google Drive goes with the member who connected it", async () => {
  await show([person("olga", "owner", false), person("sam", "admin", true)]);
  expect(host.textContent).toContain(CONNECTED_DRIVE_NOTE);
  await removeSam(true);
  expect(host.textContent).toContain(driveDisconnectedCopy("sam@example.com"));
  expect(host.textContent).toContain(stillInTelegramGroupCopy("sam@example.com"));
});

it("says nothing of Google Drive where it stays, or to somebody who can't remove", async () => {
  await show([person("olga", "owner", true), person("sam", "admin", false)]);
  expect(host.textContent).not.toContain("Google Drive");
  await removeSam(false);
  expect(host.textContent).not.toContain("Google Drive");
  await show([person("olga", "owner", false), person("sam", "admin", true)], false);
  expect(host.textContent).not.toContain("Google Drive");
});

// @vitest-environment jsdom
import { NextRequest } from "next/server";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET } from "@/app/api/workspaces/[id]/drive/folders/route";
import { driveFoldersRefusalCopy } from "@/lib/drive";
import { DriveFolderPickerDialog } from "./drive-folder-picker";

vi.mock("@/lib/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session")>()),
  getSessionToken: async () => "synthetic-session",
}));

const WS = "11111111-1111-4111-8111-111111111111";
const api = vi.fn<() => Response>();
let host: HTMLDivElement;
let root: Root;

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  // The browser asks this site's own route, which asks the API.
  vi.stubGlobal("fetch", async (url: string) => url.startsWith("/api/")
    ? GET(new NextRequest(new URL(url, "http://loopback.test")), { params: Promise.resolve({ id: WS }) })
    : api());
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(
    <DriveFolderPickerDialog workspaceId={WS} connectedRefs={new Set()} disabled={false} mix={null}
      onOpen={vi.fn()} write={{ submit: vi.fn() }} onStale={vi.fn()} />,
  ));
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

it.each([
  ["no Drive", 409, "drive_not_connected"],
  ["an access that ended", 409, "drive_reconnect_needed"],
  ["an access Google refuses", 409, "drive_grant_refused"],
  ["a Drive that is not available", 503, "drive_unavailable"],
])("says what to do about %s where the folders would be", async (_, status, reason) => {
  api.mockReturnValue(Response.json({ detail: "the API's own words", reason }, { status }));
  await act(async () => host.querySelector("button")!.click());
  await vi.waitFor(async () => {
    await act(async () => {});
    expect(document.querySelector('[role="dialog"]')!.textContent).toContain(driveFoldersRefusalCopy(reason));
  }, { timeout: 4000 });
});

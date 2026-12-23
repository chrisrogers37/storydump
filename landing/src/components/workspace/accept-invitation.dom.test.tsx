// @vitest-environment jsdom
import { NextRequest, type NextResponse } from "next/server";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { POST } from "@/app/api/invitations/[token]/accept/route";
import { WORKSPACE_COOKIE } from "@/lib/session";
import { AcceptInvitation } from "./accept-invitation";

const { navigation, backend } = vi.hoisted(() => ({
  navigation: { push: vi.fn(), refresh: vi.fn() },
  backend: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => navigation }));
vi.mock("@/lib/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session")>()),
  getSessionToken: async () => "synthetic-session",
}));
vi.mock("@/lib/target-api", () => ({ targetFetch: backend }));

const JOINED = "11111111-1111-4111-8111-111111111111";
let answer: NextResponse;
let host: HTMLDivElement;
let root: Root;

/** Presses "Accept invitation", with this site's own route between the page and the API's answer. */
async function accept(apiAnswer: unknown) {
  backend.mockResolvedValue(apiAnswer);
  await act(async () => host.querySelector("button")!.click());
}

beforeEach(async () => {
  vi.clearAllMocks();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", async (path: string) => (answer = await POST(
    new NextRequest(`http://loopback.test${path}`, { method: "POST" }),
    { params: Promise.resolve({ token: "sample" }) },
  )));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<AcceptInvitation token="sample" />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

it("opens the workspace that was joined", async () => {
  await accept({ ok: true, data: { workspace_id: JOINED } });
  // The dashboard opens the workspace this cookie names.
  expect(answer.cookies.get(WORKSPACE_COOKIE)?.value).toBe(JOINED);
  expect(navigation.push).toHaveBeenCalledExactlyOnceWith("/dashboard");
});

it("leads someone who has already joined to their workspaces", async () => {
  await accept({ ok: false, status: 404, error: "not_acceptable" });
  expect(host.textContent).toContain("Already joined? Open your workspaces.");
  expect(host.querySelector('a[href="/workspaces"]')?.textContent).toBe("Open your workspaces");
  expect(navigation.push).not.toHaveBeenCalled();
});

it("offers the email check, then another account, when the address is not the invited one", async () => {
  await accept({ ok: false, status: 403, error: "identity_mismatch" });
  const ways = Array.from(host.querySelectorAll<HTMLElement>("a, button"));
  expect(ways.map((way) => way.textContent)).toEqual([
    "Accept invitation",
    "Verify your email",
    "Use a different account",
  ]);
  expect(ways.map((way) => way.dataset.variant)).toEqual(["default", "outline", undefined]);
  expect(ways[1].getAttribute("href")).toBe("/join/sample/start");
});

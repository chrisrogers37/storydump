import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import WelcomePage from "./page";

const stubs = vi.hoisted(() => ({
  entry: vi.fn(),
  invitations: vi.fn(),
  navigate: vi.fn(),
}));
vi.mock("@/lib/entry-session", () => ({ resolveEntrySession: stubs.entry }));
vi.mock("@/lib/workspaces", () => ({
  listMyInvitations: stubs.invitations,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({}), redirect: stubs.navigate }));

const unverified = { workspaces: [], displayName: "Example creator", emailNeedsVerification: true };
async function draw() {
  return renderToStaticMarkup(await WelcomePage());
}

beforeEach(() => {
  vi.clearAllMocks();
  stubs.entry.mockResolvedValue({ kind: "session", session: { ...unverified, emailNeedsVerification: false } });
  stubs.invitations.mockResolvedValue({ invitations: [], canResend: false });
  stubs.navigate.mockImplementation((destination) => { throw Error(destination); });
});

it.each([
  ["Example creator", "Welcome, Example creator."],
  ["Example Studio Inc.", "Welcome, Example Studio Inc."],
  ["", "Welcome."],
])("greets %j with %j", async (displayName, greeting) => {
  stubs.entry.mockResolvedValue({ kind: "session", session: { ...unverified, displayName, emailNeedsVerification: false } });
  const heading = (await draw()).match(/<h1[^>]*>(?:<span[^>]*>)?([^<]*)(?:<\/span>)?<\/h1>/)?.[1];
  expect(heading).toBe(greeting);
});

it("puts the existing invitation above a separate, collapsed creation choice", async () => {
  stubs.invitations.mockResolvedValue({
    invitations: [{
      id: "example", workspaceName: "Example studio", role: "member",
      inviterName: null, expiresAt: "2027-01-01T00:00:00Z",
    }],
    canResend: false,
  });
  const html = await draw();
  expect(html).toMatch(/An invitation for you.+Example studio.+<details[^>]*><summary[^>]*>Create your own workspace/);
  expect(html).not.toContain("autofocus");
  expect(html).not.toContain("Storydump posts your Instagram Stories on a schedule");
});

it("leads with mailbox proof without loading pending invitations", async () => {
  stubs.entry.mockResolvedValue({ kind: "session", session: unverified });
  const html = await draw();
  expect(html).toMatch(/href="\/auth\/google\?verify=mailbox".+Verify your email to see invitations.+Create your own workspace/);
  expect(html).not.toContain("autofocus");
  expect(stubs.invitations).not.toHaveBeenCalled();
});

it("lets a new owner name a workspace after an empty successful read", async () => {
  const html = await draw();
  expect(html).toContain("Create your own workspace");
  expect(html).toContain('autofocus=""');
  expect(html).not.toContain("<details");
});

it("leaves creation unavailable when the membership read failed", async () => {
  stubs.entry.mockResolvedValue({ kind: "session", session: { emailNeedsVerification: false, workspaces: null } });
  await expect(draw()).rejects.toThrow("/workspaces?context=unavailable");
  expect(stubs.invitations).not.toHaveBeenCalled();
});

it("says the account can't be opened right now, with a way to try again", async () => {
  stubs.entry.mockResolvedValue({ kind: "unavailable" });
  const html = await draw();
  expect(html).toContain("Your account can’t be opened right now.");
  expect(html).toContain('href="/welcome"');
});

it("keeps the returning workspace route", async () => {
  stubs.entry.mockResolvedValue({
    kind: "session",
    session: { emailNeedsVerification: false, workspaces: [{ id: "known", name: "Example", role: "member", state: "active" }] },
  });
  await expect(draw()).rejects.toThrow("/workspaces?context=choose");
  expect(stubs.invitations).not.toHaveBeenCalled();
});

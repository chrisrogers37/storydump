import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import JoinPage from "./page";

const getSession = vi.hoisted(() => vi.fn());
const invitationForLink = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session", () => ({ getSession }));
vi.mock("@/lib/workspaces", () => ({ invitationForLink }));
vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));

const SAM = { displayName: "Sam Rivera", email: "sam@example.com" };
const TODAY = "Accept to join the workspace and start posting together.";

beforeEach(() => {
  getSession.mockResolvedValue(SAM);
  invitationForLink.mockResolvedValue(null);
});

const page = async () =>
  renderToStaticMarkup(await JoinPage({ params: Promise.resolve({ token: "sample" }) }));

/** The line under "You're invited." */
async function line() {
  const html = await page();
  return html.match(/<\/h1><p[^>]*>(.*?)<\/p>/)?.[1].replace(/<\/?span[^>]*>/g, "");
}

// An invitation is accepted only with the address it was sent to, and two accounts can carry one name.
// An account has no address until one is verified.
it.each([
  ["Sam Rivera", "sam@example.com", "Signed in as Sam Rivera (sam@example.com)."],
  ["", "sam@example.com", "Signed in as sam@example.com."],
  ["Example Studio Inc.", undefined, "Signed in as Example Studio Inc."],
])("says who would accept, for the name %j and the address %j", async (displayName, email, who) => {
  getSession.mockResolvedValue({ displayName, email });
  expect((await page()).match(/(Signed in as [^<]*)<\/p><button[^>]*>Use a different account/)?.[1]).toBe(who);
});

it.each([
  [{ workspaceName: "Acme", role: "admin", inviterName: "Dana" }, "Dana invited you to Acme as an admin."],
  [{ workspaceName: "Acme", role: "member", inviterName: "Dana" }, "Dana invited you to Acme as a member."],
  [{ workspaceName: "Acme", role: "member", inviterName: null }, "You&#x27;re invited to Acme as a member."],
  [{ workspaceName: "Acme", role: "admin", inviterName: null }, "You&#x27;re invited to Acme as an admin."],
])("says who invites and to what, when the link's invitation is for this person", async (invitation, says) => {
  invitationForLink.mockResolvedValue(invitation);
  expect(await line()).toBe(`${says} ${TODAY}`);
  expect(invitationForLink).toHaveBeenCalledWith("sample");
});

it("shows a name as text and never as a link", async () => {
  const name = '<a href="https://example.com">Acme</a> https://example.com';
  invitationForLink.mockResolvedValue({ workspaceName: name, role: "member", inviterName: null });
  const says = await line();
  expect(says).toContain("&lt;a href=");
  expect(says).not.toMatch(/<a\b/);
});

it.each([
  ["there is nothing to name", () => invitationForLink.mockResolvedValue(null)],
  ["the read fails", () => invitationForLink.mockRejectedValue(new Error("synthetic"))],
])("says what it says to everybody, with Accept, when %s", async (_when, arrange) => {
  arrange();
  expect(await line()).toBe(TODAY);
  expect(await page()).toContain("Accept invitation");
});

it("names nothing before sign-in", async () => {
  getSession.mockResolvedValue(null);
  invitationForLink.mockResolvedValue({ workspaceName: "Acme", role: "admin", inviterName: "Dana" });
  const html = await page();
  expect(html).toContain("Sign in to see the invitation and accept it.");
  expect(html).not.toMatch(/Acme|Dana|as an admin|Accept invitation/);
});

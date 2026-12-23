import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import JoinPage from "./page";

const getSession = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session", () => ({ getSession }));
vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));

/** The line that says who would accept, with the "Use a different account" button under it. */
async function signedInAs(session: { displayName: string; email?: string }) {
  getSession.mockResolvedValue(session);
  const html = renderToStaticMarkup(await JoinPage({ params: Promise.resolve({ token: "sample" }) }));
  return html.match(/(Signed in as [^<]*)<\/p><button[^>]*>Use a different account/)?.[1];
}

// An invitation is accepted only with the address it was sent to, and two accounts can carry one name.
// An account has no address until one is verified.
it.each([
  ["Sam Rivera", "sam@example.com", "Signed in as Sam Rivera (sam@example.com)."],
  ["", "sam@example.com", "Signed in as sam@example.com."],
  ["Example Studio Inc.", undefined, "Signed in as Example Studio Inc."],
])("says who would accept, for the name %j and the address %j", async (displayName, email, line) => {
  expect(await signedInAs({ displayName, email })).toBe(line);
});

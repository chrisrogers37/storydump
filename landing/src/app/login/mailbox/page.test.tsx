import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import MailboxPage from "./page";

describe("mailbox verification", () => {
  it("submits the code to the same origin in the request body", async () => {
    const html = renderToStaticMarkup(await MailboxPage({ searchParams: Promise.resolve({}) }));
    expect(html).toMatch(/<form[^>]*action="\/auth\/google\/mailbox"[^>]*method="post"/);
    expect(html).toContain('autoComplete="one-time-code"');
    expect(html).toContain('name="code"');
    expect(html).toContain('pattern="[0-9]{8}"');
    expect(html).not.toContain('role="alert"');
  });

  it("tells the browser that held the sign-in how to retry", async () => {
    const html = renderToStaticMarkup(await MailboxPage({ searchParams: Promise.resolve({ error: "code" }) }));
    expect(html).toContain('role="alert"');
    expect(html).toContain('href="/auth/google?verify=mailbox"');
    expect(html).toContain("reopen your invitation or sign-up link");
  });
  it("lets a signed-in person continue or retry when email was unavailable", async () => {
    const html = renderToStaticMarkup(await MailboxPage({ searchParams: Promise.resolve({ error: "unavailable" }) }));
    expect(html).toContain('href="/welcome?continue=account"');
    expect(html).toContain('href="/auth/google?verify=mailbox"');
    expect(html).not.toContain("<form");
  });
});

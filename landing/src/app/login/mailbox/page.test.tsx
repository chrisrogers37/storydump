import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { siteConfig } from "@/config/site";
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

  it.each([undefined, "code"])("says what to do when no email comes (error: %s)", async (error) => {
    // The API sends no code to an address without a spot, and this page never
    // learns that: everyone reads these same words.
    const html = renderToStaticMarkup(await MailboxPage({ searchParams: Promise.resolve({ error }) }));
    expect(html.replaceAll("<br/>", "\n").split(/<[^>]+>/).join("")).toContain(
      [
        "No email after a few minutes, not even in spam? This address may not have a spot, or your link may no longer work.",
        "Did the link come to another address? Sign in with that one.",
        "Already signed up? Use the Google account you signed up with.",
        "New here? Join the waitlist.",
        "Still stuck? Contact us.",
      ].join("\n"),
    );
    expect(html).toMatch(/<a [^>]*href="\/login"[^>]*>Sign in<\/a>/);
    expect(html).toMatch(/<a [^>]*href="\/#waitlist"[^>]*>Join the waitlist<\/a>/);
    expect(html).toMatch(new RegExp(`<a [^>]*href="mailto:${siteConfig.contact.email}"[^>]*>Contact us</a>`));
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
    expect(html).not.toContain("No email after a few minutes");
  });
});

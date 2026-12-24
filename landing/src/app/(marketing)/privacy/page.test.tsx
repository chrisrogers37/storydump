// @vitest-environment jsdom
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import PrivacyPolicy from "./page"

describe("Privacy disclosures", () => {
  const html = renderToStaticMarkup(<PrivacyPolicy />)
  const page = new DOMParser().parseFromString(html, "text/html")
  const text = page.body.textContent.replace(/\s+/g, " ")

  it("identifies the email processor and makes the deletion contact actionable", () => {
    expect(page.querySelector('a[href="https://resend.com/legal/privacy-policy"]')).not.toBeNull()
    expect(text).toContain("verification codes")
    expect(text).toContain("If setup reminders are enabled")
    expect(text).toContain("Google display name, if available")
    expect(page.querySelector('#instagram-deletion a[href^="mailto:"]')).not.toBeNull()
  })

  it("explains the default, metadata and media use at the connection link", () => {
    expect(page.querySelector('#instagram-history a[href="#instagram-deletion"]')).not.toBeNull()
    expect(text).toContain("on by default when offered")
    expect(text).toContain("If you turn it off, we skip the import")
    expect(text).toContain("turn it on later in Posting mix when available")
    expect(text).toContain("If past posts are unavailable, we skip the import and save no choice")
    expect(text).toContain("like and comment counts")
    expect(text).toContain("without saving the caption")
    expect(text).toContain("preview or select")
  })

  it("separates source controls, deletion requests and workspace removal", () => {
    expect(text).toContain("Turning off past posts")
    expect(text).toContain("matching imports")
    expect(text).toContain("A person reviews each request before we remove a connection")
    expect(text).toContain("Until then the account stays connected and Storydump can keep posting to it")
    expect(text).toContain("When the review confirms that the request covers your current connection, we remove the stored Instagram token and profile details")
    expect(text).toContain("We do this by hand and first check that the account is yours")
    expect(text).toContain("A newer connection can stay active")
    expect(text).toContain("requests with no matches")
    expect(text).toContain("make a fresh connection")
    expect(text).toContain("equal shares")
    expect(text).toContain("stay excluded to prevent repeats")
    expect(text).toContain("no automatic expiry")
    expect(text).toContain("Apps and websites")
    expect(text).not.toContain("cleanup leaves the connection in place")
    expect(text).toContain("deletion receipts")
    expect(text).toContain("30-day grace period")
    expect(text).toContain("Settings › Workspace")
    expect(text).toContain("unlink Telegram in Settings › Connections")
    expect(text).not.toContain("permanently deleted 30 days later")
  })
})

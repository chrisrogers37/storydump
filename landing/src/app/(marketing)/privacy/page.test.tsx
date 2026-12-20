import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import PrivacyPolicy from "./page"

describe("Privacy disclosures", () => {
  const html = renderToStaticMarkup(<PrivacyPolicy />)
  const text = html.replace(/<[^>]*>/g, "").replace(/\s+/g, " ")

  it("identifies the email processor and makes the deletion contact actionable", () => {
    expect(html).toContain('href="https://resend.com/legal/privacy-policy"')
    expect(text).toContain("verification codes")
    expect(text).toContain("If setup reminders are enabled")
    expect(text).toContain("Google display name, if available")
    const deletion = html.split('id="instagram-deletion"')[1]?.split("</p>")[0]
    expect(deletion).toContain('href="mailto:')
  })

  it("explains the default, metadata and media use at the connection link", () => {
    expect(html).toContain('id="instagram-history"')
    expect(text).toContain("on by default when offered")
    expect(html).toContain('href="#instagram-deletion"')
    expect(html).toContain('id="instagram-deletion"')
    expect(text).toContain("like and comment counts")
    expect(text).toContain("without saving the caption")
    expect(text).toContain("preview or select")
  })

  it("separates source controls, deletion requests and workspace removal", () => {
    expect(text).toContain("Turning off past posts")
    expect(text).toContain("matching imports")
    expect(text).toContain("remove the stored Instagram token and profile details")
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

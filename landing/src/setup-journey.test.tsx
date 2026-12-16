/** Reading the setup journey requires neither a session nor a provider call. */
import { readFileSync } from "node:fs"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import Setup, { metadata as setupMetadata } from "@/app/(marketing)/setup/page"
import Instagram from "@/app/(marketing)/setup/instagram/page"
import Drive from "@/app/(marketing)/setup/media-organize/page"
import Telegram from "@/app/(marketing)/setup/connect/page"
import UseCases, { metadata as hubMetadata } from "@/app/(marketing)/use-cases/page"
import UseCase, { generateMetadata } from "@/app/(marketing)/use-cases/[slug]/page"
import { setupSections } from "@/components/setup/setup-nav"
import { useCases } from "@/lib/use-cases"

const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ")

describe("reading the web setup journey", () => {
  it("keeps access gated and presents a path from Google to web Queue", () => {
    const html = renderToStaticMarkup(<Setup />)
    expect(setupMetadata.description).toContain("Google Drive and Telegram are optional")
    expect(html).toContain('href="/#waitlist"')
    expect(text(html)).toMatch(/open it, sign in with Google, and verify your email if asked/)
    expect(text(html)).toMatch(/Name a new workspace or choose the one you joined/)
    expect(text(html)).toContain("account access and permission to publish content")
    expect(text(html)).toContain("your own past feed posts")
    expect(text(html)).toContain("It may find nothing to review")
    expect(text(html)).toContain("Post to Instagram for me")
    expect(text(html)).toContain("Posted myself")
    expect(html).toContain('href="/setup/media-organize"')
    expect(html).toContain('href="/setup/connect"')
  })

  it("makes Drive and Telegram optional branches, with a return to setup", () => {
    expect(setupSections).toEqual([
      { title: "Overview", href: "/setup" },
      { title: "Instagram Account", href: "/setup/instagram" },
      { title: "Google Drive (optional)", href: "/setup/media-organize" },
      { title: "Telegram (optional)", href: "/setup/connect" },
    ])
    const instagram = renderToStaticMarkup(<Instagram />)
    expect(instagram).toContain('href="/setup"')
    expect(instagram).not.toContain('href="/setup/media-organize"')
    expect(text(instagram)).toContain("account access and content publishing permissions")
    expect(text(instagram)).not.toContain("same API access")
    const drive = renderToStaticMarkup(<Drive />)
    expect(text(drive)).toContain("Google Drive is an optional source")
    expect(text(drive)).toMatch(/Equal shares.+Custom percentages.+Off.+older folder-only mix.+Automatic/)
    const telegram = renderToStaticMarkup(<Telegram />)
    expect(telegram).toContain('href="/setup"')
    expect(text(telegram)).toContain("Storydump checks for eligible media from your enabled sources")
    expect(text(telegram)).toContain("A Story waiting for a decision appears in the web Queue")
  })

  it("keeps the Quick Start's Library label and the publishing switch in sync", () => {
    const guide = readFileSync(new URL("../../documentation/guides/quickstart.md", import.meta.url), "utf8")
    const userGuide = guide.split("## I want to work on Storydump")[0]
    expect(userGuide).toContain("Telegram review cards are optional")
    expect(userGuide).toContain("**Library**")
    expect(userGuide.replace(/\s+/g, " ")).toContain("**Post to Instagram for me**")
    expect(guide.split("## Troubleshooting")[1]).toContain("**Library**")
    expect(guide).not.toContain("Media Library")
  })
})

describe("use-case pages", () => {
  it("offers the current waitlist while describing a conditional review", () => {
    const html = renderToStaticMarkup(<UseCases />)
    expect(text(html)).toContain("eligible media")
    expect(html).toContain('id="waitlist"')
    expect(text(html)).toContain("Free during beta")
    expect(hubMetadata.openGraph).not.toMatchObject({ title: expect.stringMatching(/every day/i) })
  })

  it.each(useCases)("shares the setup path on $slug", async ({ slug }) => {
    const params = Promise.resolve({ slug })
    const [page, metadata] = await Promise.all([UseCase({ params }), generateMetadata({ params })])
    const html = renderToStaticMarkup(page)
    const section = html.split("Setup, in short")[1]?.split("</section>")[0] ?? ""
    expect(section).toContain('href="#waitlist"')
    expect(section).toContain('href="/setup/instagram"')
    expect(section).toContain('href="/setup"')
    expect(section).toContain('href="/setup/connect"')
    expect(text(section)).toContain("Google Drive is another optional source.")
    expect(text(section)).toContain("open Queue on the web for any Story waiting for a decision")
    expect(text(section)).toContain("Telegram review is optional")
    expect(section).not.toContain('href="/setup/media-organize"')
    expect(JSON.stringify(metadata)).not.toMatch(/every day|one tap posts|today’s Story|right on time/i)
    expect(html).toContain('id="waitlist"')
  })
})

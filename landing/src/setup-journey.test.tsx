/** Reading the setup journey requires neither a session nor a provider call. */
import { readFileSync } from "node:fs"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import { Sidebar } from "@/components/dashboard/sidebar"
import Setup, { metadata as setupMetadata } from "@/app/(marketing)/setup/page"
import Instagram from "@/app/(marketing)/setup/instagram/page"
import Drive from "@/app/(marketing)/setup/media-organize/page"
import Telegram from "@/app/(marketing)/setup/connect/page"
import UseCases, { metadata as hubMetadata } from "@/app/(marketing)/use-cases/page"
import UseCase, { generateMetadata } from "@/app/(marketing)/use-cases/[slug]/page"
import { setupSections } from "@/components/setup/setup-nav"
import sitemap from "@/app/sitemap"
import { pathForUseCase, useCases } from "@/lib/use-cases"

vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  usePathname: () => "/dashboard/media",
}))

const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ")

function expectConsentOrder(prose: string) {
  expect(prose.replace(/\*\*/g, "").replace(/\s+/g, " ")).toMatch(
    /Use my past posts as a content source.+On for a new connection.+Continue to Instagram.+account access and content publishing permissions/,
  )
}

function expectMemberPath(prose: string) {
  expect(prose.replace(/\*\*/g, "").replace(/\s+/g, " ")).toMatch(
    /joined.+as a member.+straight to Queue.+waiting Stories.+workspace owner or admin to connect Instagram or change the posting schedule/i,
  )
}

function expectCheckGuidance(prose: string) {
  const guidance = prose.replace(/\*\*/g, "").replace(/\s+/g, " ")
  expect(guidance).toMatch(/Overview[^.]*sources[^.]*content/i)
  expect(guidance).not.toMatch(/Overview[^.]*next scheduled check/i)
  expect(guidance).toMatch(/Queue[^.]*\. [^.]*All view is empty[^.]*next scheduled check when available/i)
}

describe("reading the web setup journey", () => {
  it("keeps access gated and presents a path from Google to web Queue", () => {
    const html = renderToStaticMarkup(<Setup />)
    expect(setupMetadata.description).toContain("eligible Instagram posts or a Google Drive folder")
    expect(html).toContain('href="/#waitlist"')
    expect(text(html)).toMatch(/open it, sign in with Google, and verify your email if asked/)
    expectMemberPath(text(html))
    expect(text(html)).toMatch(/If you.+setting up a workspace, choose it or create a new one/)
    expectConsentOrder(text(html))
    expect(text(html)).toContain("your own past feed posts")
    expect(text(html)).toMatch(/past posts are off or unavailable.+Google Drive folder/)
    expectCheckGuidance(text(html))
    expect(text(html)).toMatch(/Overview.+no posts match/i)
    expect(text(html)).toContain("It may find nothing to review")
    expect(text(html)).toContain("Post to Instagram for me")
    expect(text(html)).toContain("Posted myself")
    expect(html).toContain('href="/setup/media-organize"')
    expect(html).toContain('href="/setup/connect"')
  })

  it("presents Drive as a media source and Telegram as optional, with a return to setup", () => {
    expect(setupSections).toEqual([
      { title: "Overview", href: "/setup" },
      { title: "Instagram Account", href: "/setup/instagram" },
      { title: "Google Drive folders", href: "/setup/media-organize" },
      { title: "Telegram (optional)", href: "/setup/connect" },
    ])
    const instagram = renderToStaticMarkup(<Instagram />)
    expect(instagram).toContain('href="/setup"')
    expect(instagram).not.toContain('href="/setup/media-organize"')
    expectMemberPath(text(instagram))
    expectConsentOrder(text(instagram))
    expect(text(instagram)).toContain("Reconnecting keeps your saved past-posts setting")
    expect(text(instagram)).not.toContain("same API access")
    const drive = renderToStaticMarkup(<Drive />)
    expect(text(drive)).toMatch(/skip Google Drive.+eligible past posts.+off or unavailable.+Add folder/i)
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
    expectMemberPath(userGuide)
    expectConsentOrder(userGuide)
    expectCheckGuidance(userGuide)
    const label = "Library"
    expect(text(renderToStaticMarkup(<Sidebar />))).toContain(label)
    expect(userGuide).toContain(`**${label}**`)
    expect(userGuide.replace(/\s+/g, " ")).toContain("**Post to Instagram for me**")
    expect(guide.split("## Troubleshooting")[1]).toContain(`**${label}**`)
    expect(guide).not.toMatch(/\bmedia library\b/i)
  })
  it("keeps the README's two connection explanations in the same order", () => {
    const readme = readFileSync(new URL("../../README.md", import.meta.url), "utf8")
    const workflow = readme.split("## How it works")[1].split("2. The worker")[0]
    expect(workflow.replace(/\s+/g, " ")).toMatch(
      /past-posts choice.+On for a new connection.+Continue to Instagram.+account access and content publishing permissions/,
    )
    const setup = readme.split("### 5. Connect media and set the schedule on the web")[1].split("## The")[0]
    expectConsentOrder(setup)
    expect(setup).toMatch(/joined a workspace as a member, open Queue to review waiting Stories/)
    expect(setup.replace(/\s+/g, " ")).toContain(
      "Ask a workspace owner or admin to connect Instagram or change the posting schedule.",
    )
  })

  it("dates the updated search pages and keeps the optional Telegram guide out of the sitemap", () => {
    const pages = [
      "/setup",
      "/setup/instagram",
      "/setup/media-organize",
      "/use-cases",
      ...useCases.map(({ slug }) => pathForUseCase(slug)),
    ]
    const sitemapEntries = sitemap()
    for (const path of pages) {
      const entry = sitemapEntries.find(({ url }) => new URL(url).pathname === path)
      expect(Date.parse(String(entry?.lastModified)), path).toBeGreaterThanOrEqual(Date.parse("2026-12-15"))
    }
    expect(sitemapEntries.some(({ url }) => new URL(url).pathname === "/setup/connect")).toBe(false)
  })
})

describe("use-case pages", () => {
  it("offers the current waitlist while describing a conditional review", () => {
    const html = renderToStaticMarkup(<UseCases />)
    expect(text(html)).toContain("eligible media")
    expect(html).toContain('id="waitlist"')
    expect(text(html)).toContain("Free during beta")
    expect(hubMetadata.openGraph).not.toMatchObject({ title: expect.stringMatching(/every day/i) })
    const subtitle = new URLSearchParams({
      subtitle: "Eligible past posts or Drive folders, with web or Telegram review.",
    })
    expect(hubMetadata.openGraph?.images).toMatchObject([{ url: expect.stringContaining(subtitle.toString()) }])
  })

  it("explains when scheduled suggestions need Drive in the introduction", async () => {
    const params = Promise.resolve({ slug: "google-drive-to-instagram-stories" })
    const html = renderToStaticMarkup(await UseCase({ params }))
    const intro = text(html.split("</h1>")[1]?.split("</p>")[0] ?? "")
    expect(intro).toContain("read-only")
    expect(intro).toMatch(
      /past posts are off or unavailable.+enable a Drive folder with eligible media for scheduled suggestions/i,
    )
    expect(intro).not.toContain("optional source")
  })

  it.each(useCases)("shares the setup path on $slug", async ({ slug }) => {
    const params = Promise.resolve({ slug })
    const [page, metadata] = await Promise.all([UseCase({ params }), generateMetadata({ params })])
    const html = renderToStaticMarkup(page)
    const section = html.split("Setup, in short")[1]?.split("</section>")[0] ?? ""
    expect(section).toContain('href="#waitlist"')
    expect(section).toContain('href="/setup/instagram"')
    expect(section).toContain('href="/setup"')
    expect(section).toContain('href="/setup/media-organize"')
    expect(section).toContain('href="/setup/connect"')
    expectMemberPath(text(section))
    expect(text(section)).toMatch(/sign in with Google and choose or create a workspace\. In Settings, choose Connect Instagram/)
    expect(text(section)).toMatch(/choose whether to reuse your own past feed posts before selecting Continue to Instagram/)
    expect(text(section)).toMatch(
      /past posts are off or unavailable.+scheduled suggestions need an enabled Google Drive folder with eligible media/i,
    )
    expect(text(section)).not.toContain("optional source")
    expect(text(section)).toContain("open Queue on the web for any Story waiting for a decision")
    expect(text(section)).toContain("Telegram review is optional")
    expect(JSON.stringify(metadata)).not.toMatch(/every day|one tap posts|today’s Story|right on time/i)
    expect(html).toContain('id="waitlist"')
  })
})

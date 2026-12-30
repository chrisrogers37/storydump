import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import MarketingLayout from "@/app/(marketing)/layout"
import Home, { metadata } from "@/app/(marketing)/page"
import { siteConfig } from "@/config/site"
import { Hero } from "./hero"

vi.mock("next/navigation", () => ({ usePathname: () => "/" }))

describe("homepage hero enrollment", () => {
  const page = renderToStaticMarkup(
    <MarketingLayout><Home /></MarketingLayout>,
  )
  const hero = renderToStaticMarkup(<Hero />)

  it("points the keyboard and sticky shortcuts at one hero anchor", () => {
    expect(page).toContain('href="#main"')
    expect(page).toContain('href="#waitlist"')
    expect(page.match(/id="main"/g)).toHaveLength(1)
    expect(page.match(/id="waitlist"/g)).toHaveLength(1)
    expect(page.match(/id="waitlist-footer"/g)).toHaveLength(1)
  })

  it("renders a labeled email field and the current offer before interaction", () => {
    expect(hero).toMatch(/<label\b[^>]*for="waitlist-email-hero"[^>]*>Email address<\/label>/)
    const email = hero.match(/<input\b[^>]*id="waitlist-email-hero"[^>]*>/)?.[0]
    expect(email).toContain('type="email"')
    expect(email).toContain('autoComplete="email"')
    expect(hero).toContain("Join the waitlist")
    expect(hero).toContain("We email invitations in small batches")
    expect(hero).toContain("Free during beta · No credit card required")
    expect(hero).toContain('href="/demo"')
    expect(hero).toContain('href="/login"')
  })

  it("names the use case in search and keeps the approved share card", () => {
    expect(metadata.title).toContain("Instagram Story Ideas")
    expect(metadata.openGraph?.title).toBe(`${siteConfig.homeTitle} | Storydump`)
    expect(page).toContain('href="/blog/turn-old-instagram-posts-into-stories"')
  })

  it("explains when scheduled suggestions need Drive", () => {
    expect(page).toContain("If past posts are off or unavailable, scheduled suggestions need an enabled Google Drive folder")
  })
})

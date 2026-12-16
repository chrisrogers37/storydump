import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import MarketingLayout from "@/app/(marketing)/layout"
import Home from "@/app/(marketing)/page"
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
    expect(hero).toContain("Join the waitlist")
    expect(hero).toContain("Free during beta · No credit card required")
    expect(hero).toContain('href="/demo"')
    expect(hero).toContain('href="/login"')
  })
})

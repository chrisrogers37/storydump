import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import { Header } from "@/components/layout/header"
import { Hero } from "./hero"
import { FinalCTA } from "./final-cta"

vi.mock("next/navigation", () => ({ usePathname: () => "/" }))

describe("homepage hero enrollment", () => {
  const header = renderToStaticMarkup(createElement(Header))
  const hero = renderToStaticMarkup(createElement(Hero))
  const closing = renderToStaticMarkup(createElement(FinalCTA))

  it("points the keyboard and sticky shortcuts at one hero anchor", () => {
    expect(header).toContain('href="#main"')
    expect(header).toContain('href="#waitlist"')
    const forms = hero + closing
    expect(forms.match(/id="waitlist"/g)).toHaveLength(1)
    expect(forms.match(/id="waitlist-footer"/g)).toHaveLength(1)
  })

  it("renders a labeled email field and the current offer before interaction", () => {
    expect(hero).toContain('for="waitlist-email-hero"')
    expect(hero).toContain('id="waitlist-email-hero"')
    expect(hero).toContain("Join the waitlist")
    expect(hero).toContain("Free during beta · No credit card required")
    expect(hero).toContain('href="/demo"')
    expect(hero).toContain('href="/login"')
  })
})

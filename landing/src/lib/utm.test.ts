import { describe, expect, it } from "vitest"
import { utmFrom } from "./utm"

/** The tag kept from an address whose `utm_source` is *value*. */
function kept(value: string): string | undefined {
  return utmFrom(new URLSearchParams({ utm_source: value })).utm_source
}

describe("campaign tags", () => {
  it("keeps what campaign tools write, percent signs included", () => {
    for (const tag of ["newsletter", "Spring sale | US (18-24), v2", "Lookalike 1%", "Spring%20Sale", "frühling_2026"]) {
      expect(kept(tag)).toBe(tag)
    }
  })

  it("cuts a longer tag at 100 characters", () => {
    expect(kept("😀".repeat(101))).toBe("😀".repeat(100))
  })

  it("drops an email address, encoded any number of times, and a control character", () => {
    for (const value of ["me@example.com", "me%40example.com", "me%252540example.com", "a\nb"]) {
      expect(kept(value)).toBeUndefined()
    }
  })
})

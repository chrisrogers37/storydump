import { describe, expect, it } from "vitest"
import { COMMON_DOMAINS, joinPress, suggestAddress } from "./email-typo"

/**
 * The waitlist form's "Did you mean …?": a domain one keystroke from a common
 * one gets the common one, and a real domain gets nothing.
 */
describe("a likely typo in an address's domain", () => {
  it("knows the ten common domains", () => {
    expect([...COMMON_DOMAINS]).toEqual([
      "gmail.com",
      "yahoo.com",
      "hotmail.com",
      "outlook.com",
      "icloud.com",
      "aol.com",
      "live.com",
      "msn.com",
      "me.com",
      "proton.me",
    ])
  })

  // For each common domain: two neighbours swapped, a letter missing, a letter
  // extra and a letter wrong.
  it.each([
    ["gmial.com", "gmal.com", "gmaill.com", "gnail.com", "gmail.com"],
    ["yhaoo.com", "yaho.com", "yahooo.com", "yshoo.com", "yahoo.com"],
    ["hotmial.com", "hotmal.com", "hottmail.com", "hotmsil.com", "hotmail.com"],
    ["otulook.com", "outlok.com", "outllook.com", "outlool.com", "outlook.com"],
    ["iclodu.com", "iclod.com", "icloudd.com", "icloid.com", "icloud.com"],
    ["alo.com", "al.com", "aoll.com", "aok.com", "aol.com"],
    ["lvie.com", "liv.com", "livee.com", "livr.com", "live.com"],
    ["mns.com", "sn.com", "msnn.com", "mdn.com", "msn.com"],
    ["em.com", "m.com", "mee.com", "mw.com", "me.com"],
    ["porton.me", "proto.me", "protonn.me", "protin.me", "proton.me"],
  ])("suggests a domain one keystroke from it: %s, %s, %s and %s for %s", (...typed) => {
    const meant = typed.pop()
    for (const domain of typed) {
      expect(suggestAddress(`name@${domain}`), domain).toBe(`name@${meant}`)
    }
  })

  it.each(COMMON_DOMAINS.filter((d) => d.endsWith(".com")))(
    "suggests %s for a swapped, missing, extra or wrong letter in .com",
    (meant) => {
      const name = meant.slice(0, -".com".length)
      for (const ending of [".cmo", ".cm", ".comm", ".con"]) {
        expect(suggestAddress(`name@${name}${ending}`), ending).toBe(`name@${meant}`)
      }
    },
  )

  it("keeps the part before the @ as typed, and reads the domain in any case", () => {
    expect(suggestAddress("First.Last+tag@GMIAL.com")).toBe("First.Last+tag@gmail.com")
  })

  it.each([...COMMON_DOMAINS, "mail.com", "email.com", "ymail.com", "my.com", "example.com"])(
    "suggests nothing for %s, a real domain",
    (domain) => {
      expect(suggestAddress(`name@${domain}`)).toBeNull()
      expect(suggestAddress(`name@${domain.toUpperCase()}`)).toBeNull()
    },
  )

  it.each(["name@gmial", "name@gmial.", "name@.com", "name@", "name", "@gmial.com"])(
    "suggests nothing for %s, which has no whole domain",
    (address) => {
      expect(suggestAddress(address)).toBeNull()
    },
  )
})

describe("a Join press", () => {
  it("shows the suggestion on the first press, and sends the address as typed on the second", () => {
    expect(joinPress("name@gmial.com", null)).toEqual({ send: false, suggestion: "name@gmail.com" })
    expect(joinPress("name@gmial.com", "name@gmial.com")).toEqual({ send: true })
  })

  it("sends at once when there is nothing to suggest", () => {
    expect(joinPress("name@gmail.com", null)).toEqual({ send: true })
    expect(joinPress("name@mail.com", null)).toEqual({ send: true })
  })

  it("checks an address that changed after the suggestion was shown", () => {
    expect(joinPress("name@yaho.com", "name@gmial.com")).toEqual({
      send: false,
      suggestion: "name@yahoo.com",
    })
  })
})

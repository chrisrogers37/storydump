import { describe, expect, it } from "vitest"
import { COMMON_DOMAINS, joinPress, suggestAddress } from "./email-typo"

/**
 * The waitlist form's "Did you mean …?": a domain one keystroke from a common
 * one gets the common one. For aol.com, live.com, msn.com and me.com the
 * keystroke has to be in the ending: one keystroke in a name that short makes
 * another short name, and many of those are real mail domains.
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

  // For each common domain with a name of five letters or more: two
  // neighbours swapped, a letter missing, a letter extra and a letter wrong.
  it.each([
    ["gmial.com", "gmal.com", "gmaill.com", "gnail.com", "gmail.com"],
    ["yhaoo.com", "yaho.com", "yahooo.com", "yshoo.com", "yahoo.com"],
    ["hotmial.com", "hotmal.com", "hottmail.com", "hotmsil.com", "hotmail.com"],
    ["otulook.com", "outlok.com", "outllook.com", "outlool.com", "outlook.com"],
    ["iclodu.com", "iclod.com", "icloudd.com", "icloid.com", "icloud.com"],
    ["porton.me", "proto.me", "protonn.me", "protin.me", "proton.me"],
  ])("suggests a domain one keystroke from it: %s, %s, %s and %s for %s", (...typed) => {
    const meant = typed.pop()
    for (const domain of typed) {
      expect(suggestAddress(`name@${domain}`), domain).toBe(`name@${meant}`)
    }
  })

  // Every .com common domain, aol.com, live.com, msn.com and me.com included.
  it.each(COMMON_DOMAINS.filter((d) => d.endsWith(".com")))(
    "suggests %s for a swapped, missing, extra or wrong letter in .com",
    (meant) => {
      const name = meant.slice(0, -".com".length)
      for (const ending of [".cmo", ".cm", ".comm", ".con"]) {
        expect(suggestAddress(`name@${name}${ending}`), ending).toBe(`name@${meant}`)
      }
    },
  )

  it.each([
    ["aon.com", "aol.com"],
    ["avl.com", "aol.com"],
    ["love.com", "live.com"],
    ["jive.com", "live.com"],
    ["msg.com", "msn.com"],
    ["msc.com", "msn.com"],
    ["man.com", "msn.com"],
    ["ge.com", "me.com"],
  ])("suggests nothing for %s, a real mail domain one letter from %s", (domain) => {
    expect(suggestAddress(`name@${domain}`)).toBeNull()
  })

  // Two neighbours swapped, a letter missing, a letter extra and a letter
  // wrong, in the name.
  it.each([
    ["aol.com", "alo.com", "al.com", "aoll.com", "aok.com"],
    ["live.com", "lvie.com", "liv.com", "livee.com", "livr.com"],
    ["msn.com", "mns.com", "sn.com", "msnn.com", "mdn.com"],
    ["me.com", "em.com", "m.com", "mee.com", "mw.com"],
  ])("fixes only the ending of %s: %s, %s, %s and %s get nothing", (common, ...typed) => {
    for (const domain of typed) {
      expect(suggestAddress(`name@${domain}`), `${domain}, near ${common}`).toBeNull()
    }
  })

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

/**
 * Each press returns `suggestedFor`, which the form gives the next press: the
 * address a suggestion was shown for, or null.
 */
describe("a Join press", () => {
  it("shows the suggestion on the first press, and sends the address as typed on the second", () => {
    expect(joinPress("name@gmial.com", null)).toEqual({
      send: false,
      suggestion: "name@gmail.com",
      suggestedFor: "name@gmial.com",
    })
    expect(joinPress("name@gmial.com", "name@gmial.com")).toEqual({ send: true, suggestedFor: "name@gmial.com" })
  })

  it("sends the address as typed again on a press after a send that failed or found the list busy", () => {
    const shown = joinPress("name@gmial.com", null)
    const sent = joinPress("name@gmial.com", shown.suggestedFor)
    expect(sent).toEqual({ send: true, suggestedFor: "name@gmial.com" })
    expect(joinPress("name@gmial.com", sent.suggestedFor)).toEqual({ send: true, suggestedFor: "name@gmial.com" })
  })

  it("sends at once when there is nothing to suggest", () => {
    expect(joinPress("name@gmail.com", null)).toEqual({ send: true, suggestedFor: null })
    expect(joinPress("name@mail.com", null)).toEqual({ send: true, suggestedFor: null })
    expect(joinPress("name@aon.com", null)).toEqual({ send: true, suggestedFor: null })
  })

  it("checks an address that changed after the suggestion was shown", () => {
    expect(joinPress("name@yaho.com", "name@gmial.com")).toEqual({
      send: false,
      suggestion: "name@yahoo.com",
      suggestedFor: "name@yaho.com",
    })
  })
})

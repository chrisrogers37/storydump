import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import Home, { metadata } from "@/app/(marketing)/page"
import UseCasePage from "@/app/(marketing)/use-cases/[slug]/page"
import { exampleAsset, examples } from "@/lib/demo/creator-examples"
import { faqs } from "@/config/faqs"
import { ACTION_LABELS, actionsFor } from "@/lib/intents"
import { Hero } from "./hero"
import { StoryPair } from "./story-pair"
import { StoryReview } from "./story-review"

vi.mock("next/navigation", () => ({ usePathname: () => "/" }))

describe("the manual Story example", () => {
  const hero = renderToStaticMarkup(<Hero />)
  const review = renderToStaticMarkup(<StoryReview />)
  const page = renderToStaticMarkup(<Home />)

  it("uses one local image for the feed, the caption-free Story and the review", () => {
    const asset = exampleAsset(examples[0])
    expect(hero.match(/<img [^>]*src="[^"]+"/g)).toHaveLength(2)
    expect(hero.split(`src="${asset}"`)).toHaveLength(3)
    expect(review.split(`src="${asset}"`)).toHaveLength(2)
    expect(hero).toContain("The full image in a vertical Story")
    expect(hero).not.toMatch(/<text[ >]/)
  })

  it("offers the five creator examples as accessible controls with a small image budget", () => {
    expect(new Set(examples.map(item => item.id)).size).toBe(5)
    for (const item of examples) {
      const file = readFileSync(fileURLToPath(new URL(`../../../public${exampleAsset(item)}`, import.meta.url)))
      expect(file.toString("ascii", 8, 12)).toBe("WEBP")
      expect(file.byteLength).toBeLessThanOrEqual(100 * 1024)
      expect(hero).toContain(`aria-label="${item.label}"`)
    }
  })

  it("keeps the gallery controls disabled until the browser can handle a choice", () => {
    const buttons = renderToStaticMarkup(<StoryPair />).match(/<button\b[^>]*>/g) ?? []
    expect(buttons).toHaveLength(examples.length + 1)
    for (const button of buttons) expect(button).toContain('disabled=""')
  })

  it("explains the source, example and decision before the waitlist even without JS", () => {
    const phrases = [
      "professional Instagram feed",
      "6 months ago",
      "Story preview",
      "Example only",
      "We bring back an old post.",
      "Story it or skip it?",
      "You or a teammate decide.",
      "In this example, you post in Instagram.",
      'id="waitlist"',
    ]
    let last = -1
    for (const phrase of phrases) {
      const index = hero.indexOf(phrase)
      expect(index, phrase).toBeGreaterThan(last)
      last = index
    }
  })

  it("keeps manual decisions informational and consistent with Queue", () => {
    const labels = actionsFor({ state: "awaiting_approval" }, false).map((action) => ACTION_LABELS[action])
    expect([...review.matchAll(/<dt[^>]*>([^<]+)<\/dt>/g)].map((m) => m[1])).toEqual(labels)
    expect(review).not.toContain("<button")
    expect(review).toContain("Some checks find no match")
    expect(review).toContain("After you post in Instagram")
    expect(review).toContain("whole workspace")
    expect(review).toContain("indefinitely")
    expect(page).not.toMatch(/Post now|one tap posts|let a rule you set approve/i)
  })

  it.each(["approve-instagram-stories-in-telegram", "instagram-stories-for-online-stores"])(
    "links the practice decision on %s to the sample Queue",
    async (slug) => {
      const page = await UseCasePage({ params: Promise.resolve({ slug }) })
      const html = renderToStaticMarkup(page)
      expect(html).toMatch(/href="\/demo\/queue"[^>]*>[^<]*sample Queue<\/a>\. Nothing posts there\./)
    },
  )

  it("keeps the FAQ, its analytics labels and the page description in step", () => {
    for (const { question } of faqs) expect(page).toContain(question)
    const schema = [...page.matchAll(/<script type="application\/ld\+json">([^<]+)<\/script>/g)]
      .map((m) => JSON.parse(m[1]))
    expect(schema.find((entry) => entry["@type"] === "SoftwareApplication").description).toBe(metadata.description)
    expect(schema.find((entry) => entry["@type"] === "FAQPage").mainEntity).toEqual(
      faqs.map(({ question, answer }) => ({
        "@type": "Question", name: question, acceptedAnswer: { "@type": "Answer", text: answer },
      })),
    )
  })
})

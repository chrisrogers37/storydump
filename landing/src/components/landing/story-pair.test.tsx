import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it, vi } from "vitest"
import Home, { metadata } from "@/app/(marketing)/page"
import UseCasePage from "@/app/(marketing)/use-cases/[slug]/page"
import { exampleAsset, examples } from "@/lib/demo/creator-examples"
import { faqs } from "@/config/faqs"
import { ACTION_LABELS, actionsFor } from "@/lib/intents"
import { Hero } from "./hero"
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

  it("loads that image once, at the size the screen needs, ahead of everything else", () => {
    const [post, story] = hero.match(/<img [^>]*>/g)!
    for (const attribute of [/ srcSet="[^"]+"/, / sizes="[^"]+"/]) {
      expect(story.match(attribute)![0]).toBe(post.match(attribute)![0])
    }
    for (const image of [post, story]) expect(image).toMatch(/ loading="eager" fetchPriority="high"/)
    expect(review.match(/<img [^>]*>/)![0]).toContain('loading="lazy"')
    expect(review.match(/<img [^>]*>/)![0]).not.toContain("fetchPriority")
  })

  it("stands still: one choice for a visitor to make, and one button, the form's", () => {
    expect(hero.match(/<button\b[^>]*>/g)).toEqual([expect.stringContaining('type="submit"')])
    expect(hero.match(/<input\b[^>]*type="radio"[^>]*>/g)).toHaveLength(examples.length)
    expect(hero).not.toMatch(/animate-|carousel/)
  })

  it("names the creators, shows the pair, then the form, then what happens and who decides, even without JS", () => {
    const phrases = [
      "Give past posts",
      ...examples.map((example) => example.label),
      "Feed post",
      "6 months ago",
      "Story preview",
      "Example only",
      'id="waitlist"',
      "Free during beta · No credit card required",
      "Storydump can suggest photos from your professional Instagram feed.",
      "We bring back an old post.",
      "Story it or skip it?",
      "You or a teammate decide.",
      "In this example, you post in Instagram.",
      "See a sample workspace",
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

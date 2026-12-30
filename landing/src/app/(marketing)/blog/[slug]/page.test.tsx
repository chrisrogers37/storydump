// @vitest-environment jsdom

import { flushSync } from "react-dom"
import { createRoot } from "react-dom/client"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { WaitlistLink } from "@/components/layout/waitlist-link"
import { posts } from "@/lib/blog"
import { demoFor, exampleAsset, examples } from "@/lib/demo/creator-examples"
import { ACTION_LABELS } from "@/lib/intents"
import { capture } from "@/lib/posthog"
import BlogIndex, { metadata as blogMetadata } from "../page"
import BlogPost, { generateMetadata } from "./page"

const route = vi.hoisted(() => ({ path: "/" }))
vi.mock("next/navigation", () => ({ usePathname: () => route.path }))
vi.mock("@/lib/posthog", () => ({ capture: vi.fn() }))

const guides = [
  "automate-instagram-stories",
  "google-drive-instagram-integration",
  "telegram-instagram-approval-workflow",
]

async function article(slug: string) {
  route.path = `/blog/${slug}`
  const params = Promise.resolve({ slug })
  const page = document.createElement("div")
  page.innerHTML = renderToStaticMarkup(await BlogPost({ params }))
  const copy = [...page.querySelectorAll("h1, h2, p, li")].map((node) => node.textContent).join(" ")
  return { page, copy, metadata: await generateMetadata({ params }) }
}

it.each(guides)("%s separates the sample, invitation and live publishing", async (slug) => {
  const { page, copy, metadata } = await article(slug)
  const summary = page.querySelector("header p")!.textContent
  expect(metadata.openGraph?.description).toBe(summary)
  const subtitle = new URLSearchParams({ subtitle: summary }).toString()
  expect(metadata.openGraph?.images).toMatchObject([{ url: expect.stringContaining(subtitle) }])
  expect(page.querySelector('a[href="/demo"]')?.textContent).toMatch(/sample workspace/i)
  expect(copy).toMatch(/no account needed.+nothing posts/i)
  expect(copy).toMatch(/invitation.+small batches/i)
  expect(copy).toContain("supported professional Instagram account")
  expect(copy).toContain(ACTION_LABELS.mark_posted)
  expect(copy).toMatch(/direct publishing/i)
  expect(copy).toMatch(/rule.+without a tap/i)
  expect(copy).not.toMatch(
    /nothing posts until|before anything posts|one.tap approval|one tap (puts|settles)|brings it to your team on time|to get a spot/i,
  )
})

it.each(["/blog", ...posts.map(post => `/blog/${post.slug}`)])(
  "%s lets readers join in place without leaving for signup",
  async (path) => {
    route.path = path
    const content = path === "/blog" ? <BlogIndex /> : await BlogPost({
      params: Promise.resolve({ slug: path.slice("/blog/".length) }),
    })
    const page = document.createElement("div")
    page.innerHTML = renderToStaticMarkup(<><WaitlistLink>Join</WaitlistLink>{content}</>)
    expect(page.querySelector("a")?.getAttribute("href")).toBe("#waitlist")
    if (path !== "/blog") {
      expect(page.querySelector('article header a[href="#waitlist"]')?.textContent).toBe("Join the waitlist")
    }
    expect(page.querySelectorAll("#waitlist")).toHaveLength(1)
    expect(page.querySelectorAll("form")).toHaveLength(1)
    const cta = page.querySelector("#waitlist")!
    expect(cta.querySelector('label[for="waitlist-email-footer"]')?.textContent).toBe("Email address")
    expect(cta.querySelector('input[type="email"]')?.getAttribute("autocomplete")).toBe("email")
    expect(cta.querySelector('button[type="submit"]')?.textContent).toBe("Join the waitlist")
    expect(cta.textContent).toMatch(/invitation.+small batches/i)
    expect(cta.textContent).toContain("Free during beta · No credit card required")
    expect(page.querySelector('a[href="/#waitlist"], a[href^="/auth/"]')).toBeNull()
  },
)

it("keeps the home waitlist as the fallback on pages without a form", () => {
  route.path = "/privacy"
  expect(renderToStaticMarkup(<WaitlistLink>Join</WaitlistLink>)).toContain('href="/#waitlist"')
})

it("counts each shortcut once and lets the browser follow the fragment", () => {
  route.path = "/blog/turn-old-instagram-posts-into-stories"
  const host = document.createElement("div")
  const root = createRoot(host)
  vi.mocked(capture).mockClear()
  try {
    flushSync(() => root.render(<>
      <WaitlistLink>Header</WaitlistLink>
      <WaitlistLink location="blog_post">Article</WaitlistLink>
    </>))
    for (const link of host.querySelectorAll("a")) {
      const click = new MouseEvent("click", { bubbles: true, cancelable: true })
      link.dispatchEvent(click)
      expect(click.defaultPrevented).toBe(false)
    }
    expect(vi.mocked(capture).mock.calls).toEqual([
      ["CTA Click", { location: "header" }],
      ["CTA Click", { location: "blog_post" }],
    ])
  } finally {
    root.unmount()
  }
})

it("links the old-post guide from the index and carries each photo into sample review", async () => {
  const slug = "turn-old-instagram-posts-into-stories"
  expect(blogMetadata.title).toMatch(/Instagram Stor/)
  expect(renderToStaticMarkup(<BlogIndex />)).toContain(`href="/blog/${slug}"`)
  const { page, copy, metadata } = await article(slug)
  expect(metadata.alternates?.canonical).toBe(`/blog/${slug}`)
  expect(copy).toMatch(/sample Queue.+no account needed.+nothing posts/i)
  expect(copy).toMatch(/you or a teammate decide.+you share the Story in Instagram.+Posted myself/i)
  const links = [...page.querySelectorAll('a[href^="/demo/queue"]')]
  expect(new Set(links.map(link => link.getAttribute("href"))).size).toBe(3)
  for (const link of links) {
    const image = link.closest("li")?.querySelector("img")
    const photo = examples.find(item => exampleAsset(item) === image?.getAttribute("src"))
    expect(photo).toBeDefined()
    expect(link.getAttribute("href")).toBe(demoFor(photo!, "/demo/queue"))
  }
})

it.each(guides)("%s explains when scheduled suggestions need Drive", async (slug) => {
  const { copy } = await article(slug)
  expect(copy).toMatch(/past posts are off or unavailable.+scheduled suggestions need an enabled (Google )?Drive folder with eligible media/i)
  expect(copy).not.toMatch(/optional Google Drive|Drive (is|and Telegram are) (an )?optional/i)
})

it("distinguishes an approval from a receipt, including a change to manual posting", async () => {
  const { copy } = await article("automate-instagram-stories")
  expect(copy).toMatch(/Telegram is optional/i)
  expect(copy).toMatch(/no match/i)
  expect(copy).toMatch(/Approve.+asks Storydump to post/i)
  expect(copy).toMatch(/dry run.+simulates/i)
  expect(copy).toMatch(/next attempt.+already in progress can finish/i)
})

it.each(["automate-instagram-stories", "google-drive-instagram-integration"])(
  "%s describes cleanup checks without promising a deletion deadline",
  async (slug) => {
    const { copy } = await article(slug)
    expect(copy).toMatch(/requests? deletion.+check for.+older than 48 hours.+can take longer/i)
    expect(copy).not.toMatch(/deleted once it is 48 hours old/i)
  },
)

it("explains that syncing Drive files and selecting a Story happen separately", async () => {
  const { copy } = await article("google-drive-instagram-integration")
  expect(copy).toMatch(/Google Drive.+read-only/i)
  expect(copy).toMatch(/Sync Now.+request/i)
  expect(copy).toMatch(/scheduled check.+eligible/i)
  expect(copy).not.toMatch(/checks right away|ready for the schedule|joins the rotation at the next sync/i)
})

it("keeps web review independent of Telegram and explains the disabled publishing path", async () => {
  const { copy } = await article("telegram-instagram-approval-workflow")
  expect(copy).toMatch(/Telegram is optional.+web Queue/i)
  expect(copy).toMatch(/workspace members.+linked/i)
  expect(copy).toMatch(/Post now.+off.+leaves the Story waiting/i)
  expect(copy).not.toMatch(/anyone can take it|every content schedule needs|one schedule and one posting mix/i)
})

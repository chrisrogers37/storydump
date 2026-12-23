// @vitest-environment jsdom

import { renderToStaticMarkup } from "react-dom/server"
import { expect, it } from "vitest"
import { ACTION_LABELS } from "@/lib/intents"
import BlogPost, { generateMetadata } from "./page"

const guides = [
  "automate-instagram-stories",
  "google-drive-instagram-integration",
  "telegram-instagram-approval-workflow",
]

async function article(slug: string) {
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
  expect(page.querySelector('footer a[href="/#waitlist"]')?.textContent).toBe("Join the waitlist")
  expect(copy).toMatch(/invitation.+small batches/i)
  expect(copy).toContain("supported professional Instagram account")
  expect(copy).toContain(ACTION_LABELS.mark_posted)
  expect(copy).toMatch(/direct publishing/i)
  expect(copy).toMatch(/rule.+without a tap/i)
  expect(copy).not.toMatch(
    /nothing posts until|before anything posts|one.tap approval|one tap (puts|settles)|brings it to your team on time|to get a spot/i,
  )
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

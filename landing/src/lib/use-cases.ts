/**
 * The /use-cases pages: what each is called, where it lives and what it
 * tells search engines and social cards. The body copy is in
 * `app/(marketing)/use-cases/[slug]/_content/`. Each page owns one search
 * intent the home page can't, and says only what the product does;
 * `home-claims-contract.test.ts` scans both.
 */
export interface UseCase {
  slug: string
  /** The search title; the root layout's template adds " | Storydump". */
  seoTitle: string
  /** The meta description. */
  description: string
  /** The social card's lines; the subtitle is at most 100 characters. */
  ogTitle: string
  ogSubtitle: string
  /** The mono kicker above the H1. */
  eyebrow: string
  /** The H1. */
  title: string
  /** The page's name in the footer and in "More use cases". */
  navLabel: string
  /** The closing section's heading. */
  closing: string
  lastModified: string
}

export const useCases = [
  {
    slug: "google-drive-to-instagram-stories",
    seoTitle: "Google Drive to Instagram Stories",
    description:
      "Use a read-only Google Drive folder as a source for eligible Instagram Stories. Review waiting Stories in the web Queue.",
    ogTitle: "Google Drive to Instagram Stories",
    ogSubtitle: "Use your Drive folders as a source and review waiting Stories in Queue.",
    eyebrow: "Use case · Google Drive",
    title: "Use Google Drive as a source for Instagram Stories",
    navLabel: "Google Drive",
    closing: "Use the media you already keep in Drive.",
    lastModified: "2026-10-07",
  },
  {
    slug: "evergreen-instagram-stories",
    seoTitle: "Evergreen Instagram Stories From Your Library",
    description:
      "Reuse eligible photos and videos from your own Instagram past posts or Google Drive in your Story rotation.",
    ogTitle: "Evergreen content, back on your Story",
    ogSubtitle: "Reuse eligible photos and videos from past posts or Drive.",
    eyebrow: "Use case · Evergreen content",
    title: "Recycle your evergreen content into Instagram Stories",
    navLabel: "Evergreen content",
    closing: "Put your archive back on your Story.",
    lastModified: "2026-10-07",
  },
  {
    slug: "approve-instagram-stories-in-telegram",
    seoTitle: "Instagram Story Approval Workflow in Telegram",
    description:
      "Review waiting Instagram Stories in the web Queue or via cards in an optional linked Telegram group.",
    ogTitle: "Approve Stories in your team’s Telegram",
    ogSubtitle: "Review Stories on the web or with cards in your linked group.",
    eyebrow: "Use case · Team approvals",
    title: "Approve Instagram Stories in your team’s Telegram group",
    navLabel: "Team approvals",
    closing: "Give your team a place to review Stories.",
    lastModified: "2026-10-07",
  },
  {
    slug: "instagram-stories-for-online-stores",
    seoTitle: "Instagram Stories for Small Online Stores",
    description:
      "Plan Instagram Stories for your shop using eligible past posts or product photos in Drive. Review them in Queue.",
    ogTitle: "Instagram Stories for small online stores",
    ogSubtitle: "Give product shots, restocks and behind-the-scenes media another turn.",
    eyebrow: "Use case · Online stores",
    title: "Instagram Stories for your online store",
    navLabel: "Online stores",
    closing: "Put your shop’s media to work in Stories.",
    lastModified: "2026-10-20",
  },
] as const satisfies readonly UseCase[]

export type UseCaseSlug = (typeof useCases)[number]["slug"]

/** The index page that lists them all. */
export const useCasesPath = "/use-cases"

export const pathForUseCase = (slug: UseCaseSlug) => `${useCasesPath}/${slug}`

export function getUseCase(slug: string) {
  return useCases.find((useCase) => useCase.slug === slug)
}

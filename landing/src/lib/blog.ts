import { formatCalendarDate } from "@/lib/zoned-dates"

export interface BlogPost {
  slug: string
  title: string
  description: string
  /** First published, YYYY-MM-DD. */
  date: string
  /** Set when the content changes after publication, YYYY-MM-DD. */
  updated?: string
  /** A shorter title for search results, when `title` plus " | Storydump" runs past 60 characters. */
  seoTitle?: string
  readTime: string
  keywords: string[]
}

export const posts: BlogPost[] = [
  {
    slug: "turn-old-instagram-posts-into-stories",
    title: "How to Turn Old Instagram Posts Into Stories",
    description:
      "Three ways to give an old photo a fresh angle, from the studio to the DJ booth.",
    date: "2026-12-30",
    readTime: "2 min read",
    keywords: [
      "turn old Instagram posts into Stories",
      "Instagram Story ideas for creators",
    ],
  },
  {
    slug: "automate-instagram-stories",
    title: "What Can You Automate in Instagram Stories?",
    description:
      "Find older photos and choose when to review a Story yourself or let a rule approve it.",
    date: "2026-10-10",
    updated: "2026-12-30",
    readTime: "2 min read",
    keywords: [
      "automate instagram stories",
      "instagram story automation",
      "auto post instagram stories",
      "schedule instagram stories automatically",
    ],
  },
  {
    slug: "google-drive-instagram-integration",
    title: "How to Use Google Drive for Instagram Stories",
    seoTitle: "How to Post Instagram Stories From Google Drive",
    description:
      "Choose which Drive folders to use and see how a photo gets from your Library to a Story.",
    date: "2026-10-06",
    updated: "2026-12-30",
    readTime: "2 min read",
    keywords: [
      "google drive instagram integration",
      "instagram google drive",
      "upload google drive to instagram",
      "instagram content from google drive",
    ],
  },
  {
    slug: "telegram-instagram-approval-workflow",
    title: "Approving Instagram Stories in Telegram",
    description:
      "See who can act on a Telegram card, what Post now does and why a Story might already be approved.",
    date: "2026-10-04",
    updated: "2026-12-30",
    readTime: "2 min read",
    keywords: [
      "telegram bot for instagram",
      "instagram content approval",
      "telegram instagram bot",
      "instagram story approval workflow",
    ],
  },
]

export function getPost(slug: string): BlogPost | undefined {
  return posts.find((p) => p.slug === slug)
}

/** The date a reader sees: "Updated …" once a post has been revised, or else when it was first published. */
export function postDateLabel(post: BlogPost): string {
  const date = formatCalendarDate(post.updated ?? post.date, { year: "numeric", month: "long", day: "numeric" })
  return post.updated ? `Updated ${date}` : date
}

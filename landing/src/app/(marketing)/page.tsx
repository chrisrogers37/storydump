import type { Viewport } from "next"
import { Hero } from "@/components/landing/hero"
import { StoryReview } from "@/components/landing/story-review"
import { FAQ } from "@/components/landing/faq"
import { FinalCTA } from "@/components/landing/final-cta"
import { StructuredData } from "@/components/landing/structured-data"
import { siteConfig } from "@/config/site"
import { examples } from "@/lib/demo/creator-examples"
import { pageMetadata } from "@/lib/seo"

export const metadata = pageMetadata({
  title: siteConfig.homeTitle,
  description: siteConfig.description,
  path: "/",
  ogSubtitle: siteConfig.socialSubtitle,
})

/** A phone browser's own bar continues the wall. */
export const viewport: Viewport = { themeColor: examples[0].wall }

export default function Home() {
  return (
    <>
      <StructuredData />
      <Hero />
      <StoryReview />
      <FAQ />
      <FinalCTA heading="Give your archive a second look." headingClassName="text-balance" />
    </>
  )
}

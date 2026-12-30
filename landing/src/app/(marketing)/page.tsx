import { Hero } from "@/components/landing/hero"
import { StoryReview } from "@/components/landing/story-review"
import { FAQ } from "@/components/landing/faq"
import { FinalCTA } from "@/components/landing/final-cta"
import { StructuredData } from "@/components/landing/structured-data"
import { siteConfig } from "@/config/site"
import { pageMetadata } from "@/lib/seo"

export const metadata = {
  ...pageMetadata({
    title: siteConfig.homeTitle,
    description: siteConfig.description,
    path: "/",
    ogSubtitle: siteConfig.socialSubtitle,
  }),
  // Name the use case in search while keeping the homepage share card.
  title: "Instagram Story Ideas From Your Past Posts",
}

export default function Home() {
  return (
    <>
      <StructuredData />
      <Hero />
      <StoryReview />
      <FAQ />
      <FinalCTA heading="Find your next Story in your feed." headingClassName="text-balance" />
    </>
  )
}

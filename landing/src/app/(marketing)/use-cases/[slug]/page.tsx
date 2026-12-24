import type { Metadata } from "next"
import Link from "next/link"
import { notFound } from "next/navigation"
import { FinalCTA } from "@/components/landing/final-cta"
import { HeroSignup } from "@/components/landing/hero-signup"
import { TextLink } from "@/components/landing/text-link"
import { JsonLd } from "@/components/seo/json-ld"
import type { Tracked } from "@/lib/analytics"
import { breadcrumbList } from "@/lib/json-ld"
import { noindexMetadata, pageMetadata } from "@/lib/seo"
import { getUseCase, pathForUseCase, useCases, useCasesPath, type UseCaseSlug } from "@/lib/use-cases"
import { evergreen } from "./_content/evergreen"
import { googleDrive } from "./_content/google-drive"
import { onlineStores } from "./_content/online-stores"
import { Section, type UseCaseContent } from "./_content/shared"
import { teamApprovals } from "./_content/team-approvals"

const content: Record<UseCaseSlug, UseCaseContent> = {
  "google-drive-to-instagram-stories": googleDrive,
  "evergreen-instagram-stories": evergreen,
  "approve-instagram-stories-in-telegram": teamApprovals,
  "instagram-stories-for-online-stores": onlineStores,
}

// Each shared setup step links to its guide.
const setupSteps: { text: string; href: string; link: string; track?: Tracked }[] = [
  { text: "Join the waitlist. We’re inviting people in small batches, and we’ll email you when your spot is ready.", href: "#waitlist", link: "Join the waitlist", track: { event: "CTA Click", props: { location: "use_case" } } },
  { text: "Make sure your Instagram account is a professional account (Business or Creator).", href: "/setup/instagram", link: "Instagram account guide" },
  { text: "Once you have access, sign in with Google and choose or create a workspace. In Settings, choose Connect Instagram. If offered, choose whether to reuse your own past feed posts before selecting Continue to Instagram.", href: "/setup", link: "Setup guide" },
  { text: "If Instagram past posts are off or unavailable, scheduled suggestions need an enabled Google Drive folder with eligible media.", href: "/setup/media-organize", link: "Google Drive folder guide" },
  { text: "Check your schedule and open Queue on the web for any Story waiting for a decision. Telegram review is optional.", href: "/setup/connect", link: "Optional Telegram guide" },
]

// An unknown slug is a 404 at routing, like the blog's.
export const dynamicParams = false

export function generateStaticParams() {
  return useCases.map(({ slug }) => ({ slug }))
}

type Params = Promise<{ slug: string }>

export async function generateMetadata({ params }: { params: Params }): Promise<Metadata> {
  const useCase = getUseCase((await params).slug)
  if (!useCase) return noindexMetadata
  return pageMetadata({
    title: useCase.seoTitle,
    description: useCase.description,
    path: pathForUseCase(useCase.slug),
    ogTitle: useCase.ogTitle,
    ogSubtitle: useCase.ogSubtitle,
  })
}

export default async function UseCasePage({ params }: { params: Params }) {
  const useCase = getUseCase((await params).slug)
  if (!useCase) notFound()
  const { slug } = useCase
  const { lede, visual, body } = content[slug]

  return (
    <>
      <JsonLd
        data={breadcrumbList([
          { name: "Home", path: "/" },
          { name: "Use cases", path: useCasesPath },
          { name: useCase.seoTitle, path: pathForUseCase(slug) },
        ])}
      />

      <section className="bg-paper py-14 md:py-20">
        <div className="mx-auto grid max-w-6xl items-center gap-12 px-4 lg:grid-cols-[1.25fr_1fr]">
          <div>
            <p className="kicker text-tap-ink">{useCase.eyebrow}</p>
            <h1 className="section-title mt-4 md:text-[4.25rem]">{useCase.title}</h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed text-ink/80">{lede}</p>
            <HeroSignup />
          </div>
          {visual}
        </div>
      </section>

      <div className="mx-auto max-w-3xl px-4 py-16 md:py-20">
        {body}

        <Section title="Setup, in short">
          <p>
            If you joined a workspace as a member, go straight to Queue to review
            waiting Stories. Ask a workspace owner or admin to connect Instagram
            or change the posting schedule.
          </p>
          <ol className="space-y-4 pt-2">
            {setupSteps.map((step, i) => (
              <li key={step.href} className="flex gap-4">
                <span
                  aria-hidden="true"
                  className="flex size-8 shrink-0 items-center justify-center rounded-full bg-ink font-mono text-sm text-white"
                >
                  {i + 1}
                </span>
                <p className="pt-1 leading-relaxed text-ink/80">
                  {step.text}{" "}
                  <TextLink href={step.href} track={step.track}>
                    {step.link}
                  </TextLink>
                </p>
              </li>
            ))}
          </ol>
        </Section>
      </div>

      <FinalCTA heading={useCase.closing} headingClassName="" />

      <nav aria-labelledby="more-heading" className="py-14">
        <div className="mx-auto max-w-3xl px-4">
          <h2 id="more-heading" className="kicker text-ink/60">
            More use cases
          </h2>
          <ul className="mt-4 flex flex-wrap gap-3">
            {useCases
              .filter((other) => other.slug !== slug)
              .map((other) => (
                <li key={other.slug}>
                  <Link
                    href={pathForUseCase(other.slug)}
                    className="inline-flex rounded-full border border-ink/15 px-4 py-2 text-sm font-semibold text-ink transition-colors hover:border-tap-ink hover:text-tap-ink"
                  >
                    {other.navLabel}
                  </Link>
                </li>
              ))}
          </ul>
        </div>
      </nav>
    </>
  )
}

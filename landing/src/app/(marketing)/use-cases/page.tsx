import type { Metadata } from "next"
import Link from "next/link"
import { ArrowRight } from "lucide-react"
import { FinalCTA } from "@/components/landing/final-cta"
import { HeroSignup } from "@/components/landing/hero-signup"
import { JsonLd } from "@/components/seo/json-ld"
import { breadcrumbList } from "@/lib/json-ld"
import { pageMetadata } from "@/lib/seo"
import { pathForUseCase, useCases, useCasesPath } from "@/lib/use-cases"

export const metadata: Metadata = pageMetadata({
  title: "Instagram Stories Use Cases",
  description:
    "How creators and small teams prepare Instagram Stories from eligible past posts or Google Drive and review them on the web or in Telegram.",
  path: useCasesPath,
  ogTitle: "Make more of the media you already have.",
  ogSubtitle: "Eligible past posts or Drive folders, with web or Telegram review.",
})

export default function UseCasesIndex() {
  return (
    <>
      <JsonLd
        data={breadcrumbList([
          { name: "Home", path: "/" },
          { name: "Use cases", path: useCasesPath },
        ])}
      />

      <section className="bg-paper py-14 md:py-20">
        <div className="mx-auto max-w-6xl px-4">
          <p className="kicker text-tap-ink">Use cases</p>
          <h1 className="section-title mt-4 max-w-4xl md:text-[4.25rem]">
            Make more of the media you already have.
          </h1>
          <p className="mt-6 max-w-2xl text-lg leading-relaxed text-ink/80">
            Storydump checks your enabled sources for eligible media during your
            posting window. See how creators and teams use past Instagram
            posts, Drive folders and the web Queue.
          </p>
          <HeroSignup />
        </div>
      </section>

      <div className="mx-auto max-w-6xl px-4 py-16 md:py-20">
        <ul className="grid gap-6 md:grid-cols-2">
          {useCases.map((useCase) => (
            <li key={useCase.slug}>
              <Link
                href={pathForUseCase(useCase.slug)}
                className="group flex h-full flex-col rounded-2xl border border-ink/10 bg-white p-6 transition-colors hover:border-tap-ink md:p-8"
              >
                <p className="kicker text-tap-ink">{useCase.navLabel}</p>
                <h2 className="mt-3 page-title text-2xl text-ink md:text-3xl">
                  {useCase.title}
                </h2>
                <p className="mt-3 flex-1 leading-relaxed text-ink/80">{useCase.description}</p>
                <span className="mt-5 inline-flex items-center gap-1 text-sm font-semibold text-ink group-hover:text-tap-ink">
                  See how it works <ArrowRight aria-hidden="true" className="size-4" />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </div>

      <FinalCTA heading="Try Storydump with your own media" headingClassName="" />
    </>
  )
}

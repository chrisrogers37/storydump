import { SampleLink } from "./example-selection"
import { ArrowRight } from "lucide-react"
import { TextLink, linkClass } from "@/components/landing/text-link"
import { WaitlistForm } from "@/components/landing/waitlist-form"

/** The top-of-page signup: the form, the locked price line, Sign in and the sample workspace. */
export function HeroSignup({ compact = false }: { compact?: boolean }) {
  return (
    <>
      <div className={compact ? "max-w-lg" : "mt-8 max-w-xl"}>
        <WaitlistForm variant="hero" />
      </div>
      <p className={compact ? "mt-2 text-sm text-ink-muted" : "mt-4 text-sm text-ink/70"}>
        Free during beta · No credit card required{" "}
        <span className="whitespace-nowrap">
          {compact ? "· " : "· Already using Storydump? "}
          <TextLink href="/login" track={{ event: "Sign In Click", props: { location: "hero" } }}>
            Sign in
          </TextLink>
        </span>
      </p>
      <p className={compact ? "text-sm" : "mt-3 text-sm"}>
        <SampleLink
          track={{ event: "Sample Workspace Click", props: { location: "hero" } }}
          className={compact ? `${linkClass} inline-flex min-h-11 items-center gap-2 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring` : linkClass}
        >
          See a sample workspace
          {compact && <ArrowRight aria-hidden="true" className="size-4" />}
        </SampleLink>
      </p>
    </>
  )
}

import { SampleLink } from "./example-selection"
import { ArrowRight } from "lucide-react"
import { TextLink, linkClass } from "@/components/landing/text-link"
import { WaitlistForm } from "@/components/landing/waitlist-form"

const compactSampleLink = `${linkClass} inline-flex min-h-11 items-center gap-2 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring`

// One map per layout, so the two variants are read side by side.
const layouts = {
  compact: {
    form: "max-w-lg",
    note: "mt-2 text-sm text-ink-muted",
    signIn: "· ",
    sample: "text-sm",
    link: compactSampleLink,
  },
  full: {
    form: "mt-8 max-w-xl",
    note: "mt-4 text-sm text-ink/70",
    signIn: "· Already using Storydump? ",
    sample: "mt-3 text-sm",
    link: linkClass,
  },
}

/** The top-of-page signup: the form, the locked price line, Sign in and the sample workspace. */
export function HeroSignup({ compact = false }: { compact?: boolean }) {
  const layout = compact ? layouts.compact : layouts.full
  return (
    <>
      <div className={layout.form}>
        <WaitlistForm variant="hero" />
      </div>
      <p className={layout.note}>
        <span className="block">We email invitations in small batches.</span>
        Free during beta · No credit card required{" "}
        <span className="whitespace-nowrap">
          {layout.signIn}
          <TextLink href="/login" track={{ event: "Sign In Click", props: { location: "hero" } }}>
            Sign in
          </TextLink>
        </span>
      </p>
      <p className={layout.sample}>
        <SampleLink
          track={{ event: "Sample Workspace Click", props: { location: "hero" } }}
          className={layout.link}
        >
          See a sample workspace
          {compact && <ArrowRight aria-hidden="true" className="size-4" />}
        </SampleLink>
      </p>
    </>
  )
}

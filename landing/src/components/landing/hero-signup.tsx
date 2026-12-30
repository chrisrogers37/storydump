import { ArrowRight } from "lucide-react"
import { SampleLink } from "@/components/landing/example-selection"
import { TextLink, linkClass } from "@/components/landing/text-link"
import { WaitlistForm } from "@/components/landing/waitlist-form"
import { cn } from "@/lib/utils"

// One map per layout, so the two variants are read side by side.
const layouts = {
  wall: {
    form: "max-w-lg",
    note: "mt-2.5 text-[0.8125rem] leading-snug",
    signIn: "· ",
    // 44px for a thumb, below the pill's edge and without a taller line.
    link: "pt-2.5 pb-4.5",
  },
  page: {
    form: "mt-8 max-w-xl",
    note: "mt-4 text-sm text-ink/70",
    signIn: "· Already using Storydump? ",
    link: undefined,
  },
}

/** The top-of-page signup: the form, the locked price line and Sign in; on a
 *  page of its own also the sample workspace, which the homepage's first
 *  screen shows after its words. */
export function HeroSignup({ wall = false }: { wall?: boolean }) {
  const layout = wall ? layouts.wall : layouts.page
  return (
    <>
      <div className={layout.form}>
        <WaitlistForm variant="hero" wall={wall} />
      </div>
      <p className={layout.note}>
        <span className="block">We email invitations in small batches.</span>
        Free during beta · No credit card required{" "}
        <span className="whitespace-nowrap">
          {layout.signIn}
          <TextLink href="/login" className={layout.link} track={{ event: "Sign In Click", props: { location: "hero" } }}>
            Sign in
          </TextLink>
        </span>
      </p>
      {!wall && (
        <p className="mt-3 text-sm">
          <SampleWorkspaceLink />
        </p>
      )}
    </>
  )
}

export function SampleWorkspaceLink({ className, arrow = false }: { className?: string; arrow?: boolean }) {
  return (
    <SampleLink
      track={{ event: "Sample Workspace Click", props: { location: "hero" } }}
      className={cn(linkClass, className)}
    >
      See a sample workspace
      {arrow && <ArrowRight aria-hidden="true" className="size-4" />}
    </SampleLink>
  )
}

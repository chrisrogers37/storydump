import { TextLink } from "@/components/landing/text-link"
import { WaitlistForm } from "@/components/landing/waitlist-form"

export function BlogWaitlist() {
  return (
    <section
      id="waitlist"
      aria-labelledby="blog-waitlist-heading"
      className="mt-12 scroll-mt-20 rounded-3xl bg-paper px-5 py-10 text-center text-ink sm:p-12"
    >
      <h2 id="blog-waitlist-heading" className="page-title text-3xl text-balance sm:text-4xl">
        Find your next Story in your feed.
      </h2>
      <p className="mx-auto mt-4 max-w-md text-pretty text-ink/80">
        You’ll need a supported professional Instagram account.
        We email invitations in small batches as spots open.
      </p>
      <WaitlistForm variant="footer" className="mx-auto mt-6 max-w-lg" />
      <p className="mt-3 text-sm text-ink-muted">Free during beta · No credit card required</p>
      <p className="mt-6 text-sm">
        Try the <TextLink href="/demo">sample workspace</TextLink>.
        No account needed. Nothing posts.
      </p>
    </section>
  )
}

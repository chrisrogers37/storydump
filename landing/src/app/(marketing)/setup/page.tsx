import type { Metadata } from "next"
import { pageMetadata } from "@/lib/seo"
import Link from "next/link"
import { ArrowRight } from "lucide-react"
import { Checklist } from "@/components/setup/checklist"
import { StepCard } from "@/components/setup/step-card"
import { UiTerm } from "@/components/setup/ui-term"
import { buttonVariants } from "@/components/ui/button"

export const metadata: Metadata = pageMetadata({
  title: "Getting Started",
  description:
    "Connect a supported professional Instagram account, choose a source, and review Stories in the web Queue. Google Drive and Telegram are optional.",
  path: "/setup",
})

const prerequisites = [
  { label: "A Google account to sign in" },
  { label: "Access through the waitlist or a workspace invitation" },
  { label: "A supported professional Instagram account (Business or Creator)" },
]

export default function SetupOverview() {
  return (
    <div>
      <h1 className="page-title text-4xl text-ink">
        Getting Started with Storydump
      </h1>
      <p className="mt-4 text-lg text-muted-foreground">
        Connect Instagram, choose where your Stories come from, and review them
        in the web Queue. Google Drive and Telegram are optional.
      </p>

      <div className="mt-8">
        <h2 className="text-xl font-semibold">What You&apos;ll Need</h2>
        <div className="mt-4">
          <Checklist items={prerequisites} />
        </div>
      </div>

      <div className="mt-10">
        <h2 className="text-xl font-semibold">Setup, step by step</h2>
        <p className="mt-2 text-muted-foreground">
          Join the <Link href="/#waitlist" className="underline underline-offset-4">waitlist</Link>{" "}
          if you need access. If you have an invitation or a link to claim your spot,
          open it, sign in with Google, and verify your email if asked. Name a new
          workspace or choose the one you joined.
        </p>
        <div className="mt-6 space-y-8">
          <StepCard number={1} title="Connect Instagram">
            <p>
              In <UiTerm>Settings &rarr; Accounts</UiTerm>, choose{" "}
              <UiTerm>Connect Instagram</UiTerm>. Instagram asks for account
              access and permission to publish content. If the option is available,
              choose whether to reuse eligible media from your own past feed posts.{" "}
              <Link href="/setup/instagram" className="underline underline-offset-4 hover:text-foreground">
                Instagram account guide
              </Link>
            </p>
          </StepCard>
          <StepCard number={2} title="Check your sources and schedule">
            <p>
              In <UiTerm>Settings &rarr; General</UiTerm>, check{" "}
              <UiTerm>Posting mix</UiTerm> and your posting window and time
              zone. If no past posts qualify, check the source settings or{" "}
              <Link href="/setup/media-organize" className="underline underline-offset-4 hover:text-foreground">
                add a Google Drive folder
              </Link>{" "}
              for media you want to use.
            </p>
            <p className="mt-2">
              To edit the schedule, change <UiTerm>Posts per day</UiTerm>,{" "}
              <UiTerm>Start hour</UiTerm>, <UiTerm>End hour</UiTerm> or{" "}
              <UiTerm>Time zone</UiTerm>, then choose <UiTerm>Save Schedule</UiTerm>.
            </p>
          </StepCard>
          <StepCard number={3} title="Review in Queue">
            <p>
              A scheduled check looks for eligible media. It may find nothing
              to review. Open <UiTerm>Queue</UiTerm> on the web to see anything
              waiting for you. With <UiTerm>Post to Instagram for me</UiTerm>{" "}
              off, post it yourself in Instagram and choose <UiTerm>Posted myself</UiTerm>{" "}
              afterward. When direct publishing is enabled, your approval settings
              determine which Stories need a decision. Dry run simulates publishing.
            </p>
          </StepCard>
          <StepCard number={4} title="Link Telegram (optional)">
            <p>
              If your team wants review cards in chat too, you can link a
              Telegram group.{" "}
              <Link href="/setup/connect" className="underline underline-offset-4 hover:text-foreground">
                How to link Telegram
              </Link>
            </p>
          </StepCard>
        </div>
      </div>

      <Link href="/setup/instagram" className={buttonVariants({ className: "mt-10" })}>
        Start with Instagram
        <ArrowRight aria-hidden="true" className="h-4 w-4" />
      </Link>
    </div>
  )
}

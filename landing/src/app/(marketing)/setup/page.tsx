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
    "Connect a professional account, use eligible Instagram posts or a Google Drive folder, and review Stories in the web Queue. Telegram is optional.",
  path: "/setup",
})

const prerequisites = [
  { label: "A Google account to sign in" },
  { label: "Access through the waitlist or a workspace invitation" },
  { label: "For workspace setup, a supported professional Instagram account (Business or Creator)" },
]

export default function SetupOverview() {
  return (
    <div>
      <h1 className="page-title text-4xl text-ink">
        Getting Started with Storydump
      </h1>
      <p className="mt-4 text-lg text-muted-foreground">
        Connect Instagram and review Stories in the web Queue. If you use
        eligible past posts from your account, you can skip Google Drive.
        Telegram is optional.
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
          open it, sign in with Google, and verify your email if asked.
        </p>
        <p className="mt-2 text-muted-foreground">
          If you joined as a member, choose the workspace you joined and go
          straight to <UiTerm>Queue</UiTerm> to review any waiting Stories. Ask a
          workspace owner or admin to connect Instagram or change the posting
          schedule.
        </p>
        <p className="mt-2 text-muted-foreground">
          If you&apos;re setting up a workspace, choose it or create a new one,
          then follow these steps.
        </p>
        <div className="mt-6 space-y-8">
          <StepCard number={1} title="Connect Instagram">
            <p>
              In <UiTerm>Settings &rarr; Connections</UiTerm>, choose{" "}
              <UiTerm>Connect Instagram</UiTerm>. If Storydump offers{" "}
              <UiTerm>Use my past posts as a content source</UiTerm>, it starts
              On for a new connection. Choose whether to reuse eligible media
              from your own past feed posts, then select{" "}
              <UiTerm>Continue to Instagram</UiTerm>. On Instagram&apos;s screen,
              review the account access and content publishing permissions.{" "}
              <Link href="/setup/instagram" className="underline underline-offset-4 hover:text-foreground">
                Instagram account guide
              </Link>
            </p>
          </StepCard>
          <StepCard number={2} title="Check your sources and schedule">
            <p>
              If past posts are off or unavailable, you’ll need to{" "}
              <Link href="/setup/media-organize" className="underline underline-offset-4 hover:text-foreground">
                add a Google Drive folder
              </Link>{" "}
              with eligible photos or videos. Check which sources are on in{" "}
              <UiTerm>Settings &rarr; Publishing &rarr; Posting mix</UiTerm>.
            </p>
            <p className="mt-2">
              On <UiTerm>Overview</UiTerm>, check your sources and how much
              content is available. If no posts match, look there for the
              reason before changing your settings.
            </p>
            <p className="mt-2">
              In <UiTerm>Settings &rarr; Publishing</UiTerm>, check your time zone
              and posting window. To edit the schedule, change <UiTerm>Posts per day</UiTerm>,{" "}
              <UiTerm>Start hour</UiTerm>, <UiTerm>End hour</UiTerm> or{" "}
              <UiTerm>Time zone</UiTerm>, then choose <UiTerm>Save Schedule</UiTerm>.
            </p>
          </StepCard>
          <StepCard number={3} title="Review in Queue">
            <p>
              A scheduled check looks for eligible media. It may find nothing
              to review. Open <UiTerm>Queue</UiTerm> on the web to see anything
              waiting for you. If the <UiTerm>All</UiTerm> view is empty, it
              shows the next scheduled check when available.
            </p>
            <p className="mt-2">
              With <UiTerm>Post to Instagram for me</UiTerm>{" "}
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

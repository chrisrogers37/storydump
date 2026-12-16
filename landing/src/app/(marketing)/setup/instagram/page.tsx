import type { Metadata } from "next"
import { pageMetadata } from "@/lib/seo"
import Link from "next/link"
import { ArrowLeft } from "lucide-react"
import { StepCard } from "@/components/setup/step-card"
import { Screenshot } from "@/components/setup/screenshot"
import { UiTerm } from "@/components/setup/ui-term"
import { buttonVariants } from "@/components/ui/button"
import { SetupPager } from "@/components/setup/setup-pager"

const description =
  "How to check for a professional Instagram account and connect it to Storydump for eligible past posts and optional direct publishing."

export const metadata: Metadata = pageMetadata({
  title: "Instagram Professional Account Setup",
  description,
  path: "/setup/instagram",
})

export default function InstagramSetup() {
  return (
    <div>
      <h1 className="page-title text-4xl text-ink">
        Instagram Professional Account
      </h1>
      <p className="mt-4 text-lg text-muted-foreground">
        Storydump connects supported professional Instagram accounts. This guide
        shows how to check your account type before connecting.
      </p>
      <p className="mt-2 text-muted-foreground">
        If you joined a workspace as a member, you can go straight to{" "}
        <UiTerm>Queue</UiTerm> to review waiting Stories. Ask a workspace owner
        or admin to connect Instagram or change the posting schedule.
      </p>

      <div className="mt-10 space-y-10">
        <StepCard number={1} title="Why Business or Creator?">
          <p>
            Use a supported Instagram Business or Creator account. Storydump
            connects through Instagram Login without a Facebook Page.
          </p>
        </StepCard>

        <StepCard number={2} title="Check your current account type">
          <p>Open the Instagram app and navigate to:</p>
          <p className="mt-2 font-medium text-foreground">
            Settings &rarr; Account &rarr; Account type
          </p>
          <Screenshot caption="Instagram Settings showing account type" />
          <p>
            If you already see &quot;Business&quot; or &quot;Creator,&quot; skip
            to Step 4 (Verify it&apos;s working).
          </p>
        </StepCard>

        <StepCard number={3} title="Switch to a Professional account">
          <p>If you&apos;re on a Personal account, switch now:</p>
          <ol className="mt-2 list-inside list-decimal space-y-1">
            <li>
              Go to{" "}
              <span className="font-medium text-foreground">
                Settings &rarr; Account &rarr; Switch to Professional Account
              </span>
            </li>
            <li>
              Choose the professional account type that fits your account
            </li>
            <li>
              Select a category — &quot;Digital Creator&quot; or
              &quot;Entrepreneur&quot; works fine
            </li>
            <li>Complete the remaining prompts</li>
          </ol>
          <Screenshot caption="Switch to Professional Account flow" />
        </StepCard>

        <StepCard number={4} title="Verify it's working">
          <p>
            Open the Instagram app. You should now see a{" "}
            <span className="font-medium text-foreground">
              Professional dashboard
            </span>{" "}
            option in your profile settings.
          </p>
          <Screenshot caption="Professional dashboard in Instagram settings" />
          <p className="mt-2">
            If you don&apos;t see it, double-check that your account type is set
            to Business or Creator.
          </p>
        </StepCard>

        <StepCard number={5} title="Connect it to Storydump">
          <p>
            On the web, open{" "}
            <UiTerm>Settings &rarr; Connections</UiTerm>, tap{" "}
            <UiTerm>Connect Instagram</UiTerm>. If Storydump offers{" "}
            <UiTerm>Use my past posts as a content source</UiTerm>, it starts
            On for a new connection. Choose whether to reuse eligible media
            from your own past feed posts, then select{" "}
            <UiTerm>Continue to Instagram</UiTerm>. On Instagram&apos;s screen,
            sign in and review the account access and content publishing
            permissions. Your workspace settings govern whether Storydump
            publishes through the API.
          </p>
          <p className="mt-2">
            Reconnecting keeps your saved past-posts setting. To change it,
            open <UiTerm>Posting mix</UiTerm> in Settings.
          </p>
        </StepCard>
      </div>

      <SetupPager>
        <Link href="/setup" className={buttonVariants()}>
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          Back to setup
        </Link>
      </SetupPager>
    </div>
  )
}

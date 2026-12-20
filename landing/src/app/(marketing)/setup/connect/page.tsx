import type { Metadata } from "next"
import { noindexMetadata } from "@/lib/seo"
import Link from "next/link"
import { ArrowLeft } from "lucide-react"
import { StepCard } from "@/components/setup/step-card"
import { Callout } from "@/components/setup/callout"
import { UiTerm } from "@/components/setup/ui-term"
import { siteConfig } from "@/config/site"
import { SetupPager } from "@/components/setup/setup-pager"

// Optional and reached from the dashboard, so kept out of search results; it
// still names itself as canonical rather than inheriting another page's.
export const metadata: Metadata = {
  title: "Connect to Telegram",
  description:
    "Optional: link the Storydump Telegram bot to approve Instagram Stories from your phone. Everything also works on the web.",
  alternates: { canonical: "/setup/connect" },
  ...noindexMetadata,
}

export default function ConnectTelegram() {
  return (
    <div>
      <h1 className="page-title text-4xl text-ink">
        Connect to Telegram
      </h1>
      <p className="mt-4 text-lg text-muted-foreground">
        Optional — link the Storydump Telegram bot to approve Stories from your
        phone. You can do everything on the web instead.
      </p>

      <div className="mt-10 space-y-10">
        <StepCard number={1} title="Install Telegram (if needed)">
          <p>
            If you don&apos;t already have Telegram, download it for your
            platform:
          </p>
          <ul className="mt-2 list-inside list-disc space-y-1">
            <li>
              <a
                href="https://apps.apple.com/app/telegram-messenger/id686449807"
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-4 hover:text-foreground"
              >
                iOS (App Store)
              </a>
            </li>
            <li>
              <a
                href="https://play.google.com/store/apps/details?id=org.telegram.messenger"
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-4 hover:text-foreground"
              >
                Android (Google Play)
              </a>
            </li>
            <li>
              <a
                href="https://desktop.telegram.org/"
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-4 hover:text-foreground"
              >
                Desktop (Windows, macOS, Linux)
              </a>
            </li>
          </ul>
          <p className="mt-2">Already have Telegram? Skip to Step 2.</p>
        </StepCard>

        <StepCard number={2} title="Link your Telegram account">
          <p>
            Sign in on the web and open{" "}
            <UiTerm>Settings &rarr; Connections</UiTerm>. On the Telegram card:
          </p>
          <ol className="mt-2 list-inside list-decimal space-y-1">
            <li>
              Tap <UiTerm>Link Telegram</UiTerm>, then{" "}
              <UiTerm>Open Telegram to finish linking</UiTerm>
            </li>
            <li>
              Tap <UiTerm>Start</UiTerm> in the chat that opens. The bot confirms
              you&apos;re linked.
            </li>
            <li>
              Reload the page. The card shows <UiTerm>Linked</UiTerm>.
            </li>
          </ol>
          <Callout type="info" className="mt-3">
            The link works once and expires after 15 minutes, and whoever taps
            it links their Telegram to your account, so don&apos;t share it.
            Everyone on your team who&apos;ll tap cards links their own account
            the same way.
          </Callout>
        </StepCard>

        <StepCard number={3} title="Add your team's Telegram group">
          <p>
            Each group stays with its original workspace, even after removal.
            If you used a group in another workspace, choose a different group
            even if you own both. After linking your account, open{" "}
            <UiTerm>Telegram groups</UiTerm> as a workspace admin.
          </p>
          <ol className="mt-2 list-inside list-decimal space-y-1">
            <li>Tap <UiTerm>Add a Telegram group</UiTerm>.</li>
            <li>
              If the bot is already in the group, choose <UiTerm>Copy command</UiTerm>.
              Paste the full command in that group and send it from your linked
              account. Otherwise, tap <UiTerm>Open Telegram to choose a group</UiTerm>{" "}
              and pick your team&apos;s group to add the bot.
            </li>
            <li>
              The bot says in the group that it now receives your approval
              cards. Reload the page and the group shows{" "}
              <UiTerm>Bound</UiTerm>.
            </li>
          </ol>
          <Callout type="tip" className="mt-3">
            No confirmation from Storydump? If the group has never belonged to
            another workspace, choose <UiTerm>Get a new link</UiTerm>, then{" "}
            <UiTerm>Copy command</UiTerm>. Paste the command into the group and
            send it with its <code>bind-</code> code.
          </Callout>
        </StepCard>

        <StepCard number={4} title="What happens next">
          <p>
            During your posting window, Storydump checks for eligible media
            from your enabled sources. A Story waiting for a decision appears
            in the web <UiTerm>Queue</UiTerm>. When a review card is delivered
            to a linked group, your team can also act there.
          </p>
          <p className="mt-3">
            Post it yourself in Instagram and choose <UiTerm>Posted myself</UiTerm>{" "}
            afterward, or choose <UiTerm>Skip</UiTerm> or <UiTerm>Reject</UiTerm>.
            With direct publishing enabled, <UiTerm>Post now</UiTerm> requests
            publishing when that action is offered. Dry run simulates the result.
          </p>
        </StepCard>

        <StepCard number={5} title="Getting help">
          <p>
            Hit a snag? Reach out anytime:
          </p>
          <ul className="mt-2 list-inside list-disc space-y-1">
            <li>
              Email:{" "}
              <a
                href={`mailto:${siteConfig.contact.email}`}
                className="underline underline-offset-4 hover:text-foreground"
              >
                {siteConfig.contact.email}
              </a>
            </li>
            <li>
              Web:{" "}
              <a
                href={siteConfig.contact.portfolio}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-4 hover:text-foreground"
              >
                {new URL(siteConfig.contact.portfolio).host}
              </a>
            </li>
          </ul>
        </StepCard>
      </div>

      <SetupPager>
        <Link
          href="/setup"
          className="inline-flex items-center gap-2 text-sm text-muted-foreground transition-colors hover:text-foreground"
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          Back to setup
        </Link>
      </SetupPager>
    </div>
  )
}

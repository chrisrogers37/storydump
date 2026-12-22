import { TextLink } from "@/components/landing/text-link"
import { ApprovalCard } from "@/components/landing/approval-card"
import { DEMO_SLOT } from "@/components/landing/card-labels"
import { Section, UseCaseLink, type UseCaseContent } from "./shared"

const SETTLED = `✅ Posted by Sam · 2026-10-02 09:01 Europe/London`

export const teamApprovals: UseCaseContent = {
  lede: (
    <>
      Review waiting Stories in the web Queue. If you link a Telegram group,
      workspace members who linked Telegram can also act on review cards there.
    </>
  ),
  visual: (
    <div className="mx-auto grid w-full max-w-xl items-start gap-3 sm:grid-cols-2">
      {/* On a phone the settled card alone, so its buttons and line don't wrap. */}
      <figure className="hidden sm:block">
        <ApprovalCard art="monday" slot={DEMO_SLOT} />
        <figcaption className="kicker mt-3 text-ink/60">Waiting</figcaption>
      </figure>
      <figure className="mx-auto w-full max-w-[18rem] sm:max-w-none">
        <ApprovalCard art="monday" slot={DEMO_SLOT} outcome={SETTLED} />
        <figcaption className="kicker mt-3 text-ink/60">Settled</figcaption>
      </figure>
    </div>
  ),
  body: (
    <>
      <Section title="Who’s posting today?">
        <p>
          When the daily Story lives in a group chat, someone has to ask who’s
          on it. On busy days, nobody is.
        </p>
      </Section>

      <Section title="What a review card can show">
        <p>
          Storydump can check eligible past posts or{" "}
          <UseCaseLink slug="google-drive-to-instagram-stories">media in Drive</UseCaseLink>.
          This sample card shows the media, account, slot and review actions.
          Publishing actions depend on your workspace settings. You can{" "}
          <TextLink href="/">try the sample on the home page</TextLink>.
        </p>
        <p>
          <strong>Post now</strong> requests publishing when direct publishing
          is on. When it’s off, the button explains how to turn it on.
          <strong> Posted myself</strong> records that a person posted in
          Instagram. <strong>Skip</strong> sets the item aside for later, and{" "}
          <strong>Reject</strong> excludes it from that workspace&apos;s rotation.
        </p>
      </Section>

      <Section title="See who handled the Story">
        <p>
          An accepted decision is recorded on the Story. A later tap can
          show the result instead of repeating the action. A publishing
          request still needs to finish before it succeeds.
        </p>
      </Section>

      <Section title="Choose how Stories are approved">
        <p>
          With direct publishing off, someone posts in Instagram and uses
          Posted myself afterward. With direct publishing on, a rule you
          choose can approve an eligible Story before a person acts.
        </p>
      </Section>

      <Section title="Use the web Queue">
        <p>
          The web Queue is available independently of Telegram. Open it to
          find Stories awaiting a decision and see the actions available.
        </p>
      </Section>

      <Section title="Nothing to wire">
        <p>
          No spreadsheet, no automation flow and no bot to create. After your
          invite, you link your group to Storydump’s bot during setup. For{" "}
          <TextLink href="/blog/telegram-instagram-approval-workflow">why small teams approve in a chat</TextLink>
          , read the guide.
        </p>
      </Section>
    </>
  ),
}

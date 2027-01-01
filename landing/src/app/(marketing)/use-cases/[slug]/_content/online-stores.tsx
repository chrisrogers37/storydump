import { TextLink } from "@/components/landing/text-link"
import { ApprovalCard } from "@/components/landing/approval-card"
import { DEMO_SLOT } from "@/components/landing/card-labels"
import { FolderChips, Section, UseCaseLink, type UseCaseContent } from "./shared"

export const onlineStores: UseCaseContent = {
  lede: (
    <>
      Give product shots, restocks and behind-the-scenes photos another turn.
      Storydump checks eligible past posts or Drive media during your posting
      window. Find any Story awaiting a decision in Queue.
    </>
  ),
  visual: (
    <div className="mx-auto w-full max-w-sm space-y-4">
      <FolderChips names={["Product shots", "Restocks", "Behind the scenes"]} />
      <ApprovalCard art="plant" slot={DEMO_SLOT} className="mx-auto max-w-[18rem]" />
    </div>
  ),
  body: (
    <>
      <Section title="Find a posting rhythm for your shop">
        <p>
          A small shop has the photos. What it lacks is the time to pick and
          post a Story every day.
        </p>
      </Section>

      <Section title="A folder for each kind of Story">
        <p>
          Keep product shots, restocks and behind-the-scenes in their own{" "}
          <UseCaseLink slug="google-drive-to-instagram-stories">Google Drive folders</UseCaseLink>
          , and choose how often each one shows up. Here’s how to{" "}
          <TextLink href="/setup/media-organize">set up your folders</TextLink>.
        </p>
      </Section>

      <Section title="Reuse media that still fits">
        <p>
          Check your sources and posting mix before turning media from older
          promotions back into Stories. See{" "}
          <UseCaseLink slug="evergreen-instagram-stories">how the rotation works</UseCaseLink>.
        </p>
      </Section>

      <Section title="Sold out? Skip it or reject it.">
        <p>
          Skip sets a Story aside for later, 45 days by default. Reject means
          it stays out until someone allows it again, in the Library or on the
          Story’s Telegram card.
        </p>
      </Section>

      <Section title="Review on the web or in your linked group">
        <p>
          Check Queue for a Story awaiting a decision. Your team can also use{" "}
          <UseCaseLink slug="approve-instagram-stories-in-telegram">Telegram review cards</UseCaseLink>{" "}
          when a linked group receives them. If you post in Instagram by
          hand, choose Posted myself afterward. Try it in the{" "}
          <TextLink href="/demo/queue">sample Queue</TextLink>. Nothing posts there.
        </p>
      </Section>

      <Section title="What Storydump doesn’t do">
        <p>
          Storydump uses eligible media from your own Instagram past posts or
          connected Drive folders. Your store and product catalog stay separate.
        </p>
      </Section>
    </>
  ),
}

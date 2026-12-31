import { TextLink } from "@/components/landing/text-link"
import { NextUp } from "@/components/landing/set-it-once"
import { Section, UseCaseLink, type UseCaseContent } from "./shared"

export const evergreen: UseCaseContent = {
  lede: (
    <>
      Reuse photos and videos you would happily share again. Storydump looks
      for eligible media from your own past feed posts or connected Drive
      folders during your posting window.
    </>
  ),
  visual: (
    <div className="rounded-3xl bg-ink p-5 sm:p-6">
      <p id="next-up-label" className="kicker mb-4 text-tap">Example rotation</p>
      <NextUp labelledBy="next-up-label" />
    </div>
  ),
  body: (
    <>
      <Section title="A Story posts once. The photo is still good.">
        <p>
          A Story doesn’t stay up for long, so a good shot goes out once and
          then sits in a folder.
        </p>
      </Section>

      <Section title="What counts as evergreen">
        <p>
          Anything you’d happily post again: tips, behind-the-scenes, event photos,
          a back catalogue.
        </p>
      </Section>

      <Section title="What can come up again">
        <p>
          Your source settings and the repost window affect which items can
          return. Items you skip sit out temporarily. Rejecting an item removes
          it from the rotation in that workspace until someone allows it again.
        </p>
      </Section>

      <Section title="Choose what belongs in the rotation">
        <p>
          Use Posting mix to turn sources on or off and give them target shares.
          If past posts are available, you can use eligible media from your own
          feed. A{" "}
          <UseCaseLink slug="google-drive-to-instagram-stories">Google Drive folder</UseCaseLink>{" "}
          can bring in other media.
        </p>
      </Section>

      <Section title="Check Queue when you are ready">
        <p>
          A scheduled check may find no match. Overview shows your source
          status, and Queue shows any Story waiting for you. See{" "}
          <TextLink href="/setup">the setup guide</TextLink> for the review
          and publishing options.
        </p>
      </Section>

      <Section title="Who keeps a deep library">
        <p>
          <UseCaseLink slug="instagram-stories-for-online-stores">Online shops</UseCaseLink>
          , niche and community pages, creators, and freelancers with a
          workspace per client, each with its own schedule.
        </p>
      </Section>
    </>
  ),
}

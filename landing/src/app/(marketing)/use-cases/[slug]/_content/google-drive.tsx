import { TextLink } from "@/components/landing/text-link"
import { ApprovalCard } from "@/components/landing/approval-card"
import { DEMO_SLOT } from "@/components/landing/card-labels"
import { FolderChips, Section, type UseCaseContent } from "./shared"

export const googleDrive: UseCaseContent = {
  lede: (
    <>
      Give Storydump read-only access to Google Drive. If Instagram past
      posts are off or unavailable, enable a Drive folder with eligible media
      for scheduled suggestions. Review waiting Stories in the web Queue.
    </>
  ),
  visual: (
    <div className="mx-auto w-full max-w-sm space-y-4">
      <FolderChips names={["Tips", "Behind the scenes", "Events"]} />
      <ApprovalCard art="bottle" slot={DEMO_SLOT} className="mx-auto max-w-[18rem]" />
    </div>
  ),
  body: (
    <>
      <Section title="Your photos are in Drive. Your Story is on your phone.">
        <p>
          Getting one file from a folder onto a Story by hand means finding it,
          downloading it, fitting it and posting it. Every day. And someone has
          to remember to.
        </p>
      </Section>

      <Section title="From folder to Story in three steps">
        <ol className="list-decimal space-y-3 pl-6">
          <li>
            Connect Google Drive, read-only, and choose the folders to post
            from.
          </li>
          <li>
            At a scheduled check, Storydump looks for eligible media in the
            sources you have enabled. The posting mix sets their target shares.
          </li>
          <li>
            Open Queue to review any Story waiting for you. With direct publishing
            enabled, an approval can request publishing. You can also post it
            yourself in Instagram and choose <strong>Posted myself</strong>{" "}
            afterward.
          </li>
        </ol>
      </Section>

      <Section title="Folders are your posting mix">
        <p>
          Each folder you connect gets its own share of your Stories, say
          Tips, Behind the scenes and Events, and subfolders come
          along with their folder. Here’s how to{" "}
          <TextLink href="/setup/media-organize">organize your folders</TextLink>.
        </p>
      </Section>

      <Section title="Keep your source up to date">
        <p>
          Instead of building a calendar post by post, keep adding to the
          folder. Storydump checks enabled Drive sources on a recurring schedule.
          Use Sync Now in Settings to request a fresh check.
        </p>
        <p>
          There’s nothing to wire: no spreadsheet, no automation flow, no bot
          to build. Read{" "}
          <TextLink href="/blog/google-drive-instagram-integration">how posting from a Drive folder works</TextLink>
          , step by step.
        </p>
      </Section>

      <Section title="Read-only, on purpose">
        <p>
          Storydump can’t change or delete your files, and your originals stay
          in your Drive. How your media is handled, step by step:{" "}
          <TextLink href="/privacy">Privacy</TextLink>.
        </p>
      </Section>
    </>
  ),
}

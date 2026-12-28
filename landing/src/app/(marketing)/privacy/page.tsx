import type { Metadata } from "next"
import type { ReactNode } from "react"
import { pageMetadata } from "@/lib/seo"
import Link from "next/link"
import { siteConfig } from "@/config/site"

const LAST_UPDATED = "December 28, 2026"

const linkClass = "underline underline-offset-4 hover:text-foreground"
const email = siteConfig.contact.email

export const metadata: Metadata = pageMetadata({
  title: "Privacy Policy",
  description: "How Storydump collects, uses, and protects your data.",
  path: "/privacy",
})

function EmailLink() {
  return (
    <a href={`mailto:${email}`} className={linkClass}>
      {email}
    </a>
  )
}

function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={linkClass}>
      {children}
    </a>
  )
}

function Label({ children }: { children: ReactNode }) {
  return <span className="font-medium text-foreground">{children}</span>
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="break-all rounded bg-muted px-1 py-0.5 text-[0.85em]">
      {children}
    </code>
  )
}

export default function PrivacyPolicy() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16">
      <h1 className="text-3xl font-bold tracking-tight">Privacy Policy</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Last updated: {LAST_UPDATED}
      </p>
      <p className="mt-4 text-lg text-muted-foreground">
        This policy explains what data Storydump keeps, why, who else sees it,
        how long we keep it, and the rights you have. It describes what our
        software actually does today.
      </p>

      <div className="mt-8 rounded-lg border bg-muted/40 p-5 text-sm leading-relaxed text-muted-foreground">
        <h2 className="text-base font-semibold text-foreground">
          The short version
        </h2>
        <ul className="mt-3 list-disc space-y-2 pl-6">
          <li>We never sell your data, and none of it is used for advertising.</li>
          <li>
            Our Google Drive access is read-only. We keep file references.
            Approval cards can stay in linked Telegram chats.
          </li>
          <li>
            When we offer to use past Instagram posts for Stories, you can
            turn this off before connecting.{" "}
            <a className={linkClass} href="#instagram-history">What we read and keep</a>
          </li>
          <li>
            We use temporary copies for posting. Section 9 explains how we
            clean them up and what can delay deletion.
          </li>
          <li>
            We encrypt your Google and Instagram access tokens before storing
            them, and keep sign-in sessions and API tokens only as one-way
            hashes.
          </li>
          <li>Each workspace&apos;s data is walled off from every other.</li>
          <li>
            The IP addresses we use to stop abuse are deleted after 7 days.
          </li>
          <li>No tracking cookies, so no cookie banner.</li>
        </ul>
      </div>

      <div className="mt-10 space-y-10 text-sm leading-relaxed text-muted-foreground">
        <section>
          <h2 className="text-xl font-semibold text-foreground">1. Who we are</h2>
          <p className="mt-3">
            Storydump (&quot;Storydump&quot;, &quot;we&quot;, &quot;us&quot;) is
            an independent project run by Christopher Rogers, based in the
            United States, who decides how the personal data described here is
            used (the &quot;data
            controller&quot; under GDPR). For any privacy question or request,
            email <EmailLink />, which reaches him directly.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">2. Scope</h2>
          <p className="mt-3">
            This policy covers the website at storydump.app (including the
            waitlist and the signed-in dashboard), our API at
            api.storydump.app, the Storydump Telegram bot, and the background
            worker that schedules and posts Stories. The services we use to run
            Storydump are listed in section 7. What they do with data on their
            side is covered by their own policies:{" "}
            <ExternalLink href="https://telegram.org/privacy">Telegram</ExternalLink>,{" "}
            <ExternalLink href="https://privacycenter.instagram.com/policy">
              Instagram
            </ExternalLink>
            ,{" "}
            <ExternalLink href="https://policies.google.com/privacy">Google</ExternalLink>,{" "}
            <ExternalLink href="https://cloudinary.com/privacy">Cloudinary</ExternalLink>,{" "}
            <ExternalLink href="https://resend.com/legal/privacy-policy">Resend</ExternalLink>{" "}
            and{" "}
            <ExternalLink href="https://posthog.com/privacy">PostHog</ExternalLink>.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            3. Information we collect
          </h2>
          <p className="mt-3">Here is everything we keep, and where it comes from:</p>
          <ul className="mt-3 list-disc space-y-3 pl-6">
            <li>
              <Label>Waitlist</Label> — if you join the waitlist:
              <ul className="mt-2 list-[circle] space-y-1 pl-5">
                <li>
                  the email address you enter, when you first joined, and any
                  campaign tags (<Code>utm_source</Code>,{" "}
                  <Code>utm_medium</Code>, <Code>utm_campaign</Code>, up to 100
                  characters each) in the web address of the page where you
                  signed up. Joining again keeps your original entry.
                </li>
                <li>
                  a Telegram message: each time the form accepts a signup, our
                  bot sends the email address and the time to each member of our
                  team who has linked Telegram.
                </li>
                <li>
                  when we invite you, your address, the date and an optional
                  internal note on the list of addresses allowed to create an
                  account.
                </li>
              </ul>
              <p className="mt-2">
                To leave the waitlist, email <EmailLink /> from the address you
                joined with. We&apos;ll delete your entry, your place on that
                list, and the Telegram messages we received about your signup.
              </p>
            </li>
            <li>
              <Label>Account data</Label>
              <ul className="mt-2 list-[circle] space-y-1 pl-5">
                <li>
                  From Google when you sign in: your Google account identifier,
                  your verified email address, your display name, and when you
                  last signed in.
                </li>
                <li>
                  For each signed-in session: a one-way hash of its token and
                  when it was last used, not your IP address or browser. For
                  each API token you create: its name, who created it and when
                  it was last used, with the token itself stored only as a hash.
                </li>
                <li>
                  If you link Telegram: your Telegram user ID and username, or
                  your first name if you have no username. When you start the
                  bot in a chat, we also store that chat&apos;s Telegram ID and
                  whether it is a direct chat or a group, so we can deliver to
                  it.
                </li>
              </ul>
            </li>
            <li>
              <Label>Workspace data</Label> — the names and settings of your
              workspaces; who belongs to each, in what role, and who added or
              removed them; invitations, including the invitee&apos;s email
              address or Telegram ID; who approved, scheduled or cancelled each
              Story; and a log of those actions with who took them and when. A
              new workspace takes its time zone from your browser.
              <p className="mt-2">
                If you have linked Telegram and you speak in, or are added to, a
                Telegram group linked to a workspace, we add you to that
                workspace as a member. Leaving the group does not remove you; a
                workspace owner or admin can, or you can email us.
              </p>
            </li>
            <li>
              <Label>Google Drive content</Label> — only after you connect
              Google Drive, which is a separate step from signing in.
              <ul className="mt-2 list-[circle] space-y-1 pl-5">
                <li>
                  To let you pick a folder, we list the names of the folders in
                  your My Drive and in Shared with me. When you pick one, we
                  look up which folders contain it (their IDs only, not
                  stored) so two connected folders never overlap.
                </li>
                <li>
                  After you pick one, we list the photos and videos in it and
                  its subfolders, reading each file&apos;s ID, name, type, size,
                  modified time, checksum, parent folder and preview link.
                </li>
                <li>
                  We do not keep your files. We store a reference to each (its
                  Drive file ID, name, type, size, checksum, Google&apos;s
                  short-lived preview link, the folder and subfolder it sits in,
                  and when we last saw it there), plus Google&apos;s access grant
                  for your Drive, encrypted.
                </li>
                <li>
                  To show a file in the Library, Queue or Calendar, we fetch
                  Google&apos;s small preview picture of it and don&apos;t
                  store it. We download the file itself when we send its
                  approval card and when we post it. To post a Story, we upload
                  a copy to our media processor, Cloudinary, which frames it for
                  Instagram. Section 9 describes cleanup.
                </li>
                <li>
                  If you link the Storydump Telegram bot, each approval card it
                  sends carries the Story&apos;s photo or video and its file
                  name, which stay in the chat like any other message.
                </li>
              </ul>
            </li>
            <li id="instagram-history" className="scroll-mt-24">
              <Label>Instagram data</Label> — we use{" "}
              <Code>instagram_business_basic</Code> to identify the professional
              account you connect. We store its username, account and app-specific
              IDs, and an encrypted access token. With{" "}
              <Code>instagram_business_content_publish</Code> we can publish
              Stories under your workspace&apos;s settings. We keep a record of
              those attempts, including media IDs, links, times, results and errors.
              <ul className="mt-2 list-disc space-y-2 pl-5">
                <li>
                  <Label>Past posts</Label> — “Use my past posts as a content
                  source” is on by default when offered for a new account.
                  If you turn it off, we skip the import. You can turn it on
                  later in Posting mix when available. If past posts are
                  unavailable, we skip the import and save no choice for that
                  new account. Renewing a connection keeps any saved choice.
                  After erasure you can choose again when offered.
                </li>
                <li>
                  When it&apos;s on, we use basic access to find posts from
                  your own feed to reuse as Stories, even if automatic publishing
                  is off. We store post and slide IDs, dates, links, media types,
                  availability and available like and comment counts. We can
                  check captions for credits and keep the result without saving the caption.
                </li>
                <li>
                  We fetch media only when you or your workspace preview or select
                  a post. That can include a video thumbnail, a photo or video
                  for an approval card in your linked Telegram chats, or a
                  temporary copy for Cloudinary to prepare for Instagram.
                  <a href="#instagram-deletion" className={`mt-2 block w-fit ${linkClass}`}>
                    How to delete Instagram data
                  </a>
                </li>
              </ul>
            </li>
            <li>
              <Label>Operational data</Label> — queues, schedules, posting
              hours and content mix preferences.
            </li>
            <li>
              <Label>IP addresses</Label> — when you submit the waitlist form,
              sign in, or connect Google Drive or Instagram, we store your IP
              address with a count of attempts per minute, so we can limit
              repeated tries (for an IPv6 address on the waitlist form, only its
              first 64 bits). We delete these records after 7 days. Our hosting
              providers, Vercel and Railway, also keep request logs (IP address,
              the page requested, the time and, on Vercel, your browser&apos;s
              user agent) under their own retention settings.
            </li>
            <li>
              <Label>Usage analytics</Label> — PostHog, in cookieless mode,
              counts page views on the site and dashboard, and a few actions:
              starting, completing or failing a waitlist signup, opening an FAQ
              answer, clicking a call-to-action, Sign in or a link to the
              sample workspace, and tapping the demo. With each one it
              receives the page&apos;s address without
              its query string, the site you came from (its address only, not
              your search terms), your browser&apos;s user agent (browser,
              operating system and their versions, and device type), and any
              campaign tags in the page&apos;s address. Each page view also
              carries how long you stayed on the previous page and how far you
              scrolled it. Invitation and claim links (under <Code>/join/</Code>
              and <Code>/claim/</Code>) send nothing, and PostHog receives no names, email addresses or
              account IDs.
            </li>
          </ul>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            4. Google user data — Limited Use disclosure
          </h2>
          <p className="mt-3">
            Storydump&apos;s use and transfer of information received from
            Google APIs to any other app will adhere to the{" "}
            <ExternalLink href="https://developers.google.com/terms/api-services-user-data-policy">
              Google API Services User Data Policy
            </ExternalLink>
            , including the Limited Use requirements.
          </p>
          <p className="mt-3">
            We ask Google for two things. Signing in uses the{" "}
            <Code>openid</Code>, <Code>email</Code> and <Code>profile</Code>{" "}
            permissions, which give us your Google account ID, email address and
            name. Connecting Drive uses Google&apos;s read-only Drive permission,{" "}
            <Code>drive.readonly</Code>. It technically allows reading your
            whole Drive; we only ever open the folders described below, and we
            never change or delete anything in your Drive.
          </p>
          <p className="mt-3 font-medium text-foreground">
            How Storydump uses Google user data:
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-6">
            <li>
              Your Google account ID, email address and name to identify your
              account. When we need to verify your email address, we use
              Resend to send a one-time code to that address. If setup
              reminders are enabled and you haven&apos;t finished setup, we
              may also use Resend to send one reminder to your verified address.
            </li>
            <li>
              When you invite someone by email, we include your Google
              display name, if available, in the invitation we send through
              Resend so the recipient knows who invited them.
            </li>
            <li>
              Listing the folder names in your My Drive and Shared with me so you
              can pick a folder, then the photos and videos in that folder and
              its subfolders so you can build a posting queue.
            </li>
            <li>
              Fetching a file&apos;s preview picture to show it in your Library,
              Queue and Calendar, and downloading the file to show it on its
              approval card and to post it to your own Instagram account on your
              behalf.
            </li>
            <li>
              Storing each file&apos;s details, the ones listed in section 3, to
              show your Library, track your queue and avoid posting duplicates.
            </li>
            <li>
              Passing Drive data on only to do these things: a copy of the file
              to Cloudinary and Instagram to post it, and the file and its name
              to the Telegram chats you link.
            </li>
          </ul>
          <p className="mt-3 font-medium text-foreground">
            What we never do with it:
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-6">
            <li>
              Sell Google user data, or transfer it for any purpose other than
              the ones above.
            </li>
            <li>
              Use Google user data for advertising, retargeting, or personalized
              advertising.
            </li>
            <li>
              Allow humans to read Google user data, unless we have your
              explicit consent for a specific file, it is necessary for security
              (e.g., investigating abuse), it is required by law, or the data
              has been aggregated and anonymized for internal operations.
            </li>
            <li>
              Use Google user data to develop, improve, or train generalized
              machine learning models.
            </li>
          </ul>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            5. How we use information
          </h2>
          <ul className="mt-3 list-disc space-y-2 pl-6">
            <li>
              To operate the service: send each Story for approval, then
              schedule and publish it.
            </li>
            <li>
              To run the waitlist: tell our team when someone joins, invite
              people in small batches as spots open, email you when your spot
              is ready, and learn from the campaign tags which links bring
              people to it.
            </li>
            <li>
              To deliver an invitation a teammate sends you, and to let that
              invitation admit you.
            </li>
            <li>To authenticate you and keep your session secure.</li>
            <li>
              To send approval cards (with the Story&apos;s photo or video),
              invitations and status messages to the Telegram chats you link.
            </li>
            <li>
              To keep Storydump safe and working: count attempts per IP address
              to limit abuse, keep a log of who changed what in each workspace,
              and read our services&apos; logs to fix problems.
            </li>
            <li>To understand which pages and links people use (PostHog).</li>
            <li>
              To comply with legal obligations, including responding to lawful
              requests.
            </li>
          </ul>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            6. Legal bases for processing (GDPR Article 6)
          </h2>
          <ul className="mt-3 list-disc space-y-2 pl-6">
            <li>
              <Label>Contract</Label> — delivering the service you signed up
              for, including the Instagram and Google Drive features you
              choose to use.
            </li>
            <li>
              <Label>Consent</Label> — joining the waitlist. You can withdraw
              at any time by emailing us.
            </li>
            <li>
              <Label>Legitimate interest</Label> — security and abuse prevention
              (rate limits and the workspace action log), understanding which
              pages and links work (PostHog and campaign tags), and telling
              our team about new waitlist signups.
            </li>
            <li>
              <Label>Legal obligation</Label> — responding to valid legal
              process.
            </li>
          </ul>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            7. Sharing &amp; sub-processors
          </h2>
          <p className="mt-3">
            We do not sell or rent your personal data. We share it only with the
            services below, each only for the purpose listed. When you link a
            Telegram group, everyone in it sees the approval cards, including
            each Story&apos;s photo or video and file name.
          </p>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm [&_td]:align-top">
              <thead>
                <tr className="border-b">
                  <th className="py-2 pr-4 font-medium text-foreground">
                    Service
                  </th>
                  <th className="py-2 pr-4 font-medium text-foreground">
                    Purpose
                  </th>
                  <th className="py-2 font-medium text-foreground">Location</th>
                </tr>
              </thead>
              <tbody>
                <tr className="border-b">
                  <td className="py-2 pr-4">Vercel</td>
                  <td className="py-2 pr-4">
                    Hosting the website and dashboard; request logs
                  </td>
                  <td className="py-2">US / global</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Neon</td>
                  <td className="py-2 pr-4">Our database</td>
                  <td className="py-2">US</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Railway</td>
                  <td className="py-2 pr-4">
                    Hosting our API and worker; service logs
                  </td>
                  <td className="py-2">US</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Telegram</td>
                  <td className="py-2 pr-4">
                    Runs the Storydump bot: approval cards to the chats you
                    link, and each waitlist signup&apos;s email address and
                    time to our team
                  </td>
                  <td className="py-2">Global</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Meta (Instagram)</td>
                  <td className="py-2 pr-4">
                    Connecting your Instagram account, reading your own feed
                    when past posts are on, and publishing your Stories
                  </td>
                  <td className="py-2">Global</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Google</td>
                  <td className="py-2 pr-4">
                    Sign-in, and reading the Drive folder you choose
                  </td>
                  <td className="py-2">Global</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Cloudinary</td>
                  <td className="py-2 pr-4">
                    Holding a private copy of a Story&apos;s file and framing it
                    for Instagram
                  </td>
                  <td className="py-2">Global</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">Resend</td>
                  <td className="py-2 pr-4">
                    Sending invitations, signup links, verification codes and
                    optional setup reminders. Resend receives the recipient address,
                    subject and message.
                  </td>
                  <td className="py-2">US</td>
                </tr>
                <tr>
                  <td className="py-2 pr-4">PostHog</td>
                  <td className="py-2 pr-4">
                    Counting page views and actions on the site and dashboard,
                    without cookies
                  </td>
                  <td className="py-2">US</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="mt-3">
            We may also disclose data when required by law, to enforce our terms,
            or to protect the rights, property, or safety of users or the public.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            8. Cookies &amp; local storage
          </h2>
          <p className="mt-3">
            This table lists six cookies and three browser-storage entries.
            Two entries remember a choice or help you page through the Library.
            The third is limited to isolated connection tests. We also use
            cookieless analytics.
          </p>
          <div className="mt-4 overflow-x-auto max-md:scroll-hint">
            <table className="w-full min-w-[36rem] border-collapse text-left text-sm [&_td]:align-top">
              <thead>
                <tr className="border-b">
                  <th className="py-2 pr-4 font-medium text-foreground">Name</th>
                  <th className="py-2 pr-4 font-medium text-foreground">Type</th>
                  <th className="py-2 pr-4 font-medium text-foreground">
                    Purpose
                  </th>
                  <th className="py-2 font-medium text-foreground">Retention</th>
                </tr>
              </thead>
              <tbody>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>__Host-sd_session</Code>
                  </td>
                  <td className="py-2 pr-4">HttpOnly cookie</td>
                  <td className="py-2 pr-4">
                    Keeps you signed in; cleared when you sign out
                  </td>
                  <td className="py-2">30 days at most</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>storydump_workspace</Code>
                  </td>
                  <td className="py-2 pr-4">Cookie</td>
                  <td className="py-2 pr-4">
                    Remembers which workspace you are looking at (holds only its
                    ID)
                  </td>
                  <td className="py-2">30 days</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>__Host-sd_oauth_nonce</Code>
                  </td>
                  <td className="py-2 pr-4">HttpOnly cookie</td>
                  <td className="py-2 pr-4">
                    Protects sign-in from forgery; deleted when sign-in
                    completes
                  </td>
                  <td className="py-2">15 minutes</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>__Host-sd_claim</Code>
                  </td>
                  <td className="py-2 pr-4">HttpOnly cookie</td>
                  <td className="py-2 pr-4">
                    Carries a waitlist claim link through sign-in; deleted when
                    sign-in answers
                  </td>
                  <td className="py-2">15 minutes</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>__Host-sd_mailbox</Code>
                  </td>
                  <td className="py-2 pr-4">HttpOnly cookie</td>
                  <td className="py-2 pr-4">
                    Binds an emailed verification code to the browser that requested it
                  </td>
                  <td className="py-2">10 minutes</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>__Host-storydump_invite</Code>
                  </td>
                  <td className="py-2 pr-4">HttpOnly cookie</td>
                  <td className="py-2 pr-4">
                    Carries an invitation through sign-in; deleted when you
                    accept it
                  </td>
                  <td className="py-2">30 minutes</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>storydump-waitlist-registered</Code>
                  </td>
                  <td className="py-2 pr-4">localStorage</td>
                  <td className="py-2 pr-4">
                    Remembers that this browser joined the waitlist (stores only
                    &quot;true&quot;, never your email)
                  </td>
                  <td className="py-2">Until cleared</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>storydump.library.next</Code>
                  </td>
                  <td className="py-2 pr-4">sessionStorage</td>
                  <td className="py-2 pr-4">
                    Lets Previous work after Next in the Library (holds the
                    workspace&apos;s ID and the next page&apos;s address with
                    your filters)
                  </td>
                  <td className="py-2">
                    Until that page opens or you close the tab
                  </td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 pr-4">
                    <Code>storydump.owner.stop</Code>
                  </td>
                  <td className="py-2 pr-4">sessionStorage</td>
                  <td className="py-2 pr-4">
                    In isolated tests only, remembers a request ID so Settings
                    can check whether your connections stopped. The key includes
                    the test issuer and your user ID. It holds no access token.
                  </td>
                  <td className="py-2">
                    Until Settings confirms the stop, you replace the request
                    or you close the tab
                  </td>
                </tr>
                <tr>
                  <td className="py-2 pr-4">PostHog</td>
                  <td className="py-2 pr-4">None (cookieless)</td>
                  <td className="py-2 pr-4">Aggregate analytics</td>
                  <td className="py-2">—</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="mt-3">
            None of these is used for advertising or to follow you across other
            sites, so we do not display a cookie banner. PostHog runs in
            cookieless mode and keeps nothing in your browser. According to
            PostHog, it counts unique visitors with a code that changes every
            day and removes your IP address before storing an event, so it
            records no location.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            9. Data retention
          </h2>
          <ul className="mt-3 list-disc space-y-2 pl-6">
            <li>
              <Label>Waitlist</Label> — your entry, and your place on the list
              of addresses allowed to create an account, until you ask us to
              remove them.
            </li>
            <li>
              <Label>IP addresses for rate limiting</Label> — deleted after 7
              days.
            </li>
            <li>
              <Label>Copies for posting</Label> — we request removal from
              Cloudinary when a Story finishes. A separate cleanup looks for
              copies older than 48 hours. If we can&apos;t confirm removal,
              retries or manual review can take longer.
            </li>
            <li>
              <Label>Workspace data, queue, media references and posting history</Label>{" "}
              — generally kept for the life of the workspace. Turning off past posts
              stops new reads from that source. Previously indexed details can
              remain until a deletion request covers them or workspace cleanup
              finishes. Section 14 explains what remains after deletion.
            </li>
            <li>
              <Label>Access tokens</Label> — when you disconnect Google Drive or
              remove an Instagram account, that workspace stops using its token
              at once. We keep it encrypted until a reconnect replaces it,
              the workspace is deleted or a verified Instagram deletion request
              removes the matching grant. To cut off access at Instagram,
              remove Storydump under Apps and websites in your Instagram
              settings.
            </li>
            <li>
              <Label>Your account</Label> — your sign-in details stay until you
              ask us to delete your account (section 14). You can unlink
              Telegram yourself at any time.
            </li>
            <li>
              <Label>Telegram messages</Label> — approval cards and waitlist
              signup messages stay in the Telegram chats they were sent to
              until someone deletes them.
            </li>
            <li>
              <Label>Server logs</Label> — kept by Vercel and Railway under
              their retention settings.
            </li>
            <li>
              <Label>Analytics</Label> — kept by PostHog under its retention
              settings.
            </li>
            <li>
              <Label>Backups</Label> — our database provider keeps a rolling
              history of the database so we can recover from mistakes; deleted
              data drops out of it as the history rolls forward.
            </li>
          </ul>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">10. Your rights</h2>
          <p className="mt-3 font-medium text-foreground">
            If you are in the EEA, UK, or Switzerland (GDPR):
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-6">
            <li>Access — request a copy of the data we hold about you.</li>
            <li>Rectification — correct inaccurate data.</li>
            <li>Erasure — request deletion (subject to legal exceptions).</li>
            <li>Restriction — limit how we process your data.</li>
            <li>Portability — receive your data in a portable format.</li>
            <li>Objection — object to processing based on legitimate interest.</li>
            <li>Withdraw consent — at any time, without affecting prior processing.</li>
            <li>
              Lodge a complaint — with your local supervisory authority.
            </li>
          </ul>
          <p className="mt-3 font-medium text-foreground">
            If you are a California resident (CCPA / CPRA):
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-6">
            <li>Right to know what personal information we collect.</li>
            <li>Right to delete personal information.</li>
            <li>Right to correct inaccurate personal information.</li>
            <li>
              Right to opt out of &quot;sale&quot; or &quot;sharing&quot; of
              personal information. Storydump does not sell or share personal
              information as those terms are defined under the CCPA.
            </li>
            <li>Right to non-discrimination for exercising your rights.</li>
          </ul>
          <p className="mt-3 font-medium text-foreground">Children (COPPA):</p>
          <p className="mt-2">
            Storydump is not directed to children under 13, and we do not
            knowingly collect personal information from children under 13. If
            you believe we have collected such data, contact us and we will
            delete it.
          </p>
          <p className="mt-3">
            Some controls are already in the dashboard: a workspace owner or
            admin can disconnect Google Drive or remove an Instagram account,
            anyone can unlink their Telegram account, and an owner can delete a
            workspace. For everything else, including a copy of your data, email{" "}
            <EmailLink />. We handle these requests by hand and respond within
            30 days.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            11. International transfers
          </h2>
          <p className="mt-3">
            Our database, our servers and our analytics provider, PostHog, are
            in the US. Resend stores email data in the US. Telegram, Meta,
            Google and Cloudinary process data worldwide. Where a provider
            offers the EU&apos;s Standard Contractual Clauses in its data
            processing terms, those terms cover the transfer. Telegram
            offers no such terms, so messages sent through our bot are covered
            by Telegram&apos;s own privacy policy.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">12. Security</h2>
          <ul className="mt-3 list-disc space-y-2 pl-6">
            <li>
              <Label>Encrypted in transit</Label> — the site and API use TLS
              and tell browsers to refuse anything else (HSTS), and our servers
              reach our database and other services over TLS too.
            </li>
            <li>
              <Label>Encrypted at rest</Label> — our database provider encrypts
              all stored data, and we encrypt your Google and Instagram access
              tokens ourselves before storing them.
            </li>
            <li>
              <Label>Hashed secrets</Label> — sign-in sessions and API tokens
              are stored only as one-way hashes, so a copy of our database
              would not let anyone use them.
            </li>
            <li>
              <Label>Walled-off workspaces</Label> — row-level security in the
              database keeps each workspace&apos;s data apart, and our servers
              connect as database users that cannot bypass it.
            </li>
            <li>
              <Label>Least access</Label> — the public waitlist form can add an
              address but cannot read the list, our servers send data only to a
              fixed set of services, Cloudinary copies are private and need a
              signed link, and we ask Google and Instagram only for the
              permissions named in sections 3 and 4.
            </li>
          </ul>
          <p className="mt-3">
            No system is perfectly secure. If you believe you have found a
            security issue, please email <EmailLink />.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            13. Revoking Google Drive access
          </h2>
          <p className="mt-3">
            A workspace owner or admin can disconnect Google Drive at any time
            under Settings › Connections in the dashboard. That stops our use
            of your Drive in that workspace at once. To withdraw access at
            Google, visit{" "}
            <ExternalLink href="https://myaccount.google.com/permissions">
              myaccount.google.com/permissions
            </ExternalLink>{" "}
            and remove Storydump. This can disconnect other workspaces using
            the same Google account.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            14. Deleting your data
          </h2>
          <p className="mt-3">
            To delete your Storydump account and the data tied to it, email{" "}
            <EmailLink /> from the email address on your account. We do this by
            hand and complete it within 30 days of your request, including
            removing your details from the workspace action log. Deleted data
            drops out of backups as they roll forward.
          </p>
          <p id="instagram-deletion" className="mt-3 scroll-mt-24">
            <Label>Instagram data</Label> — email <EmailLink /> to request
            deletion of your Instagram data and tell us which account it is
            about. We do this by hand and first check that the account is
            yours. If Meta sends us a deletion request, follow the status link
            Meta provides. If the status only says “received”, email us so we
            can follow up. Keep your status link private. A request stays in
            progress while we verify which connection it covers, remove
            matching imports and temporary copies, or review retained data. We
            may need your help to distinguish a newer connection. “Completed”
            also covers requests with no matches.
          </p>
          <p className="mt-3">
            A person reviews each request before we remove a connection. Until
            then the account stays connected and Storydump can keep posting to
            it. To stop that sooner, a workspace owner or admin can remove the
            account in Settings › Connections. When the review confirms that
            the request covers your current connection, we remove the stored
            Instagram token and profile details for that connection. Removing
            an enabled source gives the remaining enabled sources equal shares.
            To use the account again, make a fresh connection and check your
            past-posts choice. Previously removed posts may stay excluded to
            prevent repeats. A newer connection can stay active and import
            posts again. To withdraw access at Instagram, remove Storydump
            under Apps and websites. This may affect other workspaces using
            the same account.
          </p>
          <p className="mt-3">
            We keep coded records of requests and decisions so we can answer
            status checks and recognize retries. Internal account and item IDs,
            publishing history and activity logs help us document actions and
            prevent repeat posts. These records have no automatic expiry.
            Older notifications may contain a previous username. If we can’t
            verify which account a notice belongs to, it needs separate review.
            Deleting Instagram data leaves your Storydump account and workspace
            in place. It cannot take back copies already delivered to a browser
            or Telegram chat, or remove Stories from Instagram.
          </p>
          <p className="mt-3">
            <Label>Workspace deletion</Label> — owners can start deletion in
            Settings › Workspace. The workspace has a 30-day grace period for
            restoration. Final removal can take longer if a Story or a temporary
            upload still needs attention. We retain the action log and deletion
            receipts to document what happened. You can unlink Telegram in
            Settings › Connections at any time.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">
            15. Changes to this policy
          </h2>
          <p className="mt-3">
            We may update this policy from time to time. The &quot;Last
            updated&quot; date at the top of this page always reflects the most
            recent revision.
          </p>
        </section>

        <section>
          <h2 className="text-xl font-semibold text-foreground">16. Contact</h2>
          <p className="mt-3">
            Questions, requests, or complaints can be sent to <EmailLink />.
          </p>
        </section>
      </div>

      <div className="mt-12 border-t pt-6 text-sm text-muted-foreground">
        <p>
          See also our{" "}
          <Link href="/terms" className={linkClass}>
            Terms of Service
          </Link>
          .
        </p>
      </div>
    </div>
  )
}

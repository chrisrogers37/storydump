import Link from "next/link"

export function AutomateInstagramStories() {
  return (
    <>
      <p>
        That photo from last summer might make a great Story today. The sale
        you announced that same week? Probably less so. Here’s how to let
        Storydump look through your photos and keep the choice with your team.
      </p>

      <h2>Choose where to look</h2>
      <p>
        You can reuse eligible photos from your own Instagram feed when
        past posts are on. Your original post stays put. If past posts are
        off or unavailable, scheduled suggestions need an enabled{" "}
        <Link href="/use-cases/google-drive-to-instagram-stories">
          Google Drive folder
        </Link>{" "}
        with eligible media.
      </p>
      <p>
        Set your hours and time zone. Each scheduled check looks in your
        Library for a match. A photo might be too recent or still on a break
        after its last Story. Some checks find no match.
      </p>

      <h2>Want to choose every time?</h2>
      <p>
        Leave <strong>Post to Instagram for me</strong> off. You or a teammate
        can review waiting Stories in the web Queue. Telegram is optional.
        Link a group if you’d like review cards there too. Pick{" "}
        <strong>Skip</strong> to set a photo aside for a while,
        or <strong>Reject</strong> to keep it out of the workspace’s rotation
        until someone allows it again.
      </p>
      <p>
        Love the photo? Use the original to make and share your Story in
        Instagram. Then choose <strong>Posted myself</strong> in Storydump
        so your team knows you shared it.
      </p>

      <h2>What changes with direct publishing?</h2>
      <p>
        If direct publishing is available for your account and switched on,{" "}
        <strong>Approve</strong> in Queue asks Storydump to post through
        Instagram’s API. A rule can approve an eligible Story without a tap.
        For example, <strong>Returning items</strong> can do that for a photo
        Storydump has posted through the API before.
      </p>
      <p>
        Check the result before assuming a Story is live. Dry run simulates
        publishing for new approvals. If direct publishing is off at the next
        attempt, a Story waiting to publish goes back to Queue for review.
        A post already in progress can finish.
      </p>

      <h2>Where does the photo go when I use the API?</h2>
      <p>
        Instagram fetches the file itself, so it has to sit somewhere
        reachable for a moment. Storydump puts a private, temporary copy on
        Cloudinary, framed to the 9:16 Story size without cropping, and
        requests deletion when the Story posts, fails or is cancelled.
        We check for remaining copies older than 48 hours. Retries or
        manual review can take longer. For how your data is
        handled, see the <Link href="/privacy">Privacy page</Link>.
      </p>
    </>
  )
}

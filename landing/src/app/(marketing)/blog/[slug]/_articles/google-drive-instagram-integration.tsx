import Link from "next/link"

export function GoogleDriveInstagramIntegration() {
  return (
    <>
      <p>
        Your photographer just shared a folder of backstage shots. Want to
        mix them in with older photos from your Instagram feed? Storydump
        connects to Google Drive with read-only access. It can’t change or
        delete your files.
      </p>

      <h2>Give each folder a job</h2>
      <p>
        If Instagram past posts are off or unavailable, scheduled suggestions
        need an enabled Drive folder with eligible media. Connect Google Drive
        in Settings and choose <strong>Add folder</strong>.
        Connect Backstage and On stage separately if you want to give each a
        different share in <strong>Posting mix</strong>. Subfolders count
        toward the share of the folder you connected.
      </p>
      <p>
        Those shares are targets. Even with a 50/50 split, your next two
        Stories could both come from Backstage. See{" "}
        <Link href="/setup/media-organize">how to organize your folders</Link>.
      </p>

      <h2>When will a new shot come up?</h2>
      <p>
        Storydump checks connected folders periodically. Choose{" "}
        <strong>Sync Now</strong> to request a fresh check for files.
        A separate scheduled check looks for eligible media in your Library.
        It can find nothing, even after a sync.
      </p>

      <h2>Who shares the Story?</h2>
      <p>
        Review waiting Stories in the web Queue. You can also link a Telegram
        group for review cards. To post by hand, open the original photo,
        share it in Instagram, then choose <strong>Posted myself</strong>.
      </p>
      <p>
        Where direct publishing is available and enabled, choosing{" "}
        <strong>Approve</strong> in Queue asks Storydump to publish through
        Instagram’s API. A folder rule can approve eligible Stories without
        a tap. Check your rules before adding files you’re still working on.
      </p>

      <h2>What if I use a Telegram photo card and publish through the API?</h2>
      <p>
        For the API step, a private, temporary copy, framed to the 9:16 Story
        size, goes to Cloudinary. We request deletion when the Story posts,
        fails or is cancelled. We check for copies older than 48 hours.
        Retries or manual review can take longer.
        A Telegram card carries a copy of the photo too, and
        it stays in the chat. For how your data is handled, see the{" "}
        <Link href="/privacy">Privacy page</Link>.
      </p>
    </>
  )
}

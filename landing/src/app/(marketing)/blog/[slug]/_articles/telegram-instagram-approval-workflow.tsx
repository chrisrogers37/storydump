import Link from "next/link"

export function TelegramInstagramApproval() {
  return (
    <>
      <p>
        “Did anyone share that photo yet?” If your team already talks in
        Telegram, a review card can help you decide who’s posting.
        Telegram is optional. You can review waiting Stories in the web
        Queue without linking a chat.
      </p>

      <h2>Who can use a card?</h2>
      <p>
        An owner or admin can{" "}
        <Link href="/setup/connect">connect a Telegram group</Link>.
        Workspace members who’ve linked their own Telegram accounts can
        use the buttons on the card.
      </p>
      <p>
        If Instagram past posts are off or unavailable, scheduled suggestions
        need an enabled Google Drive folder with eligible media. Some checks
        find nothing to review.
      </p>

      <h2>What do the buttons do?</h2>
      <ul>
        <li>
          <strong>Posted myself</strong> tells the team you already shared
          the Story. Post it in Instagram first.
        </li>
        <li>
          <strong>Skip</strong> sets the item aside for a while.{" "}
          <strong>Reject</strong> asks first, then takes it out of rotation
          for the whole workspace. Changed your mind? Someone can choose{" "}
          <strong>Allow again</strong> on the card or in the Library.
        </li>
        <li>
          <strong>Post now</strong> asks Storydump to post through Instagram’s
          API when direct publishing is available and enabled. If it’s off,
          the button explains how to turn it on and leaves the Story waiting.
        </li>
      </ul>

      <h2>Why does a card already say Approved?</h2>
      <p>
        With direct publishing on, a rule your team chose can approve an
        eligible Story without a tap. The card can show the rule’s name in
        place of a teammate’s. An approval alone doesn’t tell you the Story
        went live. Check the result before posting it yourself.
      </p>
      <p>
        See an example of{" "}
        <Link href="/use-cases/approve-instagram-stories-in-telegram">
          a card after a teammate posts
        </Link>.
      </p>
    </>
  )
}

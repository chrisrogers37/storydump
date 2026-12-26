### Fixed

- **A Story with a link to add can no longer go out without it (#255).** Storydump can't add a link to a Story it posts, so a person posts it and adds the link. The Queue and the automatic approval already went by that, but a Telegram card still offered Post now, and Post again was offered in review everywhere. Now neither the card nor the Queue offers them for such a Story, and the server refuses them from Telegram, the web and the CLI alike, in a dry run too. A link added after the approval sends the Story back for review right before it would start, with the reason, and I posted it myself records the post. A Story that is already being posted still goes out without the link.

### Changed

- **A Telegram card shows the link a person has to add.** It stands under the slot, on a waiting card and on one sent for review. A link of more than 200 characters is not cut: the card says that it is in the Queue. A card keeps the link it was sent with, so after a change the Queue has the new one. Cards are sent without Telegram's preview of the page behind the link.

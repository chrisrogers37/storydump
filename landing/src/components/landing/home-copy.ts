import { faqs } from "@/config/faqs"

// Keep the existing FAQ questions and their analytics labels. The homepage
// and its structured data describe the same manual example.
const answers = new Map([
  [
    "What is Storydump?",
    "Storydump helps creators find older photos to share in Instagram Stories. In the manual example, you or a teammate review a photo in Queue and you post in Instagram. Access is by invitation in small batches.",
  ],
  [
    "Do I need Telegram?",
    "No. Review Stories in Queue on the web. A linked Telegram group can also receive review cards.",
  ],
  [
    "What content types are supported?",
    "Where available, past posts can include eligible photos and videos from your own professional Instagram feed. Age, credit and reuse settings affect what comes up. You can also use an optional Google Drive folder.",
  ],
  [
    "Can I manage multiple Instagram accounts?",
    "Yes. Accounts in a workspace share a schedule and posting mix. Use separate workspaces for clients who need different schedules.",
  ],
  [
    "What happens if I skip or reject a story?",
    "Both close the review for the whole workspace. Skip pauses selection of this item temporarily. Reject excludes the item from future selection with no expiration.",
  ],
  [
    "Is my content stored on your servers?",
    "Storydump keeps information about the media in your library and a record of decisions. Preparing media can involve temporary copies. Review cards sent to a linked Telegram group can leave a copy in the chat.",
  ],
])

export const homeFaqs = faqs.map(({ question, answer }) => ({
  question,
  answer: answers.get(question) ?? answer,
}))

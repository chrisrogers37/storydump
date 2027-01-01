import { siteConfig } from "@/config/site"

export const faqs = [
  {
    question: "What is Storydump?",
    answer:
      "Storydump helps creators find older photos to share in Instagram Stories. In the manual example, you or a teammate review a photo in Queue and you post in Instagram. Access is by invitation in small batches.",
  },
  {
    question: "Do I need Telegram?",
    answer:
      "No. Review Stories in Queue on the web. A linked Telegram group can also receive review cards.",
  },
  {
    question: "Do I need to give you my Instagram password?",
    answer:
      "No. Storydump uses the official Instagram Graph API with OAuth, so you authenticate directly with Meta. We never see or store your Instagram password.",
  },
  {
    question: "What content types are supported?",
    answer:
      "Past posts can include eligible photos and videos from your own professional Instagram feed. Age, credit and reuse settings affect what comes up. If past posts are off or unavailable, scheduled suggestions need an enabled Google Drive folder with eligible media.",
  },
  {
    question: "Can I manage multiple Instagram accounts?",
    answer:
      "Yes. Accounts use the workspace schedule and posting targets by default. Each account draws from its own eligible past posts. Use separate workspaces for clients who need different schedules.",
  },
  {
    question: "What happens if I skip or reject a story?",
    answer:
      "Both close the review for the whole workspace. Skip pauses selection of this item temporarily. Reject excludes the item from future selection until someone allows it again, in the Library or on the Story's Telegram card.",
  },
  {
    question: "Is my content stored on your servers?",
    answer:
      "Storydump keeps information about media in your library and a record of your decisions. We use temporary copies to prepare Stories for posting. Telegram review cards can leave copies in the chat. Our Privacy page explains what we keep from Instagram and Google Drive.",
  },
  {
    question: "Who built this?",
    answer: `Storydump is built by ${siteConfig.author.name}. Have questions or feedback? Reach out at ${siteConfig.contact.email}.`,
  },
]

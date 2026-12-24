import { FeedPhoto } from "@/components/pair/story-pair"
import { examples } from "@/lib/demo/creator-examples"
import { ACTION_LABELS } from "@/lib/intents"
import { pathForUseCase } from "@/lib/use-cases"
import { TextLink } from "./text-link"

const decisions = [
  {
    label: ACTION_LABELS.mark_posted,
    detail: "After you post in Instagram, record it here so your team knows.",
  },
  {
    label: ACTION_LABELS.skip,
    detail: "Set this photo aside for the whole workspace. It can come up again later.",
  },
  {
    label: ACTION_LABELS.reject,
    detail: "Keep this photo out of the workspace’s rotation indefinitely.",
  },
]

export function StoryReview() {
  return (
    <section aria-labelledby="review-heading" className="bg-paper py-12 text-ink md:py-20">
      <div className="mx-auto grid max-w-6xl items-center gap-8 px-4 md:grid-cols-2 lg:gap-16">
        <div>
          <p className="kicker text-tap-ink">Manual review</p>
          <h2 className="section-title mt-4 text-balance" id="review-heading">
            Would you share it again?
          </h2>
          <p className="mt-6 max-w-md leading-relaxed text-ink/80">
            Where available, you can choose to sync past posts from your own
            professional Instagram feed. Separately, Storydump checks your
            library on your schedule for an eligible photo. Some checks find no match.
          </p>
          <p className="mt-4 max-w-md leading-relaxed text-ink/80">
            You or a teammate review the photo in the web Queue. If you
            decide to share it, use your original photo to make and post
            the Story in Instagram. Your feed post stays put.
          </p>
          <p className="mt-4 text-sm text-ink-muted">
            You can also use photos from a{" "}
            <TextLink href={pathForUseCase("google-drive-to-instagram-stories")}>
              Google Drive folder
            </TextLink>
            .
          </p>
        </div>
        <div className="rounded-3xl bg-white px-5 py-6 sm:px-8 sm:py-8">
          <div className="flex items-center gap-4">
            <div className="w-16 shrink-0 rounded-lg">
              <FeedPhoto example={examples[0]} />
            </div>
            <div>
              <p className="text-sm text-ink-muted">Example · Nothing posts</p>
              <h3 className="mt-1 text-xl font-semibold tracking-tight">Instagram feed photo</h3>
              <p className="text-sm text-ink-muted">6 months ago</p>
            </div>
          </div>
          <dl className="mt-6">
            {decisions.map(({ label, detail }) => (
              <div key={label} className="border-t border-ink/10 py-4 last:pb-0 lg:grid lg:grid-cols-[8rem_1fr]">
                <dt className="font-semibold">{label}</dt>
                <dd className="text-sm leading-relaxed text-ink/80">{detail}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  )
}

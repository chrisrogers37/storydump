import Image from "next/image"
import Link from "next/link"
import { demoFor, exampleAsset, exampleById, type CreatorExample } from "@/lib/demo/creator-examples"

const ideas = [
  {
    id: "art",
    title: "Show a decision you made.",
    prompt: "The finished painting was the feed post. For the Story, ask what color people would have picked for the stripes.",
    link: "Review the painting",
  },
  {
    id: "photography",
    title: "Tell us what happened next.",
    prompt: "The surfer is just ahead of the wave. Did they ride it all the way in? Give the photo an ending.",
    link: "Review the surf photo",
  },
  {
    id: "dj",
    title: "Take a request.",
    prompt: "Bring back a shot from your last set. Ask which track people want to hear at the next one.",
    link: "Review the DJ photo",
  },
] satisfies { id: CreatorExample["id"]; title: string; prompt: string; link: string }[]

export function TurnOldPostsIntoStories() {
  return (
    <>
      <p>
        Pick an old post you still love. Start a new Instagram Story with the
        original photo and add one thing you left out of the caption. Check the
        crop, then share it to your Story. Your feed post stays put.
      </p>

      <h2>Which post is worth bringing back?</h2>
      <p>
        Look at your last few posts with a question in mind. What would you
        tell a friend if they pointed at that photo today? Start with the one
        you can answer in a sentence. Leave out old prices, expired offers and
        event dates that might look current.
      </p>

      <h2>Three Story ideas to try</h2>
      <p>
        Pick a photo to practice reviewing it in the sample Queue. No account
        needed. Nothing posts.
      </p>
      <ul role="list" className="grid list-none! gap-4 pl-0!">
        {ideas.map(({ id, title, prompt, link }) => {
          const photo = exampleById(id)
          return (
            <li key={id} className="grid grid-cols-[5rem_1fr] items-center gap-4 sm:grid-cols-[7rem_1fr] sm:gap-6">
              <Image
                src={exampleAsset(photo)}
                alt={photo.alt}
                width={112}
                height={140}
                className="h-auto w-full rounded-xl"
                unoptimized
              />
              <div>
                <strong className="block">{title}</strong>
                {prompt}
                <Link href={demoFor(photo, "/demo/queue")} prefetch={false} className="mt-1 block">
                  {link}
                </Link>
              </div>
            </li>
          )
        })}
      </ul>

      <h2>Check the frame before you share</h2>
      <p>
        Try fitting the whole photo on the vertical screen first. In the surf
        photo, zooming in on the board could cut off the wave. Put your
        question in the open water so people can still see both.
      </p>
      <p>
        Want help finding the next photo? If you have access to Storydump,
        you can{" "}
        <Link href="/use-cases/evergreen-instagram-stories">review suggestions from past posts</Link>.
        In manual mode, you or a teammate decide what to use. You share the
        Story in Instagram, then choose <strong>Posted myself</strong> in
        Storydump to record it.
      </p>
    </>
  )
}

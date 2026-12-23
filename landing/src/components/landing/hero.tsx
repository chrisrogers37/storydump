import { HeroSignup } from "@/components/landing/hero-signup"
import { StoryPair } from "@/components/landing/story-pair"
import styles from "./hero.module.css"

export function Hero() {
  return (
    <section aria-labelledby="hero-heading" className={`${styles.hero} text-ink motion-reduce:[&_*]:transition-none`}>
      <div className="mx-auto grid max-w-6xl grid-cols-1 gap-y-3 px-4 pt-4 pb-10 sm:max-lg:max-w-xl sm:py-10 lg:grid-cols-[1.1fr_1fr] lg:gap-x-10 lg:gap-y-6 lg:[@media(height>=832px)]:py-20">
        <div className="self-end">
          <p className="kicker mb-4 hidden items-center gap-2 lg:flex">
            <span aria-hidden="true" className="size-2 rounded-full bg-tap" />
            For Instagram creators
          </p>
          <h1
            id="hero-heading"
            className="font-display text-[clamp(2rem,10vw_+_0.125rem,3.5rem)] leading-[1.015] font-extrabold tracking-[-0.035em] text-balance lg:text-[clamp(3.75rem,5.3vw,4.5rem)]"
          >
            Give past posts <br />
            another Story<span aria-hidden="true" className="text-tap">.</span>
          </h1>
          <p className="mt-3 max-w-lg text-base text-pretty leading-snug text-ink/80 lg:mt-5 lg:text-xl lg:leading-normal">
            Storydump can suggest photos from your professional Instagram feed.
          </p>
        </div>
        <StoryPair />
        <p id="hero-review" className="max-w-lg leading-snug lg:text-lg">
          We bring back an old post.{" "}
          <strong className="block font-semibold tracking-[-0.015em]">
            Story it or skip it?{" "}
            <span className="inline-block">You or a teammate decide.</span>
          </strong>
          In this example, you post in Instagram.
        </p>
        <div className="min-w-0 self-start">
          <HeroSignup compact />
        </div>
      </div>
    </section>
  )
}

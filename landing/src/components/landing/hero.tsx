import { HeroSignup, SampleWorkspaceLink } from "@/components/landing/hero-signup"
import { PairScreen } from "@/components/pair/pair-screen"
import { examples } from "@/lib/demo/creator-examples"
import styles from "./hero.module.css"

export function Hero() {
  return (
    <PairScreen
      example={examples[0]}
      labelledBy="hero-heading"
      className={styles.hero}
      title={
        <>
          <p className={`kicker mb-4 items-center gap-2 ${styles.kicker}`}>
            <span aria-hidden="true" className="size-2 rounded-full bg-tap" />
            For Instagram creators
          </p>
          <h1 id="hero-heading" className={`font-headline tracking-[-0.025em] ${styles.headline}`}>
            Give past posts <br />
            another Story.
          </h1>
        </>
      }
      action={<HeroSignup wall />}
    >
      <p className="max-w-lg text-pretty font-medium leading-snug">
        Storydump can suggest photos from your professional Instagram feed. We
        bring back an old post. <strong className="inline-block font-bold">Story it or skip it?</strong>{" "}
        You or a teammate decide. In this example, you post in Instagram.
      </p>
      <SampleWorkspaceLink className="mt-1 inline-flex min-h-11 items-center gap-2 text-sm" arrow />
    </PairScreen>
  )
}

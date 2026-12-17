"use client"

import { useEffect, useRef, useState } from "react"
import { Pause, Play } from "lucide-react"
import { CreatorFrames, FeedPhoto } from "@/components/demo/creator-frames"
import { trackEvent } from "@/lib/analytics"
import { exampleAsset, examples } from "@/lib/demo/creator-examples"
import { useExample } from "./example-selection"
import styles from "./hero.module.css"

export function ReviewPhoto() {
  const { example } = useExample()
  return <FeedPhoto example={example} />
}

export function StoryPair() {
  const { example, select } = useExample()
  const panel = useRef<HTMLDivElement>(null)
  // Until the browser has read the motion preference, the controls are inert.
  const [playing, setPlaying] = useState<boolean | null>(null)
  const [visible, setVisible] = useState(false)
  const [hover, setHover] = useState(false)
  const current = examples.indexOf(example)

  useEffect(() => {
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)")
    // A preference change may stop motion. Only Play can undo a deliberate stop.
    const syncMotion = () => setPlaying(current => motion.matches ? false : (current ?? true))
    syncMotion()
    motion.addEventListener("change", syncMotion)

    let onScreen = true
    const syncVisibility = () => setVisible(onScreen && !document.hidden)
    syncVisibility()
    const observer = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting
      syncVisibility()
    })
    observer.observe(panel.current!)
    document.addEventListener("visibilitychange", syncVisibility)
    return () => {
      observer.disconnect()
      motion.removeEventListener("change", syncMotion)
      document.removeEventListener("visibilitychange", syncVisibility)
    }
  }, [])

  useEffect(() => {
    if (!playing || !visible || hover) return
    const timer = window.setTimeout(() => select(examples[(current + 1) % examples.length]), 5500)
    return () => window.clearTimeout(timer)
  }, [current, playing, visible, hover, select])

  return (
    <div
      ref={panel}
      role="group"
      aria-label="Creator examples"
      aria-roledescription="carousel"
      className={styles.gallery}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={(event) => {
        if (event.target.matches(":focus-visible")) setPlaying(false)
      }}
    >
      <div aria-live={playing ? "off" : "polite"} aria-atomic="true">
        <div key={example.id} className={styles.pair}>
          <CreatorFrames example={example} />
        </div>
      </div>
      <div className={styles.controls}>
        {examples.map((item) => (
          <button
            type="button"
            disabled={playing === null}
            key={item.id}
            aria-label={item.label}
            title={item.label}
            aria-pressed={item === example}
            className={styles.thumb}
            onClick={() => {
              setPlaying(false)
              if (item !== example) {
                select(item)
                trackEvent("Demo Tap", { action: "another" })
              }
            }}
          >
            <span style={{ backgroundImage: `url(${exampleAsset(item)})` }} />
          </button>
        ))}
        <button
          type="button"
          disabled={playing === null}
          className={styles.play}
          aria-label={playing ? "Pause examples" : "Play examples"}
          onClick={() => { setHover(false); setPlaying(!playing) }}
        >
          {playing ? <Pause aria-hidden /> : <Play aria-hidden />}
        </button>
      </div>
    </div>
  )
}

"use client"

import { useSyncExternalStore, type ComponentProps } from "react"
import { PairScreen } from "@/components/pair/pair-screen"
import { FeedPhoto } from "@/components/pair/story-pair"
import { trackEvent } from "@/lib/analytics"
import { examples } from "@/lib/demo/creator-examples"
import { useExample } from "./example-selection"
import styles from "./hero.module.css"

const never = () => () => {}

/** The names of the examples: one choice out of six, so the arrow keys move it
 *  and a screen reader says which one is chosen. It changes the photo, the wall,
 *  the header and the browser's bar together. Nothing changes by itself. */
export function ExampleNames() {
  const { example, select } = useExample()
  // Until the page runs, a tap would move the choice and leave the photo.
  const running = useSyncExternalStore(never, () => true, () => false)
  return (
    <fieldset disabled={!running} className={styles.names}>
      <legend className="sr-only">Creator examples</legend>
      {examples.map((item) => (
        <label
          key={item.id}
          className={`rounded-sm has-focus-visible:outline-2 has-focus-visible:outline-offset-2 ${styles.name}`}
        >
          <input
            type="radio"
            name="creator-example"
            value={item.id}
            // A reload starts with the first photo, so no browser may bring back an older choice.
            autoComplete="off"
            // Safari resets the field to this attribute when it brings the page back.
            ref={(input) => { if (input) input.defaultChecked = item === example }}
            checked={item === example}
            onChange={() => {
              select(item)
              trackEvent("Demo Tap", { action: "another" })
            }}
            className="sr-only"
          />
          {item.label}
        </label>
      ))}
    </fieldset>
  )
}

/** The homepage's first screen, on the chosen example. */
export function ExampleScreen(props: Omit<ComponentProps<typeof PairScreen>, "example" | "announce">) {
  return <PairScreen {...props} example={useExample().example} announce />
}

/** The chosen example's photo, further down the page. */
export function ExamplePhoto() {
  return <FeedPhoto example={useExample().example} />
}

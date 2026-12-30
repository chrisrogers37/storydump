import type { ReactNode } from "react"
import { wallOf } from "@/design/wall"
import { wallFont } from "@/design/wall-font"
import type { CreatorExample } from "@/lib/demo/creator-examples"
import { cn } from "@/lib/utils"
import styles from "./pair-screen.module.css"
import { StoryPair } from "./story-pair"

/**
 * A first screen around one photo: a wall in the photo's colour and, from top
 * to bottom, a line, the pair, the white pill and the words. The homepage and
 * the sample share it, so each part stands at the same place on both. With
 * room for two columns the pair stands beside the rest.
 */
export function PairScreen({ example, labelledBy, title, action, children, className, announce = false }: {
  example: CreatorExample
  /** The id of the heading in `title`. */
  labelledBy: string
  title: ReactNode
  action: ReactNode
  children: ReactNode
  className?: string
  /** Reads a new photo out, for a page where the choice keeps the focus. */
  announce?: boolean
}) {
  return (
    <section
      aria-labelledby={labelledBy}
      className={cn("surface-wall motion-reduce:[&_*]:transition-none", wallFont.variable, styles.screen, className)}
      style={wallOf(example)}
    >
      <div className={styles.grid}>
        <div className={styles.title}>{title}</div>
        <div className={styles.pair} aria-live={announce ? "polite" : undefined}>
          {/* A new photo gets new frames: its placeholder shows, not the photo before. */}
          <StoryPair key={example.id} example={example} />
        </div>
        <div className={styles.action}>{action}</div>
        <div className={styles.words}>{children}</div>
      </div>
    </section>
  )
}

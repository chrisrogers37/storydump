import Image from "next/image"
import { ImageIcon } from "lucide-react"
import { exampleAsset, type CreatorExample } from "@/lib/demo/creator-examples"
import styles from "./creator-frames.module.css"

export function FeedPhoto({ example }: { example: CreatorExample }) {
  return (
    <div className={styles.photo}>
      <ImageIcon aria-hidden strokeWidth={1.25} className="size-1/3 text-ink-muted" />
      <Image unoptimized loading="eager" width={640} height={800} src={exampleAsset(example)} alt={example.alt} />
    </div>
  )
}

/** Mirrors the shape of story_transformation for stills. The foreground
 * always shows the complete file. Only the blurred backdrop fills the frame. */
export function CreatorFrames({ example }: { example: CreatorExample }) {
  const src = exampleAsset(example)
  return (
    <div className={styles.frames}>
      <figure>
        <div className={styles.original}><FeedPhoto example={example} /></div>
        <figcaption>Feed post <span>6 months ago</span></figcaption>
      </figure>
      <svg aria-hidden="true" className={styles.arrow} viewBox="0 0 80 52" fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M5 39Q25 7 71 23M56 6L74 24L49 33" />
      </svg>
      <figure>
        <div className={styles.story} data-story-frame="">
          <div aria-hidden="true" className={styles.backdrop} style={{ backgroundImage: `url(${src})` }} />
          <ImageIcon aria-hidden strokeWidth={1.25} className="absolute size-1/3 text-ink-muted" />
          <Image unoptimized loading="eager" width={640} height={800} src={src} alt="The full image in a vertical Story with a blurred background" />
        </div>
        <figcaption>Story preview <span>Example only</span></figcaption>
      </figure>
    </div>
  )
}

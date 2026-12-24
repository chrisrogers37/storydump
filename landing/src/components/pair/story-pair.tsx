import { exampleAsset, exampleSrcSet, type CreatorExample } from "@/lib/demo/creator-examples"
import styles from "./story-pair.module.css"

// How wide the photo stands in the Story. The small places use it too: a page
// that shows a photo several times then loads one file of it.
const SIZES = "(min-width: 34rem) 20.5rem, 59vw"

/** The photo of a feed post, 4:5. */
export function FeedPhoto({ example, alt = example.alt, first = false }: {
  example: CreatorExample
  alt?: string
  /** On the first screen: loaded at once, ahead of everything else. */
  first?: boolean
}) {
  return (
    // Two prepared sizes and nothing for the image optimizer to do.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      loading={first ? "eager" : "lazy"}
      fetchPriority={first ? "high" : undefined}
      decoding="async"
      width={640}
      height={800}
      sizes={SIZES}
      srcSet={exampleSrcSet(example)}
      src={exampleAsset(example)}
      alt={alt}
      className={styles.photo}
      style={{ backgroundImage: `url(${example.blur})` }}
    />
  )
}

/**
 * One photo twice, as the feed post it was and as the Story it becomes, and
 * the arrow between them. It stands on a wall (`surface-wall`) and nothing in
 * it moves. The Story is built the way story_transformation builds a still:
 * the whole photo, with its own blurred copy above and below.
 */
export function StoryPair({ example }: { example: CreatorExample }) {
  return (
    <div className={styles.pair}>
      <figure className={styles.post}>
        <div className={styles.frame}>
          <FeedPhoto first example={example} />
        </div>
        <figcaption>
          <strong>Feed post</strong> <span className="block">6 months ago</span>
        </figcaption>
      </figure>
      <figure className={styles.story}>
        <div className={styles.frame} data-story-frame="">
          <div aria-hidden="true" className={styles.edges} style={{ backgroundImage: `url(${example.blur})` }} />
          <FeedPhoto first example={example} alt="The full image in a vertical Story with a blurred background" />
        </div>
        <figcaption>
          <strong>Story preview</strong> <span>Example only</span>
        </figcaption>
      </figure>
      <svg
        aria-hidden="true"
        className={styles.arrow}
        viewBox="0 0 343 393.55"
        fill="none"
        stroke="currentColor"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path fill="currentColor" stroke="none" d="M46.6 151C43 100.6 71 71 106.8 86L104.2 92C74 77.4 47 104 49.4 151Z" />
        <path strokeWidth="5.4" d="M101 75.1L112.5 91.5L91.3 97.2" />
      </svg>
    </div>
  )
}

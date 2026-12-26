import type { CSSProperties } from "react"

/** Puts a photo's colour where `surface-wall` reads it. */
export function wallOf({ wall }: { wall: string }) {
  return { "--wall": wall } as CSSProperties
}

/** For a call to action beside the wall's one black button: an outline there,
 *  the ink pill everywhere else. The outline is slim on a touch screen too, and a
 *  thumb gets 44px around it. */
export const outlineOnWall =
  "relative on-wall:min-h-0 on-wall:border-[1.5px] on-wall:border-white on-wall:bg-transparent on-wall:hover:bg-accent on-wall:after:absolute on-wall:after:inset-x-0 on-wall:after:-inset-y-1.5"

/** The white pill under a pair. */
export const pillClass = "flex h-13 w-full rounded-full bg-white p-[3px]"

/** Focus for a button in that pill: a line inside the button. Around it, the
 *  line would cross from the white pill to the wall and be seen on neither. */
export const focusInside =
  "focus-visible:ring-0 focus-visible:ring-offset-0 focus-visible:outline-2 focus-visible:-outline-offset-6 focus-visible:outline-current focus-visible:outline-solid"

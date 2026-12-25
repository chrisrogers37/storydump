/**
 * The Library's cards: as many in a row as fit, none narrower than 232 px,
 * where its badges and buttons still have room. Here for the page and its
 * loading state alike, so that a card appears where its placeholder stood.
 * `min(…,100%)`: with a large text size one card can ask for more than a phone has.
 */
export const LIBRARY_COLUMNS = "grid gap-3 grid-cols-[repeat(auto-fill,minmax(min(14.5rem,100%),1fr))]";

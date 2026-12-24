/**
 * The example photos: one series, so that it looks like one account. The first
 * stands on the homepage and opens with the sample. "Review again" there brings
 * the next one, and `/demo?example=ID` opens the sample with any of them.
 *
 * `wall` is the one flat colour the screen around the photo wears: the photo's
 * own strongest colour, dark enough for white words at 7:1. `blur` is the
 * photo at 16 x 20 pixels: the Story's blurred edges, and what fills a frame
 * until the photo is there.
 *
 * Photos by Mae Mu, from Unsplash (Unsplash License).
 */
export const examples = [
  {
    id: "tangerine",
    alt: "A tangerine with its stem and one leaf on light blue",
    wall: "#005f83",
    blur: "data:image/webp;base64,UklGRmwAAABXRUJQVlA4IGAAAADwAwCdASoQABQAPrVInkmnJCKhMAgA4BaJZgCdMoRwEGAAUo+QYvQAAP6ukZtOyMujcPL18lkB+pMBcty6F0nXLsP1qxEd5dZsPOatd0GB3wukb2mmUuOPyJ0XynQAAAA=",
  },
  {
    id: "slices",
    alt: "Orange slices falling onto a wet blue table with ice cubes",
    wall: "#005f88",
    blur: "data:image/webp;base64,UklGRp4AAABXRUJQVlA4IJIAAAAQBQCdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRwN5B+JPCBGGPsBdi28kgBy38AAP0cGrL8eBk442lBfkYNW/9z+PNIzQuClE442z5x2U9zqz/5Dzpa+JNxcS35uyYrWzYBBIHwrmWu715cKvi0zJPf3/z+Rpz2bzwailTHsuw//8WvmYV5X5vZya5pfxwAAA==",
  },
  {
    id: "ice",
    alt: "Three orange halves among ice cubes and drops of water on blue",
    wall: "#00607a",
    blur: "data:image/webp;base64,UklGRo4AAABXRUJQVlA4IIIAAAAwBACdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRwL8BCEG8nAgi+NogA/uKsHHyZfwbm07tL2OB7vQ/Dxc+7wz3VW/vzwYl+niU/9zR0D8lJBahKDXjaUsBkwUmEiRpXzUS2II137jG5uPqflrqGN/tL9n2h7B3q8eAWrAxQAAAA",
  },
  {
    id: "glass",
    alt: "A pink drink with a slice of orange in a stemmed glass",
    wall: "#00607e",
    blur: "data:image/webp;base64,UklGRnAAAABXRUJQVlA4IGQAAAAQBACdASoQABQAPrVInkmnJCKhMAgA4BaJaFefTtZwCMVQRPrN6Xv7wAD+7O68SSuU1nn94Vot060zG/+D8RUSKZdH71V9O71QNBnGuvSiiP2Qv05qU93k72YO6ts8FnDrYAAA",
  },
  {
    id: "halved",
    alt: "Half an orange in a glass, seen from above on light blue",
    wall: "#006082",
    blur: "data:image/webp;base64,UklGRnIAAABXRUJQVlA4IGYAAADQBACdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRwN6SngDeXf1mAzKhECLMUAAD+rjNvQC+nybxnCSX10kJap/pYn9mn3/Mm+KF9/bEhxWBgo8DDOwE7YHXgoblVE7g+j7SAAAA=",
  },
] as const

export type CreatorExample = (typeof examples)[number]

export function exampleById(id: string | null) {
  return examples.find((item) => item.id === id) ?? examples[0]
}

/** The photo `steps` further down the list. After the last comes the first. */
export function exampleAfter(example: CreatorExample, steps: number) {
  return examples[(examples.indexOf(example) + steps) % examples.length]
}

export function demoFor(example: CreatorExample, path = "/demo") {
  if (example.id === examples[0].id) return path
  return `${path}${path.includes("?") ? "&" : "?"}example=${example.id}`
}

/** The photo at its full size, 640 x 800. */
export function exampleAsset(example: CreatorExample) {
  return `/examples/${example.id}.webp`
}

/** Both files of a photo, for the browser to pick the one its screen needs. */
export function exampleSrcSet(example: CreatorExample) {
  return `/examples/${example.id}-440.webp 440w, ${exampleAsset(example)} 640w`
}

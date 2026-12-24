/**
 * The example photos. The first stands on the homepage and opens with the
 * sample; `/demo?example=ID` opens the sample with any of them.
 *
 * `wall` is the one flat colour the screen around the photo wears: the photo's
 * own strongest colour, dark enough for white words at 7:1. `blur` is the
 * photo at 16 x 20 pixels: the Story's blurred edges, and what fills a frame
 * until the photo is there.
 */
export const examples = [
  {
    id: "fashion",
    alt: "A model in a chartreuse coat against a deep blue sky",
    wall: "#1e4d96",
    blur: "data:image/webp;base64,UklGRpwAAABXRUJQVlA4IJAAAAAwBACdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRwIsAAszcJmVah5bAA/uQjWMLPsJ6LgAmycOTKcgHg58Yq7/cIKkl4IXfJeDlV2x1JK8n3SxOKAy/79ZFcF9Xn4RXdTlLgLUcGYtqjYXrFJ40hXgqtxMmMaTea+qj88mz7WQVnUin4Nb1GVRkA8LcAAAA=",
  },
  {
    id: "photography",
    alt: "An aerial photo of a surfer on a yellow board beside a breaking wave",
    wall: "#0f4642",
    blur: "data:image/webp;base64,UklGRmIAAABXRUJQVlA4IFYAAAAwBACdASoQABQAPrVInkmnJCKhMAgA4BaJYgCdMoACiMsZW+WFUYwhagAA/NftEoDJEj2OSkCWbnOFUSona4dFYx9pH7QZT+FCQOgwSBE9pi0Y/wwAAA==",
  },
  {
    id: "art",
    alt: "A painting of a red lobster and a lemon on blue stripes",
    wall: "#0b1fab",
    blur: "data:image/webp;base64,UklGRrQAAABXRUJQVlA4IKgAAAAwBQCdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRiumAf0D2Vd5AAw6pAoloXkoSk0gD6avWLnJWa3eCR7HvMAWp4CTX/L5a33mc4Ts9TqdnnzeC//7vwgzY2hFPGErgmK2XmYStm4Tx9ozM+OoOqaMgBPdD4DrFi1FummH6f3H+O7ly1m9WiPDhsZ/2/AgZnJvuHtEqsEiF53Tnnk0OA8s9mzxGXgAA=",
  },
  {
    id: "strings",
    alt: "A cellist playing in a shaft of sunlight",
    wall: "#5a311a",
    blur: "data:image/webp;base64,UklGRnwAAABXRUJQVlA4IHAAAABQBACdASoQABQAPrVIn0onJCKhsAgA4BaJZACdMoRwACVSfLDWspkHgvMcAP7vWd638HRSO4FmGpC4+NapDqTDvTIZ6ufE/ouipRivGz8lmG0Cnd0g+BkbMLcsGiRNtiROQvk/76mSHwsh1WOtjvAA",
  },
  {
    id: "dj",
    alt: "A DJ at the decks under red stage lights",
    wall: "#6e1c0f",
    blur: "data:image/webp;base64,UklGRo4AAABXRUJQVlA4IIIAAACQBACdASoQABQAPrVKnkmnJCKhMAgA4BaJbACdMoRwN6AAYKXUQkCiUwrjPcAA/u6Xogli/NymlFWgsDedDmR5C9xnXa/peVKnXS7DlEMwv/iYPzsVnm9OgZFJOFfcsBBg/qBkc3qIPPGhhmGMkiSq+eCrH/Wy45ALj/3oqfJ5+AAA",
  },
] as const

export type CreatorExample = (typeof examples)[number]

export function exampleById(id: string | null) {
  return examples.find((item) => item.id === id) ?? examples[0]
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

/**
 * The example photos, one for each kind of creator the site speaks to. The
 * first stands on the homepage and opens with the sample. On the homepage a
 * tap on a `label` shows its photo, "Review again" in the sample brings the
 * next one, and `/demo?example=ID` opens the sample with any of them.
 *
 * `wall` is the one flat colour the screen around the photo wears: the photo's
 * own strongest colour, dark enough for white words at 7:1. `blur` is the
 * photo at 16 x 20 pixels: the Story's blurred edges, and what fills a frame
 * until the photo is there.
 *
 * The meme's photo is by Zaur Ibrahimov, from Unsplash (Unsplash License).
 */
export const examples = [
  {
    id: "photography",
    label: "Photographer",
    alt: "An aerial photo of a surfer on a yellow board beside a breaking wave",
    wall: "#0f4642",
    blur: "data:image/webp;base64,UklGRmIAAABXRUJQVlA4IFYAAAAwBACdASoQABQAPrVInkmnJCKhMAgA4BaJYgCdMoACiMsZW+WFUYwhagAA/NftEoDJEj2OSkCWbnOFUSona4dFYx9pH7QZT+FCQOgwSBE9pi0Y/wwAAA==",
  },
  {
    id: "fashion",
    label: "Model",
    alt: "A model in a chartreuse coat against a deep blue sky",
    wall: "#1e4d96",
    blur: "data:image/webp;base64,UklGRpwAAABXRUJQVlA4IJAAAAAwBACdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRwIsAAszcJmVah5bAA/uQjWMLPsJ6LgAmycOTKcgHg58Yq7/cIKkl4IXfJeDlV2x1JK8n3SxOKAy/79ZFcF9Xn4RXdTlLgLUcGYtqjYXrFJ40hXgqtxMmMaTea+qj88mz7WQVnUin4Nb1GVRkA8LcAAAA=",
  },
  {
    id: "art",
    label: "Artist",
    alt: "A painting of a red lobster and a lemon on blue stripes",
    wall: "#0b1fab",
    blur: "data:image/webp;base64,UklGRrQAAABXRUJQVlA4IKgAAAAwBQCdASoQABQAPrVInkmnJCKhMAgA4BaJbACdMoRiumAf0D2Vd5AAw6pAoloXkoSk0gD6avWLnJWa3eCR7HvMAWp4CTX/L5a33mc4Ts9TqdnnzeC//7vwgzY2hFPGErgmK2XmYStm4Tx9ozM+OoOqaMgBPdD4DrFi1FummH6f3H+O7ly1m9WiPDhsZ/2/AgZnJvuHtEqsEiF53Tnnk0OA8s9mzxGXgAA=",
  },
  {
    id: "strings",
    label: "Musician",
    alt: "A cellist playing in a shaft of sunlight",
    wall: "#5a311a",
    blur: "data:image/webp;base64,UklGRnwAAABXRUJQVlA4IHAAAABQBACdASoQABQAPrVIn0onJCKhsAgA4BaJZACdMoRwACVSfLDWspkHgvMcAP7vWd638HRSO4FmGpC4+NapDqTDvTIZ6ufE/ouipRivGz8lmG0Cnd0g+BkbMLcsGiRNtiROQvk/76mSHwsh1WOtjvAA",
  },
  {
    id: "dj",
    label: "DJ",
    alt: "A DJ at the decks under red stage lights",
    wall: "#6e1c0f",
    blur: "data:image/webp;base64,UklGRo4AAABXRUJQVlA4IIIAAACQBACdASoQABQAPrVKnkmnJCKhMAgA4BaJbACdMoRwN6AAYKXUQkCiUwrjPcAA/u6Xogli/NymlFWgsDedDmR5C9xnXa/peVKnXS7DlEMwv/iYPzsVnm9OgZFJOFfcsBBg/qBkc3qIPPGhhmGMkiSq+eCrH/Wy45ALj/3oqfJ5+AAA",
  },
  {
    id: "meme",
    label: "Meme",
    alt: "An alpaca with red hair over its eyes. Above it: “Posted a banger at 3 a.m. Nobody saw it.”",
    wall: "#6d5600",
    blur: "data:image/webp;base64,UklGRqoAAABXRUJQVlA4IJ4AAABQBACdASoQABQAPtFUo0uoJKMhsAgBABoJbACdMoMYAEmlW6XkFEpWTBSQAP7rHnH03GwMGoMuygouLF/09LdyCagr6qc9pKq/s/MfOGD2oI15v1aEQVHASv6Qed3Itm8wPkW5TPpjxKuvEZQMOl49B8Ew4NulhPqp5rvbulbsMqJucvPihVMEaoF6WVwbdIZjqIeoYYhk5/k3R0mwAA==",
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

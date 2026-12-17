export const examples = [
  { id: "dj", label: "DJ", alt: "A DJ at the decks under red stage lights" },
  { id: "art", label: "Art", alt: "A painting of a red lobster and a lemon on blue stripes" },
  { id: "photography", label: "Photography", alt: "An aerial photo of a surfer on a yellow board beside a breaking wave" },
  { id: "strings", label: "Cello", alt: "A cellist playing in a shaft of sunlight" },
  { id: "fashion", label: "Fashion", alt: "A model in a chartreuse coat against a deep blue sky" },
] as const

export type CreatorExample = (typeof examples)[number]

export function exampleById(id: string | null) {
  return examples.find((item) => item.id === id) ?? examples[0]
}

export function demoFor(example: CreatorExample, path = "/demo") {
  if (example.id === examples[0].id) return path
  return `${path}${path.includes("?") ? "&" : "?"}example=${example.id}`
}

export function exampleAsset(example: CreatorExample) {
  return `/examples/${example.id}.webp`
}

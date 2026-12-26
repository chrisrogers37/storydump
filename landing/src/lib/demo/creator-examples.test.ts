import { readFileSync } from "node:fs"
import path from "node:path"
import { describe, expect, it } from "vitest"
import { exampleAsset, exampleById, exampleSrcSet, examples } from "./creator-examples"

const file = (url: string) => readFileSync(path.join(__dirname, "../../../public", url))

/** WCAG's contrast of white words on a colour like #1e4d96. */
function whiteOn(hex: string) {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const c = parseInt(hex.slice(at, at + 2), 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)
}

describe.each(examples)("the example photo $id", (example) => {
  it("stands on a wall of its own that carries white words at 7:1", () => {
    expect(example.wall).toMatch(/^#[0-9a-f]{6}$/)
    expect(whiteOn(example.wall)).toBeGreaterThanOrEqual(7)
    expect(examples.filter((other) => other.wall === example.wall)).toHaveLength(1)
  })

  it("comes in two files, the one for most phones the lighter", () => {
    const [small, large] = exampleSrcSet(example).split(", ").map((entry) => entry.split(" "))
    expect([small[1], large[1]]).toEqual(["440w", "640w"])
    expect(large[0]).toBe(exampleAsset(example))
    for (const [url] of [small, large]) expect(file(url).toString("ascii", 8, 12)).toBe("WEBP")
    expect(file(small[0]).byteLength).toBeLessThan(file(large[0]).byteLength)
    expect(file(large[0]).byteLength).toBeLessThanOrEqual(100 * 1024)
  })

  it("has a placeholder of its own that weighs next to nothing", () => {
    expect(example.blur).toMatch(/^data:image\/webp;base64,[\w+/]+=*$/)
    expect(example.blur.length).toBeLessThanOrEqual(400)
    expect(examples.filter((other) => other.blur === example.blur)).toHaveLength(1)
  })
})

it("opens a link to the sample on the photo it names, the links of earlier versions too", () => {
  for (const id of ["dj", "art", "photography", "strings", "fashion", "meme"]) {
    expect(exampleAsset(exampleById(id))).toBe(`/examples/${id}.webp`)
  }
})

it("says the words that stand in a photo", () => {
  expect(exampleById("meme").alt).toContain("“Posted a banger at 3 a.m. Nobody saw it.”")
})

// @vitest-environment jsdom

import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { Header } from "@/components/layout/header"
import { demoFor, exampleAsset, examples, type CreatorExample } from "@/lib/demo/creator-examples"
import { capture } from "@/lib/posthog"
import { ExampleSelection } from "./example-selection"
import { Hero } from "./hero"
import { StoryReview } from "./story-review"

vi.mock("@/lib/posthog", () => ({ capture: vi.fn() }))
vi.mock("next/navigation", () => ({ usePathname: () => "/" }))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers()
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  act(() => root.render(<ExampleSelection><Header /><Hero /><StoryReview /></ExampleSelection>))
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const names = () => [...host.querySelectorAll<HTMLInputElement>("fieldset input")]
const label = (name: HTMLInputElement) => name.labels![0].textContent
const tap = (example: CreatorExample) => act(() => names().find((name) => label(name) === example.label)!.labels![0].click())
const wall = (element: string) => host.querySelector<HTMLElement>(element)!.style.getPropertyValue("--wall")

/** Everything on the page that follows the chosen example. */
const shown = () => ({
  chosen: names().filter((name) => name.checked).map(label),
  photos: [...host.querySelectorAll("img")].map((photo) => photo.getAttribute("src")),
  walls: [wall("header"), wall("section"), document.head.querySelector('meta[name="theme-color"]')?.getAttribute("content")],
  sample: [...host.querySelectorAll('a[href^="/demo"]')].map((link) => link.getAttribute("href")),
})
const all = (example: CreatorExample) => ({
  chosen: [example.label],
  photos: Array(3).fill(exampleAsset(example)),
  walls: Array(3).fill(example.wall),
  sample: Array(2).fill(demoFor(example)),
})

it("names the kinds of creators in one row and opens on the first", () => {
  expect(names().map(label)).toEqual(["Photographer", "Model", "Artist", "Musician", "DJ", "Meme"])
  expect(shown()).toEqual(all(examples[0]))
})

it("is one choice out of six for a keyboard and a screen reader", () => {
  const group = host.querySelector("fieldset")!
  expect(group.querySelector("legend")?.textContent).toBe("Creator examples")
  expect(group.disabled).toBe(false)
  // The browser moves the choice with the arrow keys between radio buttons of one name.
  expect(names().map(({ type, name }) => [type, name])).toEqual(examples.map(() => ["radio", "creator-example"]))
})

it("changes the photo, the wall, the header, the browser's bar and the way to the sample with one tap", () => {
  for (const example of [...examples.slice(1), examples[0]]) {
    tap(example)
    expect(shown()).toEqual(all(example))
  }
  expect(vi.mocked(capture).mock.calls).toEqual(examples.map(() => ["Demo Tap", { action: "another" }]))
})

it("counts no tap on the name that is chosen already", () => {
  tap(examples[0])
  expect(capture).not.toHaveBeenCalled()
})

it("changes nothing by itself", () => {
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(shown()).toEqual(all(examples[0]))
  tap(examples[2])
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(shown()).toEqual(all(examples[2]))
})

it("keeps the choice when Safari brings the page back and resets its fields", () => {
  const dj = examples[4]
  tap(dj)
  for (const name of names()) name.checked = name.defaultChecked
  expect(shown()).toEqual(all(dj))
})

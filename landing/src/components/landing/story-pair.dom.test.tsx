// @vitest-environment jsdom

import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { capture } from "@/lib/posthog"
import { Header } from "@/components/layout/header"
import { ExampleSelection } from "./example-selection"
import { Hero } from "./hero"

vi.mock("@/lib/posthog", () => ({ capture: vi.fn() }))
vi.mock("next/navigation", () => ({ usePathname: () => "/" }))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers()
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("IntersectionObserver", class {
    observe() {}
    disconnect() {}
  })
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function mount(reducedMotion: boolean) {
  const motion = Object.assign(new EventTarget(), { matches: reducedMotion })
  vi.stubGlobal("matchMedia", () => motion)
  act(() => root.render(<ExampleSelection><Header /><Hero /></ExampleSelection>))
  return (matches: boolean) => act(() => {
    motion.matches = matches
    motion.dispatchEvent(new Event("change"))
  })
}

function select(label: string) {
  const button = host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!
  expect(button.disabled).toBe(false)
  act(() => button.click())
}

function checkSelection(label: string, href: string) {
  expect(host.querySelector('[aria-pressed="true"]')?.getAttribute("aria-label")).toBe(label)
  const links = [...host.querySelectorAll('a[href^="/demo"]')]
  expect(links.map(link => link.getAttribute("href"))).toEqual([href, href])
}

it("rotates both links with the photo and stops on a manual choice", () => {
  mount(false)
  checkSelection("DJ", "/demo")
  act(() => { vi.advanceTimersByTime(5500) })
  checkSelection("Art", "/demo?example=art")
  expect(capture).not.toHaveBeenCalled()
  select("Cello")
  select("Cello")
  expect(capture).toHaveBeenCalledTimes(1)
  expect(capture).toHaveBeenCalledWith("Demo Tap", { action: "another" })
  act(() => { vi.advanceTimersByTime(5500) })
  checkSelection("Cello", "/demo?example=strings")
})

it("waits for Play with reduced motion and respects Pause", () => {
  mount(true)
  act(() => { vi.advanceTimersByTime(5500) })
  checkSelection("DJ", "/demo")
  select("Play examples")
  act(() => { vi.advanceTimersByTime(5500) })
  select("Pause examples")
  act(() => { vi.advanceTimersByTime(5500) })
  checkSelection("Art", "/demo?example=art")
})

it("keeps an explicit photo choice when motion preferences change", () => {
  const setReducedMotion = mount(false)
  select("Art")
  setReducedMotion(true)
  setReducedMotion(false)
  act(() => { vi.advanceTimersByTime(5500) })
  checkSelection("Art", "/demo?example=art")
})

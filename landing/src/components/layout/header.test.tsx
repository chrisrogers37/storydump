import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { examples } from "@/lib/demo/creator-examples"
import { Hero } from "@/components/landing/hero"
import { Header } from "./header"

const route = vi.hoisted(() => ({ pathname: "/" }))
vi.mock("next/navigation", () => ({ usePathname: () => route.pathname }))

/** The header's own tag on a page. */
function bar(pathname: string) {
  route.pathname = pathname
  return renderToStaticMarkup(<Header />).match(/^<header[^>]*>/)![0]
}

it("wears the colour of the first screen's wall on the homepage", () => {
  const wall = `style="--wall:${examples[0].wall}"`
  expect(renderToStaticMarkup(<Hero />).match(/<section[^>]*>/)![0]).toContain(wall)
  expect(bar("/")).toContain(wall)
  expect(bar("/")).toContain("surface-wall")
})

it.each(["/blog", "/use-cases", "/terms"])("stays white on %s", (pathname) => {
  expect(bar(pathname)).toContain("bg-white/85")
  expect(bar(pathname)).not.toContain("wall")
})

import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { examples } from "@/lib/demo/creator-examples"
import { Hero } from "@/components/landing/hero"
import { Header } from "./header"

const route = vi.hoisted(() => ({ pathname: "/" }))
vi.mock("next/navigation", () => ({ usePathname: () => route.pathname }))

function render(pathname: string) {
  route.pathname = pathname
  const html = renderToStaticMarkup(<Header />)
  return { html, bar: html.match(/<header[^>]*>/)![0] }
}

it("wears the colour of the first screen's wall on the homepage, and so does the browser's bar", () => {
  const wall = `style="--wall:${examples[0].wall}"`
  expect(renderToStaticMarkup(<Hero />).match(/<section[^>]*>/)![0]).toContain(wall)
  const { html, bar } = render("/")
  expect(bar).toContain(wall)
  expect(bar).toContain("surface-wall")
  expect(html).toContain(`<meta name="theme-color" content="${examples[0].wall}"/>`)
})

it.each(["/blog", "/use-cases", "/terms"])("stays white on %s", (pathname) => {
  const { html, bar } = render(pathname)
  expect(bar).toContain("bg-white/85")
  expect(html).not.toMatch(/--wall|theme-color/)
})

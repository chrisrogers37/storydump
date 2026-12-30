import { expect, it } from "vitest"
import { buttonVariants } from "@/components/ui/button"
import { focusInside } from "./wall"

// The ring around a button would run from the white pill over to the wall and
// be seen on neither. `cn` has to drop it, and the button's hidden outline too.
it("shows a pill button's focus as a line inside it, and nothing around it", () => {
  const focus = buttonVariants({ className: focusInside }).split(" ").filter((name) => name.startsWith("focus-visible:"))
  expect(focus.sort()).toEqual([
    "focus-visible:-outline-offset-6",
    "focus-visible:outline-2",
    "focus-visible:outline-current",
    "focus-visible:outline-solid",
    "focus-visible:ring-0",
    "focus-visible:ring-offset-0",
    "focus-visible:ring-ring",
  ])
})

"use client"

import { usePathname } from "next/navigation"
import type { ReactNode } from "react"
import { wallOf } from "@/design/wall"
import { examples } from "@/lib/demo/creator-examples"

/** The sticky bar behind the header's links. On the homepage it is the top of
 *  the first screen's wall (`PairScreen`) and keeps that colour down the page. */
export function HeaderFrame({ children }: { children: ReactNode }) {
  if (usePathname() === "/") {
    return <header className="surface-wall sticky top-0 z-50 w-full" style={wallOf(examples[0])}>{children}</header>
  }
  return (
    <header className="sticky top-0 z-50 w-full border-b border-ink/10 bg-white/85 backdrop-blur-sm">
      {children}
    </header>
  )
}

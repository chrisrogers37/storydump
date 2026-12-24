"use client"

import { createContext, useContext, useState, type ReactNode } from "react"
import { demoFor, examples, type CreatorExample } from "@/lib/demo/creator-examples"
import type { Tracked } from "@/lib/analytics"
import { TrackedLink } from "@/components/analytics/tracked-link"

const Selection = createContext<{
  example: CreatorExample
  select: (example: CreatorExample) => void
}>({ example: examples[0], select: () => {} })

export function ExampleSelection({ children }: { children: ReactNode }) {
  const [example, select] = useState<CreatorExample>(examples[0])
  return <Selection.Provider value={{ example, select }}>{children}</Selection.Provider>
}

export function useExample() {
  return useContext(Selection)
}

/** Both entry points continue the currently visible example. */
export function SampleLink({ track, className, children }: {
  track: Extract<Tracked, { event: "Sample Workspace Click" }>
  className: string
  children: ReactNode
}) {
  const { example } = useExample()
  return (
    <TrackedLink
      href={demoFor(example)}
      prefetch={false}
      track={track}
      className={className}
    >
      {children}
    </TrackedLink>
  )
}

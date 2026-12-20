"use client"

import { createContext } from "react"

// Radix portals inherit React context but escape a hidden or inert DOM parent.
// Withhold their content during a hold so Radix also releases the focus trap,
// pointer lock and aria-hidden on the rest of the document.
export const PortalScope = createContext<{
  held: boolean
  label: string
  /** Keep inline content in place during a same-workspace check. Portals stay held. */
  rechecking?: boolean
} | null>(null)

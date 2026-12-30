"use client"

import Link from "next/link"
import { usePathname } from "next/navigation"
import type { ReactNode } from "react"
import { trackEvent } from "@/lib/analytics"

// Keep readers on the current page when it has a waitlist form.
const hasForm = (pathname: string) =>
  pathname === "/" ||
  pathname === "/use-cases" || pathname.startsWith("/use-cases/") ||
  pathname === "/blog" || pathname.startsWith("/blog/")

export function WaitlistLink({
  className,
  children,
  location = "header",
}: {
  className?: string
  children: ReactNode
  location?: "header" | "blog_post"
}) {
  const local = hasForm(usePathname())
  // A native fragment jump also moves the next Tab stop to the form.
  // The router scrolls but leaves the keyboard back at the shortcut.
  const Shortcut = local ? "a" : Link
  return (
    <Shortcut
      href={local ? "#waitlist" : "/#waitlist"}
      onClick={() => trackEvent("CTA Click", { location })}
      className={className}
    >
      {children}
    </Shortcut>
  )
}

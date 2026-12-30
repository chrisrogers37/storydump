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

const clicks = {
  header: { event: "CTA Click", props: { location: "header" } },
  blog_post: { event: "CTA Click", props: { location: "blog_post" } },
} as const

export function WaitlistLink({
  className,
  children,
  location = "header",
}: {
  className?: string
  children: ReactNode
  location?: keyof typeof clicks
}) {
  const local = hasForm(usePathname())
  const track = clicks[location]
  // A native fragment jump also moves the next Tab stop to the form.
  // The router scrolls but leaves the keyboard back at the shortcut.
  const Shortcut = local ? "a" : Link
  return (
    <Shortcut
      href={local ? "#waitlist" : "/#waitlist"}
      onClick={() => trackEvent(track.event, track.props)}
      className={className}
    >
      {children}
    </Shortcut>
  )
}

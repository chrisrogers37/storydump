import type { SVGProps } from "react"
import { siteConfig } from "@/config/site"
import { cn } from "@/lib/utils"

/** Outlined lettering keeps the same spacing even while the page font loads. */
export function Wordmark({ className, markClassName }: { className?: string; markClassName?: string }) {
  return (
    <span className={cn("inline-flex shrink-0 items-center gap-[0.24em] text-ink", className)}>
      <BrandMark className={cn("size-[1.52em] shrink-0 fill-tap", markClassName)} />
      <BrandLettering className="mt-[0.12em] w-[5.5em] shrink-0 fill-current" />
      <span className="sr-only">{siteConfig.name}</span>
    </span>
  )
}

export function BrandMark(props: SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true" {...props}>
      <path d="M44 3H18C8 3 3 9.5 3 17c0 5 3 9.5 8 11.5l16-7-10-3.7c-2-.8-1.5-3.8.8-3.8H32C38 14 42 10.5 44 3ZM4 45h26c10 0 15-6.5 15-14 0-5-3-9.5-8-11.5l-16 7 10 3.7c2 .8 1.5 3.8-.8 3.8H16C10 34 6 37.5 4 45Z" />
    </svg>
  )
}

export function BrandLettering(props: SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 184.1 33.1" aria-hidden="true" {...props}>
      <path d="M17.3 12.5h-6c-.2-1.5-1.2-2.1-2.8-2.1-1.3 0-2 .5-2 1.4 0 1 1 1.3 4.2 1.9 5 1 7 2.5 7 6 0 4.1-3.5 6.5-8.6 6.5C3 26.2.3 23.6 0 19.4h6c.2 1.6 1.3 2.3 3.2 2.3 1.5 0 2.3-.4 2.3-1.4 0-.9-.9-1.3-4.4-2C2.4 17.3.4 15.9.4 12.4c0-3.9 3.4-6.3 8.3-6.3 5.2 0 8.1 2.4 8.6 6.4Z" />
      <path d="M20.5 2h6.4v4.6H31v5h-4.1v6.8c0 1.8.8 2.4 2.4 2.4H31v5a24 24 0 0 1-3.3.3c-5 0-7.2-2-7.2-6.7v-7.8h-2.6v-5h2.6Z" />
      <path fillRule="evenodd" d="M41.8 6.1c6.3 0 10.4 4 10.4 10s-4.1 10.1-10.4 10.1-10.4-4-10.4-10.1 4.1-10 10.4-10Zm0 5.2c-2.5 0-3.9 1.9-3.9 4.8s1.4 4.9 3.9 4.9 3.9-2 3.9-4.9-1.4-4.8-3.9-4.8Z" />
      <path d="M53.5 6.6h6.2v3.6c.9-2.7 2.7-4 5.8-4v6.4h-1.4c-2.8 0-4.2 1.4-4.2 4.8v8.3h-6.4Z" />
      <path d="M66.3 6.6h6.9l3.7 12.3 3.5-12.3H87L79.3 27c-1.7 4.5-4.1 6.1-8.5 6.1H68V28h2c1.8 0 2.8-.6 3.3-2.4Z" />
      <path fillRule="evenodd" d="M100.8 0h6.5v25.7H101v-2.4c-1.1 1.9-3.2 2.9-5.7 2.9-5.1 0-8.7-4.1-8.7-10.1s3.6-10 8.6-10c2.6 0 4.7 1 5.6 2.7Zm-3.7 11.4c-2.5 0-4 1.9-4 4.7 0 2.9 1.5 4.8 4 4.8 2.4 0 4-1.9 4-4.8 0-2.8-1.6-4.7-4-4.7Z" />
      <path d="M109.4 6.6h6.4v10.5c0 2.4 1 3.7 3 3.7s3.2-1.5 3.2-4.2v-10h6.4v19.1h-6.2v-2.5c-1.1 1.9-3.2 3-5.9 3-4.5 0-6.9-2.8-6.9-7.9Z" />
      <path d="M130.6 6.6h6.2v2.5c1-1.8 3.1-3 5.7-3 2.8 0 4.7 1.2 5.7 3.4 1.3-2 3.3-3.4 6.3-3.4 4.3 0 6.8 2.7 6.8 7.5v12.1h-6.4V15.2c0-2.4-.8-3.6-2.7-3.6s-3 1.3-3 3.9v10.2h-6.4V15.2c0-2.4-.9-3.6-2.8-3.6-1.8 0-3 1.3-3 3.9v10.2h-6.4Z" />
      <path fillRule="evenodd" d="M163.4 6.6h6.2V9c1.1-1.9 3.2-2.9 5.8-2.9 5.1 0 8.7 4.1 8.7 10s-3.6 10.1-8.6 10.1c-2.6 0-4.6-1-5.7-2.7v9.6h-6.4Zm10.1 4.8c-2.4 0-4 1.9-4 4.7 0 2.9 1.6 4.8 4 4.8s4-1.9 4-4.8c0-2.8-1.6-4.7-4-4.7Z" />
    </svg>
  )
}

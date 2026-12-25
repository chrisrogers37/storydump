import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

/** A page's H1 in the display face, with an optional control beside it and an
 *  optional line under both. */
export function PageHeader({
  title,
  action,
  description,
  size = "md",
  align = "start",
}: {
  title: React.ReactNode
  action?: React.ReactNode
  description?: React.ReactNode
  size?: "md" | "lg"
  align?: "start" | "center"
}) {
  const heading = <h1 className={cn("page-title", size === "lg" ? "text-4xl" : "text-3xl")}>{title}</h1>
  return (
    <div className={cn(align === "center" && "text-center")}>
      {action ? <div className="flex items-center justify-between gap-3">{heading}{action}</div> : heading}
      {description && (
        <p className={cn("text-muted-foreground", size === "lg" ? "mt-3" : "mt-2 text-sm")}>
          {description}
        </p>
      )}
    </div>
  )
}

/** A md PageHeader's placeholder, the same height as the header it stands in
 *  for (a 36px title, the 8px gap, a 20px line), so the page doesn't shift. */
export function PageHeaderSkeleton({
  titleWidth,
  descriptionWidth,
}: {
  titleWidth: string
  descriptionWidth: string
}) {
  return (
    <div>
      <Skeleton className={cn("h-9", titleWidth)} />
      <Skeleton className={cn("mt-2 h-5", descriptionWidth)} />
    </div>
  )
}

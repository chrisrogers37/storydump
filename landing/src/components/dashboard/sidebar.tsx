"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  CalendarDays,
  ImageIcon,
  LayoutDashboard,
  ListChecks,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { leaveLibrary } from "./media/library-history";
import { Wordmark } from "@/design/brand";

/**
 * One sidebar entry: a destination, or a label for a screen that is not
 * reachable from here, with a note saying where it is. A label is never a
 * link or a disabled control: a nav item is a promise that a destination
 * exists, and a label makes none.
 */
export type SidebarItem =
  | { label: string; icon: LucideIcon; href: string }
  | { label: string; icon: LucideIcon; note: string };

const navItems = [
  { href: "/dashboard", label: "Overview", icon: LayoutDashboard },
  { href: "/dashboard/queue", label: "Queue", icon: ListChecks },
  { href: "/dashboard/media", label: "Library", icon: ImageIcon },
  { href: "/dashboard/media/calendar", label: "Calendar", icon: CalendarDays },
  { href: "/dashboard/settings", label: "Settings", icon: Settings },
];

/**
 * No Setup Wizard entry: there is no setup screen for it to point at, and a
 * nav item is a promise that a destination exists. An entry comes with the
 * screen it names.
 *
 * THE SAME RULE, APPLIED AGAIN. `/dashboard/analytics` renders one card
 * reading "Coming soon … planned", so it has no entry here: a destination
 * that exists only to say it does not is the same broken promise with a
 * softer landing.
 *
 * THE PAGE STAYS. Deleting it would turn a URL that answers 200 into a 404
 * for anyone holding the link, which is a behaviour change of its own. It
 * joins this list with the screen it names, or it is deleted separately.
 */
export function Sidebar({
  mobile,
  inert,
  items = navItems,
  home = "/dashboard",
}: {
  mobile?: boolean;
  inert?: boolean;
  /** The entries, in order: the dashboard's own unless a caller has others. */
  items?: SidebarItem[];
  /** Where the name links to, and the one entry matched exactly rather than by prefix. */
  home?: string;
}) {
  const pathname = usePathname();
  const current = activeHref(pathname, items, home);

  return (
    <aside
      inert={inert}
      className={cn(
        mobile ? "w-56 bg-card" : "hidden w-56 shrink-0 overflow-y-auto border-r bg-card lg:block",
        inert && "opacity-50"
      )}
    >
      <div className="flex h-16 items-center px-6">
        <Link href={home} onNavigate={leaveLibrary(home)} className="text-xl">
          <Wordmark markClassName="size-6" />
        </Link>
      </div>
      <nav aria-label="Dashboard" className="space-y-1 px-3 py-5">
        {items.map((item) => {
          if (!("href" in item)) {
            return (
              <div
                key={item.label}
                className="flex items-start gap-3 px-3 py-2 text-sm font-medium text-muted-foreground"
              >
                <item.icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                <span>
                  {item.label}
                  <span className="block text-xs font-normal">{item.note}</span>
                </span>
              </div>
            );
          }

          const active = item.href === current;

          return (
            <Link
              key={item.href}
              href={item.href}
              onNavigate={leaveLibrary(item.href)}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex items-center gap-3 rounded-xl px-4 py-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring",
                active
                  ? "bg-primary font-semibold text-primary-foreground [&_svg]:text-tap"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              )}
            >
              <item.icon className="size-[18px]" aria-hidden />
              {item.label}
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}

/** Sits outside the scrolling page so it never covers the last control. */
export function MobileNavigation() {
  const current = activeHref(usePathname());
  return (
    <nav aria-label="Dashboard" className="grid shrink-0 grid-cols-5 border-t bg-card pb-[env(safe-area-inset-bottom)] lg:hidden">
      {navItems.map(({ href, icon: Icon, label }) => (
        <Link
          key={href}
          href={href}
          onNavigate={leaveLibrary(href)}
          aria-current={current === href ? "page" : undefined}
          className={cn(
            "relative flex min-h-16 flex-col items-center justify-center gap-1 text-[11px] font-medium text-muted-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
            current === href && "font-semibold text-foreground before:absolute before:inset-x-1/4 before:top-0 before:h-[3px] before:rounded-b-full before:bg-tap",
          )}
        >
          <Icon className={cn("size-5", current === href && "text-tap-ink")} aria-hidden />
          {label}
        </Link>
      ))}
    </nav>
  );
}

/**
 * The nav item for a path: the longest href it sits under, so the Calendar
 * (/dashboard/media/calendar) is not also Library, and home
 * (/dashboard, unless the caller has its own) only on its own page. A label
 * is never the current page.
 */
export function activeHref(
  pathname: string,
  items: SidebarItem[] = navItems,
  home = "/dashboard",
): string | undefined {
  return items
    .flatMap((item) => ("href" in item ? [item.href] : []))
    .map(href => ({ href, path: href.split("?")[0] }))
    .filter(({ href, path }) => pathname === path || (href !== home && pathname.startsWith(path + "/")))
    .sort((a, b) => b.path.length - a.path.length)[0]?.href;
}

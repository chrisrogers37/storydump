import {
  CalendarDays,
  ImageIcon,
  LayoutDashboard,
  ListChecks,
  Settings,
} from "lucide-react";
import { demoFor, type CreatorExample } from "@/lib/demo/creator-examples";
import type { SidebarItem } from "@/components/dashboard/sidebar";

/** The sample workspace's home, and the one entry its sidebar matches exactly. */
export const DEMO_HOME = "/demo";

export const DEMO_QUEUE = `${DEMO_HOME}/queue`;

export const DEMO_CALENDAR = `${DEMO_HOME}/calendar`;

const ELSEWHERE = "In your workspace";

/**
 * The dashboard's navigation, in its order, for the three screens the sample
 * has; Library and Settings stay visible as labels, so the visitor sees the
 * whole product without a link that goes nowhere.
 */
export const DEMO_NAV: SidebarItem[] = [
  { href: DEMO_HOME, label: "Overview", icon: LayoutDashboard },
  { href: DEMO_QUEUE, label: "Queue", icon: ListChecks },
  { label: "Library", icon: ImageIcon, note: ELSEWHERE },
  { href: DEMO_CALENDAR, label: "Calendar", icon: CalendarDays },
  { label: "Settings", icon: Settings, note: ELSEWHERE },
];

/** Keep the chosen photo when a visitor opens any sample link in a fresh tab. */
export function demoNavigation(photo: CreatorExample | null) {
  if (!photo) return { home: DEMO_HOME, items: DEMO_NAV };
  return {
    home: demoFor(photo, DEMO_HOME),
    items: DEMO_NAV.map(item => "href" in item ? { ...item, href: demoFor(photo, item.href) } : item),
  };
}

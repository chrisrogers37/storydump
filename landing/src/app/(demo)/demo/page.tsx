import type { Viewport } from "next";
import { DemoOverview } from "@/components/demo/demo-overview";
import { examples } from "@/lib/demo/creator-examples";

/** A phone browser's own bar continues the wall. */
export const viewport: Viewport = { themeColor: examples[0].wall };

export default function DemoOverviewPage() {
  return <DemoOverview />;
}

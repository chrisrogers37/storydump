import type { Viewport } from "next";
import { DemoQueue } from "@/components/demo/demo-queue";
import { examples } from "@/lib/demo/creator-examples";

/** A phone browser's own bar continues the wall. */
export const viewport: Viewport = { themeColor: examples[0].wall };

export default function DemoQueuePage() {
  return <DemoQueue />;
}

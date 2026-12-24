"use client";

import Link from "next/link";
import { RotateCcw } from "lucide-react";
import { NavDrawer } from "@/components/dashboard/nav-drawer";
import { DemoCta } from "@/components/demo/demo-cta";
import type { demoNavigation } from "@/components/demo/nav";
import { Button } from "@/components/ui/button";
import { wallOf } from "@/design/wall";
import type { CreatorExample } from "@/lib/demo/creator-examples";
import { cn } from "@/lib/utils";

/** Persistent even while the browser is building a new sample. */
export function DemoHeader({ onReset, navigation, ready, wall }: {
  ready: boolean;
  onReset: () => void;
  navigation: ReturnType<typeof demoNavigation>;
  /** The photo whose wall the page begins with: this header is its top. */
  wall?: CreatorExample;
}) {
  return (
    <header
      className={cn(
        "flex max-h-[40dvh] shrink-0 flex-wrap items-center justify-between gap-x-4 overflow-y-auto px-4 lg:px-6 motion-reduce:[&_button]:transition-none",
        // The first icon of each row stands over the page's text, its button around it.
        wall ? "surface-wall pl-1 lg:pl-6 [&_button]:min-h-11 [&_button]:min-w-11" : "gap-y-2 border-b bg-background py-2",
      )}
      style={wall && wallOf(wall)}
    >
      <div className="flex w-full items-center gap-2 on-wall:gap-0 sm:w-auto">
        <NavDrawer {...navigation} disabled={!ready} />
        <p className="text-sm on-wall:leading-tight">
          <strong className="block font-semibold">Sample workspace</strong>
          <span className="block text-balance text-muted-foreground on-wall:text-xs">No account needed. Nothing posts.</span>
        </p>
        <Link
          href="/"
          prefetch={false}
          className="ml-auto shrink-0 text-sm underline underline-offset-4 on-wall:py-3 sm:ml-3"
        >
          Exit sample
        </Link>
      </div>
      <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:gap-4">
        <Button type="button" size="sm" variant="ghost" disabled={!ready} onClick={onReset}>
          <RotateCcw aria-hidden />
          <span>Reset<span className="max-[360px]:sr-only"> sample</span></span>
        </Button>
        <DemoCta />
      </div>
    </header>
  );
}

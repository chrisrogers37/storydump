"use client";

import Link from "next/link";
import { RotateCcw } from "lucide-react";
import { NavDrawer } from "@/components/dashboard/nav-drawer";
import { DemoCta } from "@/components/demo/demo-cta";
import type { demoNavigation } from "@/components/demo/nav";
import { Button } from "@/components/ui/button";

/** Persistent even while the browser is building a new sample. */
export function DemoHeader({ onReset, navigation, ready }: {
  ready: boolean;
  onReset: () => void;
  navigation: ReturnType<typeof demoNavigation>;
}) {
  return (
    <header className="flex max-h-[40dvh] shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 overflow-y-auto border-b bg-background px-4 py-2 lg:px-6 motion-reduce:[&_button]:transition-none">
      <div className="flex w-full items-center gap-2 sm:w-auto">
        <NavDrawer {...navigation} disabled={!ready} />
        <p className="text-sm">
          <strong className="block font-semibold">Sample workspace</strong>
          <span className="block text-balance text-muted-foreground">No account needed. Nothing posts.</span>
        </p>
        <Link
          href="/"
          prefetch={false}
          className="ml-auto shrink-0 text-sm underline underline-offset-4 sm:ml-3"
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

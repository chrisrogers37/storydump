"use client";

import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DemoCta } from "@/components/demo/demo-cta";
import { useDemo } from "@/components/demo/demo-provider";
import { endPanelDue } from "@/lib/demo/state";

/** A non-modal close beside the scrolling main so it cannot cover a focused row. */
export function DemoEndPanel() {
  const { state, dismiss } = useDemo();
  if (!endPanelDue(state)) return null;

  return (
    <section
      role="status"
      aria-label="Sample workspace"
      className="relative flex max-h-[35dvh] shrink-0 flex-wrap items-center justify-between gap-3 overflow-y-auto border-t bg-card p-4 pr-12 sm:pl-6"
    >
      <div>
        <p className="font-medium">You tried the sample decisions.</p>
        <p className="text-sm text-muted-foreground">
          We’re inviting people in small batches as spots open.
          Got a link to join? Open it to sign in.
        </p>
      </div>
      <DemoCta />
      <Button
        variant="ghost"
        size="icon"
        aria-label="Close sample invitation"
        className="absolute right-2 top-2"
        onClick={() => {
          dismiss();
          document.querySelector("main")?.focus({ preventScroll: true });
        }}
      >
        <X aria-hidden />
      </Button>
    </section>
  );
}

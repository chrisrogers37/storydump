"use client";

import { useState, type ReactNode } from "react";
import { Sidebar } from "@/components/dashboard/sidebar";
import { DemoEndPanel } from "@/components/demo/demo-end-panel";
import { DemoHeader } from "@/components/demo/demo-header";
import { DemoProvider, useVisitPhoto } from "@/components/demo/demo-provider";
import { demoNavigation } from "@/components/demo/nav";

/**
 * Keep the navigation and banner in the prerendered page. Reset remounts
 * only the in-memory sample, without changing the URL or reloading the site.
 */
export function DemoShell({ children }: { children: ReactNode }) {
  const [visit, setVisit] = useState(0);
  const photo = useVisitPhoto();
  const navigation = demoNavigation(photo);
  return (
    <div className="flex h-dvh bg-background">
      <Sidebar {...navigation} />
      <div className="flex flex-1 flex-col overflow-hidden">
        <DemoHeader navigation={navigation} onReset={() => setVisit((n) => n + 1)} />
        <DemoProvider photo={photo} key={visit}>
          <main tabIndex={-1} className="relative flex-1 overflow-y-auto p-4 sm:p-6">
            {children}
          </main>
          <DemoEndPanel />
        </DemoProvider>
      </div>
    </div>
  );
}

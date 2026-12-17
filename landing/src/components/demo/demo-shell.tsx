"use client";

import { useState, useSyncExternalStore, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { exampleById, type CreatorExample } from "@/lib/demo/creator-examples";
import { Sidebar } from "@/components/dashboard/sidebar";
import { DemoEndPanel } from "@/components/demo/demo-end-panel";
import { DemoHeader } from "@/components/demo/demo-header";
import { DemoProvider } from "@/components/demo/demo-provider";
import { demoNavigation } from "@/components/demo/nav";

const never = () => () => {};

export function DemoShell({ children }: { children: ReactNode }) {
  const inBrowser = useSyncExternalStore(never, () => true, () => false);
  return inBrowser ? <DemoVisit>{children}</DemoVisit> : <DemoFrame photo={null} />;
}

function DemoVisit({ children }: { children: ReactNode }) {
  // On a client transition the router knows the new query before the address bar does.
  // Hold the initial photo for this visit even as the Calendar changes the query.
  const params = useSearchParams();
  const [photo] = useState(() => exampleById(params.get("example")));
  return <DemoFrame photo={photo}>{children}</DemoFrame>;
}

/**
 * Keep the navigation and banner in the prerendered page. Reset remounts
 * only the in-memory sample, without changing the URL or reloading the site.
 */
function DemoFrame({ photo, children }: { photo: CreatorExample | null; children?: ReactNode }) {
  const [visit, setVisit] = useState(0);
  const navigation = demoNavigation(photo);
  return (
    <div className="flex h-dvh bg-background">
      {/* The static links don't know which photo to carry until the router is ready. */}
      <Sidebar {...navigation} inert={photo === null} />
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

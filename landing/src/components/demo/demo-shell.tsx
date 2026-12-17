"use client";

import { Suspense, useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { exampleById, type CreatorExample } from "@/lib/demo/creator-examples";
import { Sidebar } from "@/components/dashboard/sidebar";
import { DemoEndPanel } from "@/components/demo/demo-end-panel";
import { DemoHeader } from "@/components/demo/demo-header";
import { DemoProvider } from "@/components/demo/demo-provider";
import { demoNavigation } from "@/components/demo/nav";

// The router knows the incoming query before the address bar changes. Read it
// once per visit, without replacing the header that a visitor may already be using.
function InitialPhoto({ onReady }: { onReady: (photo: CreatorExample) => void }) {
  const id = useSearchParams().get("example");
  useEffect(() => onReady(exampleById(id)), [id, onReady]);
  return null;
}

export function DemoShell({ children }: { children: ReactNode }) {
  const [photo, setPhoto] = useState<CreatorExample | null>(null);
  const [visit, setVisit] = useState(0);
  const navigation = demoNavigation(photo);
  return (
    <div className="flex h-dvh bg-background">
      {photo === null && (
        <Suspense fallback={null}>
          <InitialPhoto onReady={setPhoto} />
        </Suspense>
      )}
      {/* The static links don't know which photo to carry until the router is ready. */}
      <Sidebar {...navigation} inert={photo === null} />
      <div className="flex flex-1 flex-col overflow-hidden">
        <DemoHeader
          navigation={navigation}
          ready={photo !== null}
          onReset={() => setVisit((n) => n + 1)}
        />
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

"use client";

import { Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { exampleAfter, exampleById, examples, type CreatorExample } from "@/lib/demo/creator-examples";
import { Sidebar } from "@/components/dashboard/sidebar";
import { DemoEndPanel } from "@/components/demo/demo-end-panel";
import { DemoHeader } from "@/components/demo/demo-header";
import { DemoProvider } from "@/components/demo/demo-provider";
import { DEMO_CALENDAR, demoNavigation } from "@/components/demo/nav";

// The router knows the incoming query before the address bar changes. Read it
// once per visit, without replacing the header that a visitor may already be using.
function InitialPhoto({ onReady }: { onReady: (photo: CreatorExample) => void }) {
  const id = useSearchParams().get("example");
  useEffect(() => onReady(exampleById(id)), [id, onReady]);
  return null;
}

export function DemoShell({ children }: { children: ReactNode }) {
  // The photo the visit opened with, and how often "Review again" has moved on
  // from it. The whole sample follows: wall, header, links and the example.
  const [opened, setOpened] = useState<CreatorExample | null>(null);
  const [turns, setTurns] = useState(0);
  const photo = opened && exampleAfter(opened, turns);
  const nextPhoto = useCallback(() => setTurns((n) => n + 1), []);
  const [visit, setVisit] = useState(0);
  const navigation = demoNavigation(photo);
  // The Overview and the Queue begin with the guided example, on its photo's
  // wall. Until the query is read that is the homepage's photo.
  const wall = usePathname() === DEMO_CALENDAR ? undefined : (photo ?? examples[0]);
  return (
    <div className="flex h-dvh bg-background">
      {/* A phone browser's own bar continues the wall. */}
      {wall && <meta name="theme-color" content={wall.wall} />}
      {photo === null && (
        <Suspense fallback={null}>
          <InitialPhoto onReady={setOpened} />
        </Suspense>
      )}
      {/* The static links don't know which photo to carry until the router is ready. */}
      <Sidebar {...navigation} inert={photo === null} />
      <div className="flex flex-1 flex-col overflow-hidden">
        <DemoHeader
          navigation={navigation}
          ready={photo !== null}
          onReset={() => {
            setVisit((n) => n + 1);
            setTurns(0);
          }}
          wall={wall}
        />
        <DemoProvider photo={photo} wall={wall} onNextPhoto={nextPhoto} key={visit}>
          <main tabIndex={-1} className="relative flex-1 overflow-y-auto p-4 sm:p-6">
            {children}
          </main>
          <DemoEndPanel />
        </DemoProvider>
      </div>
    </div>
  );
}

"use client";

import { createContext, useCallback, useContext, useRef, useState, type ReactNode, type RefCallback } from "react";
import { PortalScope } from "@/components/ui/portal-scope";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { RESOLVED_IN } from "@/lib/conditions";

const Selection = createContext<{
  tab: string;
  select: (tab: string) => void;
  openSchedule: () => void;
  scheduleHeading: RefCallback<HTMLDivElement>;
} | null>(null);

export function SettingsTabSelection({ initialTab, children }: { initialTab: string; children: ReactNode }) {
  const [tab, select] = useState(initialTab);
  const [scheduleRequest, requestSchedule] = useState(0);
  const handledRequest = useRef(0);

  function openSchedule() {
    select("general");
    requestSchedule((previous) => previous + 1);
  }

  // A previously inactive tab can mount its panel after the selection commits.
  // Attach the request to the heading so it also works for that mount.
  const scheduleHeading = useCallback<RefCallback<HTMLDivElement>>((heading) => {
    if (!heading || tab !== "general" || handledRequest.current === scheduleRequest) return;
    const frame = window.requestAnimationFrame(() => {
      if (!heading.isConnected) return;
      handledRequest.current = scheduleRequest;
      heading.focus({ preventScroll: true });
      heading.scrollIntoView?.({ block: "start" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [tab, scheduleRequest]);

  return (
    <Selection.Provider value={{ tab, select, openSchedule, scheduleHeading }}>
      <div className="space-y-6">{children}</div>
    </Selection.Provider>
  );
}

export function SettingsTabs({ children }: { children: ReactNode }) {
  const selection = useContext(Selection);
  return <Tabs value={selection?.tab ?? "general"} onValueChange={selection?.select}>{children}</Tabs>;
}

/** Keeps the Settings page and its schedule draft mounted when opening General from here. */
export function useCheckSchedule() {
  const selection = useContext(Selection);
  return (href: string) => {
    if (!selection || href !== RESOLVED_IN.schedule.href) return false;
    selection.openSchedule();
    return true;
  };
}

export function useScheduleHeading() {
  return useContext(Selection)?.scheduleHeading;
}

/** Keep the current workspace's General editors mounted after first entry.
 * Hidden panels and their portals stay outside the interactive surface. */
export function GeneralSettingsPanel({ children }: { children: ReactNode }) {
  const active = useContext(Selection)?.tab === "general";
  const portal = useContext(PortalScope);
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return (
    <TabsContent value="general" forceMount hidden={!active} inert={!active}>
      <PortalScope.Provider value={portal ? { ...portal, held: portal.held || !active } : null}>
        {visited && children}
      </PortalScope.Provider>
    </TabsContent>
  );
}

"use client";

import { createContext, useCallback, useContext, useRef, useState, type ReactNode, type RefCallback } from "react";
import { PortalScope } from "@/components/ui/portal-scope";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { RESOLVED_IN } from "@/lib/conditions";
import { useMixDeparture } from "./mix-departure";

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
  const request = useMixDeparture();
  const tabs = useRef<HTMLDivElement>(null);

  function changeTab(next: string) {
    if (!selection || selection.tab === next) return;
    if (selection.tab !== "general" || !request) {
      selection.select(next);
      return;
    }
    request({
      keep: true,
      trigger: document.activeElement instanceof HTMLElement ? document.activeElement : null,
      continue: () => selection.select(next),
      focusOnContinue: () => tabs.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]') ?? null,
    });
  }

  return <Tabs ref={tabs} activationMode="manual" value={selection?.tab ?? "general"} onValueChange={changeTab}>{children}</Tabs>;
}

/** Keeps the Settings page and its schedule draft mounted when opening General from here. */
export function useCheckSchedule() {
  const selection = useContext(Selection);
  return selection ? { href: RESOLVED_IN.schedule.href, open: selection.openSchedule } : undefined;
}

export function useScheduleHeading() {
  return useContext(Selection)?.scheduleHeading;
}

export function GeneralSettingsPanel({ children }: { children: ReactNode }) {
  return <VisitedSettingsPanel value="general">{children}</VisitedSettingsPanel>;
}

export function IntegrationsSettingsPanel({ children }: { children: ReactNode }) {
  return <VisitedSettingsPanel value="integrations">{children}</VisitedSettingsPanel>;
}

/** Keep mounted editor and handoff state across tabs, with hidden portals held. */
function VisitedSettingsPanel({ value, children }: { value: "general" | "integrations"; children: ReactNode }) {
  const active = useContext(Selection)?.tab === value;
  const portal = useContext(PortalScope);
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return (
    <TabsContent value={value} forceMount hidden={!active} inert={!active}>
      <PortalScope.Provider value={portal ? { ...portal, held: portal.held || !active } : null}>
        {visited && children}
      </PortalScope.Provider>
    </TabsContent>
  );
}

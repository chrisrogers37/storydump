"use client";

import { createContext, useCallback, useContext, useLayoutEffect, useRef, useState, type ReactNode, type RefCallback } from "react";
import { useSearchParams } from "next/navigation";
import { PortalScope } from "@/components/ui/portal-scope";
import { Building2, Cable, KeyRound, Send, UsersRound, type LucideIcon } from "lucide-react";
import { SETTINGS_SECTIONS, settingsSection, type SettingsSection } from "@/lib/settings-sections";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { RESOLVED_IN } from "@/lib/conditions";
import { useMixDeparture } from "./mix-departure";
import { useSettingsResumeCheck } from "./editor-read-state";

const Selection = createContext<{
  tab: string;
  select: (tab: string) => void;
  openSchedule: () => void;
  scheduleHeading: RefCallback<HTMLDivElement>;
} | null>(null);

function settingsUrl() {
  if (window.location.pathname !== "/dashboard/settings") return null;
  const url = new URL(window.location.href);
  return [...url.searchParams.keys()].some(key => key !== "tab") ? null : url;
}

export function SettingsTabSelection({ initialTab, children }: { initialTab: string; children: ReactNode }) {
  const [tab, setTab] = useState(initialTab);

  // Change the in-page view without remounting editors. Leave special URLs
  // (especially provider receipts) under the server route's control.
  function select(next: string) {
    setTab(next);
    const url = settingsUrl();
    if (!url) return;
    url.searchParams.set("tab", next);
    url.hash = "";
    if (url.href !== window.location.href) window.history.pushState(null, "", url);
  }

  // Next can restore a cached page after popstate or reuse this one when
  // the primary Settings link clears the query. Read the actual address.
  const search = useSearchParams()?.toString();
  const isResuming = useSettingsResumeCheck();
  useLayoutEffect(() => {
    function restore() {
      const url = settingsUrl();
      if (!url) return;
      const tabs = url.searchParams.getAll("tab");
      setTab(settingsSection(tabs.length === 1 ? tabs[0] : null));
    }
    // Clearing an expired receipt deliberately returns to the mounted
    // editor. Its active tab receives focus once the replacement read lands.
    if (search || !isResuming?.()) restore();
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, [search, isResuming]);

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
      <div className="mx-auto max-w-5xl space-y-4 sm:space-y-5">{children}</div>
    </Selection.Provider>
  );
}

const icons: Record<SettingsSection, LucideIcon> = {
  general: Send, connections: Cable, team: UsersRound, workspace: Building2, tokens: KeyRound,
};

export function SettingsNavigation() {
  return (
    <TabsList aria-label="Settings" variant="line" className="w-full justify-between gap-1 rounded-none border-b border-line-strong p-0 group-data-[orientation=horizontal]/tabs:h-auto sm:justify-start sm:gap-7">
      {Object.entries(SETTINGS_SECTIONS).map(([value, label]) => {
        const Icon = icons[value as SettingsSection];
        return (
          <TabsTrigger
            key={value}
            value={value}
            className="h-auto min-w-9 flex-none flex-col gap-1.5 rounded-none px-0 py-3 text-[clamp(0.625rem,2.95vw,0.8125rem)] text-muted-foreground data-[state=active]:font-semibold group-data-[orientation=horizontal]/tabs:after:-bottom-px after:bg-tap sm:flex-row sm:gap-2 sm:text-sm"
          >
            <Icon aria-hidden className="size-[17px]" />
            {label}
          </TabsTrigger>
        );
      })}
    </TabsList>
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

  return (
    <Tabs
      ref={tabs}
      activationMode="manual"
      value={selection?.tab ?? "general"}
      onValueChange={changeTab}
      className="min-w-0 gap-5 sm:gap-6 [&_[data-slot=card]]:rounded-2xl [&_[data-slot=card]]:shadow-none max-sm:[&_[data-slot=card]]:py-4 max-sm:[&_[data-slot=card-header]]:px-4 max-sm:[&_[data-slot=card-content]]:px-4"
    >
      {children}
    </Tabs>
  );
}

/** Keeps the Settings page and its schedule draft mounted when opening Publishing from here. */
export function useCheckSchedule() {
  const selection = useContext(Selection);
  return selection ? { href: RESOLVED_IN.schedule.href, open: selection.openSchedule } : undefined;
}

export function useScheduleHeading() {
  return useContext(Selection)?.scheduleHeading;
}

/** Keep mounted editor and handoff state across tabs, with hidden portals held. */
export function VisitedSettingsPanel({ value, children }: { value: SettingsSection; children: ReactNode }) {
  const active = useContext(Selection)?.tab === value;
  const portal = useContext(PortalScope);
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return (
    <TabsContent value={value} className="min-w-0 space-y-5" forceMount hidden={!active} inert={!active}>
      <PortalScope.Provider value={portal ? { ...portal, held: portal.held || !active } : null}>
        {visited && children}
      </PortalScope.Provider>
    </TabsContent>
  );
}

import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { SettingsNavigation, SettingsTabs, SettingsTabSelection } from "@/components/dashboard/settings/settings-tabs";
import SettingsLoading from "./loading";

describe("the settings loading skeleton matches what the page renders", () => {
  const nav = renderToStaticMarkup(
    <SettingsTabSelection initialTab="general"><SettingsTabs><SettingsNavigation /></SettingsTabs></SettingsTabSelection>,
  );
  it("reserves one place for each rendered tab", () => {
    const loading = renderToStaticMarkup(<SettingsLoading />).split('data-slot="card"')[0];
    const count = nav.match(/role="tab"/g)?.length;
    expect(count).toBe(5);
    expect(loading.match(/data-slot="skeleton"/g)).toHaveLength(count!);
  });
  it("includes tokens and keeps the settings tasks in predictable order", () => {
    expect(nav).toMatch(/Publishing.*Connections.*Team.*Workspace.*API tokens/);
  });
});

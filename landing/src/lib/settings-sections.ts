/** Existing bookmarks and OAuth returns still name the individual providers. */
export const SETTINGS_SECTIONS = {
  general: "Publishing",
  connections: "Connections",
  team: "Team",
  workspace: "Workspace",
  tokens: "API tokens",
} as const;

export type SettingsSection = keyof typeof SETTINGS_SECTIONS;

export function settingsSection(tab: string | null): SettingsSection {
  if (tab === "accounts" || tab === "integrations") return "connections";
  return tab && Object.hasOwn(SETTINGS_SECTIONS, tab) ? tab as SettingsSection : "general";
}

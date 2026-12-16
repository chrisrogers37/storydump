import { APPROVALS_ID, POSTING_MIX_ID } from "./fragment-scroll";
import { isUuid } from "./session";
import { PROVIDER_SETTINGS, type ConnectionProvider } from "./provider-settings";
import { SETTINGS_SECTIONS } from "./settings-sections";

export const SETTINGS_TABS = {
  ...SETTINGS_SECTIONS,
  accounts: SETTINGS_SECTIONS.connections,
  integrations: SETTINGS_SECTIONS.connections,
} as const;

type SettingsTab = keyof typeof SETTINGS_TABS;

const SETTINGS_TASKS = {
  schedule: { tab: "general", heading: "Posting schedule", id: "posting-schedule" },
  mix: { tab: "general", heading: "Posting mix", id: POSTING_MIX_ID },
  repost: { tab: "general", heading: "Repost cadence", id: "repost-cadence" },
  controls: { tab: "general", heading: "Posting controls", id: "posting-controls", hint: "Posting controls" },
  approvals: { tab: "general", heading: "Approvals", id: APPROVALS_ID },
  team: { tab: "general", section: "team", heading: "Members", id: "members" },
  invite: { tab: "general", section: "team", heading: "Invite a teammate", id: "invite-member", hint: "Members", adminOnly: true },
  workspace: { tab: "general", section: "workspace", heading: "Workspace", id: "workspace" },
  ...PROVIDER_SETTINGS,
  "telegram-me": { tab: "integrations", heading: "Your Telegram connection", id: "telegram-me", hint: "Telegram", personal: true },
  "telegram-groups": { tab: "integrations", heading: "Workspace Telegram groups", id: "telegram-groups", hint: "Telegram" },
  "personal-tokens": { tab: "tokens", heading: "Personal API tokens", id: "personal-tokens", personal: true },
  "service-tokens": { tab: "tokens", heading: "Workspace service tokens", id: "service-tokens", adminOnly: true },
} satisfies Record<string, SettingsTask>;

export type SettingsTask = {
  tab: SettingsTab;
  section?: SettingsTab;
  heading: string;
  id: string;
  hint?: string;
  adminOnly?: boolean;
  personal?: boolean;
};

export type SettingsSearch = {
  task?: string | string[];
  tab?: string | string[];
  connected?: string | string[];
  connection?: string | string[];
};

type SettingsDestination =
  | { kind: "legacy"; tab: SettingsTab; provider: { kind: "none" } | { kind: "result"; id: string } }
  | { kind: "passive"; task: SettingsTask | null; issue: "task" | null }
  | { kind: "inspection"; provider: ConnectionProvider | null; fromReturn: boolean };

function knownKey<T extends object>(table: T, value: unknown): value is keyof T {
  return typeof value === "string" && Object.hasOwn(table, value);
}

/** A provider marker can select a view. Only the final Settings URL can read a receipt. */
export function resolveSettingsDestination(search: SettingsSearch): SettingsDestination {
  const { task, tab, connected, connection } = search;
  if (connected !== undefined || connection !== undefined) {
    if (tab === "accounts" && isUuid(connection) &&
        Object.entries(search).every(([key, value]) => value === undefined || key === "tab" || key === "connection")) {
      return { kind: "legacy", tab, provider: { kind: "result", id: connection } };
    }
    const flags = Array.isArray(connected) ? connected : [connected];
    const drive = flags.includes("gdrive");
    const instagram = connection !== undefined || flags.includes("instagram");
    const provider = drive === instagram ? null : drive ? "drive" : "instagram";
    return { kind: "inspection", provider, fromReturn: true };
  }

  const legacyTab = knownKey(SETTINGS_TABS, tab) ? tab : null;
  if (task !== undefined) {
    const destination = knownKey(SETTINGS_TASKS, task) ? SETTINGS_TASKS[task] : null;
    if (!destination || (tab !== undefined && destination.tab !== legacyTab)) {
      return { kind: "passive", task: null, issue: "task" };
    }
    if (task === "instagram" || task === "drive") {
      return { kind: "inspection", provider: task, fromReturn: false };
    }
    return { kind: "passive", task: destination, issue: null };
  }

  return { kind: "legacy", tab: legacyTab ?? "general", provider: { kind: "none" } };
}

import { APPROVALS_ID, POSTING_MIX_ID } from "./fragment-scroll";
import { isUuid } from "./session";

export const SETTINGS_TABS = {
  general: "General",
  accounts: "Accounts",
  integrations: "Integrations",
  tokens: "API tokens",
} as const;

type SettingsTab = keyof typeof SETTINGS_TABS;

const SETTINGS_TASKS = {
  schedule: { tab: "general", heading: "Posting schedule", id: "posting-schedule" },
  mix: { tab: "general", heading: "Posting mix", id: POSTING_MIX_ID },
  repost: { tab: "general", heading: "Repost cadence", id: "repost-cadence" },
  controls: { tab: "general", heading: "Posting controls", id: "posting-controls", hint: "Toggles" },
  approvals: { tab: "general", heading: "Approvals", id: APPROVALS_ID },
  team: { tab: "general", heading: "Members", id: "members" },
  invite: { tab: "general", heading: "Invite a teammate", id: "invite-member", hint: "Members", adminOnly: true },
  workspace: { tab: "general", heading: "Workspace", id: "workspace" },
  instagram: { tab: "accounts", heading: "Instagram accounts", id: "instagram" },
  drive: { tab: "integrations", heading: "Google Drive", id: "google-drive" },
  "telegram-me": { tab: "integrations", heading: "Your Telegram connection", id: "telegram-me", hint: "Telegram", personal: true },
  "telegram-groups": { tab: "integrations", heading: "Workspace Telegram groups", id: "telegram-groups", hint: "Telegram" },
  "personal-tokens": { tab: "tokens", heading: "Personal API tokens", id: "personal-tokens", personal: true },
  "service-tokens": { tab: "tokens", heading: "Workspace service tokens", id: "service-tokens", adminOnly: true },
} satisfies Record<string, SettingsTask>;

export type SettingsTask = {
  tab: SettingsTab;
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

type ProviderReturn =
  | { kind: "none" | "drive" | "instagram" | "invalid" }
  | { kind: "result"; id: string };

type SettingsDestination =
  | { kind: "legacy"; tab: SettingsTab; provider: ProviderReturn }
  | { kind: "passive"; task: SettingsTask | null; issue: "task" | "provider" | null };

function parseProviderReturn({ connected, connection }: SettingsSearch): ProviderReturn {
  if (connected === undefined && connection === undefined) return { kind: "none" };
  if (connected !== undefined && connection !== undefined) return { kind: "invalid" };
  if (isUuid(connection)) return { kind: "result", id: connection };
  if (connected === "gdrive") return { kind: "drive" };
  if (connected === "instagram") return { kind: "instagram" };
  return { kind: "invalid" };
}

function knownKey<T extends object>(table: T, value: unknown): value is keyof T {
  return typeof value === "string" && Object.hasOwn(table, value);
}

/** A provider marker can select a view. It never starts a provider flow. */
export function resolveSettingsDestination(search: SettingsSearch): SettingsDestination {
  const { task, tab } = search;
  const provider = parseProviderReturn(search);
  if (provider.kind === "invalid") return { kind: "passive", task: null, issue: "provider" };

  const legacyTab = knownKey(SETTINGS_TABS, tab) ? tab : null;
  const providerTask = provider.kind === "drive" ? SETTINGS_TASKS.drive
    : provider.kind === "instagram" || provider.kind === "result" ? SETTINGS_TASKS.instagram
    : null;

  // Any task marker stays passive, including a malformed marker or a provider
  // return pasted alongside it. Only the established return paths read results.
  if (task !== undefined) {
    if (providerTask) return { kind: "passive", task: providerTask, issue: "provider" };
    const destination = knownKey(SETTINGS_TASKS, task) ? SETTINGS_TASKS[task] : null;
    const matchesTab = tab === undefined || destination?.tab === legacyTab;
    return destination && matchesTab
      ? { kind: "passive", task: destination, issue: null }
      : { kind: "passive", task: null, issue: "task" };
  }

  const initialTab = provider.kind === "drive" ? "integrations"
    : provider.kind === "result" ? "accounts"
    : legacyTab ?? "general";
  return { kind: "legacy", tab: initialTab, provider };
}

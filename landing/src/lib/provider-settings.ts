/** Current Settings tasks and supported destinations for workspace providers. */
export const PROVIDER_SETTINGS = {
  instagram: {
    tab: "accounts", heading: "Instagram accounts", id: "instagram",
    inspectHref: "/dashboard/settings?task=instagram",
    openHref: "/dashboard/settings?tab=accounts",
  },
  drive: {
    tab: "integrations", heading: "Google Drive", id: "google-drive",
    inspectHref: "/dashboard/settings?task=drive",
    openHref: "/dashboard/settings?tab=integrations",
  },
} as const;

export type ConnectionProvider = keyof typeof PROVIDER_SETTINGS;

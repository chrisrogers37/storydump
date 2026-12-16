/** Stable Settings fragments, including the one used by existing external links. */
export const POSTING_MIX_ID = "posting-mix";
export const TELEGRAM_ID = "telegram";
export const APPROVALS_ID = "approvals";
export const POSTING_MIX_HREF = `/dashboard/settings?tab=general#${POSTING_MIX_ID}`;

export function fragmentTarget(hash: string): string | null {
  if (!hash.startsWith("#")) return null;
  try {
    return decodeURIComponent(hash.slice(1)) || null;
  } catch {
    return null;
  }
}

/** Scroll the inner dashboard main and focus only a visible, named heading. */
export function focusSettingsHeading(id: string, doc: Pick<Document, "getElementById">): boolean {
  const heading = doc.getElementById(id);
  if (!heading?.matches("h1[tabindex='-1'], h2[tabindex='-1']") ||
      !heading.getClientRects().length || heading.closest("[hidden], [inert]")) {
    return false;
  }
  heading.focus({ preventScroll: true });
  heading.scrollIntoView({ block: "start" });
  return true;
}

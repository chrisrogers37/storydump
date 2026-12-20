/** A browser preference. Access is checked separately on the server. */
export const WORKSPACE_COOKIE = "storydump_workspace";

/** Missing, duplicate or unexpected values require an explicit workspace choice. */
export function isSelectedWorkspace(cookies: string, workspaceId: string): boolean {
  const prefix = `${WORKSPACE_COOKIE}=`;
  const values = cookies.split(";").map((entry) => entry.trim()).filter((entry) => entry.startsWith(prefix));
  return values.length === 1 && values[0] === `${prefix}${workspaceId}`;
}

/** A blocked cookie jar cannot confirm the current browser preference. */
export function selectionIsCurrent(workspaceId: string) {
  try {
    return isSelectedWorkspace(document.cookie, workspaceId);
  } catch {
    return false;
  }
}

"use client";

/** Only the same-origin logout POST supplies evidence. The login URL carries
 * no counts and cannot reconstruct success after a reload or a second visit. */
type Receipt = { revoked: number; revoked_tokens: number | null };
let pending: { receipt: Receipt; until: number } | null = null;

export async function rememberSignOut(response: Response): Promise<boolean> {
  pending = null;
  if (response.status !== 200 || response.redirected ||
      response.headers.get("content-type")?.split(";")[0] !== "application/json") return false;
  try {
    const { revoked, revoked_tokens } = await response.json();
    if (!Number.isSafeInteger(revoked) || revoked < 1 ||
        (revoked_tokens !== null && (!Number.isSafeInteger(revoked_tokens) || revoked_tokens < 0))) return false;
    pending = { receipt: { revoked, revoked_tokens }, until: performance.now() + 30_000 };
    return true;
  } catch {
    return false;
  }
}

export function takeSignOutReceipt(): Receipt | null {
  const saved = pending;
  pending = null;
  return saved && performance.now() < saved.until ? saved.receipt : null;
}

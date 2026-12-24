/**
 * What the visitor reads when a signup gets no clear answer, whether the route
 * says so or nothing comes back. The address may have arrived; the list keeps
 * one entry per address, so a repeat adds no second entry.
 */
export const UNCONFIRMED = "We couldn’t confirm your signup. It’s safe to try again."

/**
 * How the waitlist form reads an answer that is not a signup. A 429 carrying
 * `reason: "busy"` (the site route's answer to a limit, the whole list's or
 * this visitor's own) is busy: the form shows it but leaves the address
 * unmarked, and analytics counts it as `busy`. Anything else is an error,
 * counted as `server_error`.
 */
export function waitlistRefusal(
  status: number,
  body: unknown
): { status: "busy" | "error"; reason: "busy" | "server_error" } {
  const reason = (body as { reason?: unknown } | null)?.reason
  return status === 429 && reason === "busy"
    ? { status: "busy", reason: "busy" }
    : { status: "error", reason: "server_error" }
}

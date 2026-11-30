/**
 * A likely typo in an email address's domain, for the waitlist form's
 * "Did you mean …?".
 *
 * A domain one keystroke from a common one gets the common one: two
 * neighbouring letters swapped, a letter missing, a letter extra or a letter
 * wrong, in the name or in its ending (`gmial.com`, `gmail.con`). A real
 * domain gets nothing, whether it is one of the common ones or another a
 * person may well have, such as mail.com, one keystroke from gmail.com. The
 * part before the @ is kept as typed.
 */

/** The common domains, in the order a domain one keystroke from two of them is read. */
export const COMMON_DOMAINS = [
  "gmail.com",
  "yahoo.com",
  "hotmail.com",
  "outlook.com",
  "icloud.com",
  "aol.com",
  "live.com",
  "msn.com",
  "me.com",
  "proton.me",
] as const

/** Real mail domains one keystroke from a common one, which get no suggestion. */
const OTHER_REAL_DOMAINS: ReadonlySet<string> = new Set(["mail.com", "email.com", "ymail.com", "my.com"])

/** A whole domain: a name and an ending, each with something in it. */
const WHOLE_DOMAIN = /^[^\s@.]+(\.[^\s@.]+)+$/

/** Whether one keystroke turns `a` into `b`: two neighbours swapped, or one letter missing, extra or wrong. */
function oneKeystrokeApart(a: string, b: string): boolean {
  if (a === b || Math.abs(a.length - b.length) > 1) return false
  let i = 0
  while (i < a.length && i < b.length && a[i] === b[i]) i++
  if (a.length > b.length) return a.slice(i + 1) === b.slice(i)
  if (a.length < b.length) return a.slice(i) === b.slice(i + 1)
  if (a.slice(i + 1) === b.slice(i + 1)) return true
  return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2)
}

/** The address with its domain's likely typo fixed, or null when there is nothing to suggest. */
export function suggestAddress(address: string): string | null {
  const parts = address.split("@")
  if (parts.length !== 2 || !parts[0]) return null
  const [local, typed] = parts
  const domain = typed.toLowerCase()
  if (!WHOLE_DOMAIN.test(domain)) return null
  if ((COMMON_DOMAINS as readonly string[]).includes(domain) || OTHER_REAL_DOMAINS.has(domain)) return null
  const meant = COMMON_DOMAINS.find((common) => oneKeystrokeApart(domain, common))
  return meant ? `${local}@${meant}` : null
}

/** What a Join press does: send the address, or show a suggestion instead. */
export type JoinPress = { send: true } | { send: false; suggestion: string }

/**
 * The first press on an address with a likely typo shows the suggestion and
 * sends nothing; a press on the address the suggestion was shown for sends it
 * as typed. `suggestedFor` is that address, or null when none was shown.
 */
export function joinPress(address: string, suggestedFor: string | null): JoinPress {
  if (address === suggestedFor) return { send: true }
  const suggestion = suggestAddress(address)
  return suggestion ? { send: false, suggestion } : { send: true }
}

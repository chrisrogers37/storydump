/**
 * A likely typo in an email address's domain, for the waitlist form's
 * "Did you mean …?".
 *
 * A domain one keystroke from a common one gets the common one: two
 * neighbouring letters swapped, a letter missing, a letter extra or a letter
 * wrong, in the name or in its ending (`gmial.com`, `gmail.con`). For a
 * common name of four letters or fewer (aol, live, msn and me) the keystroke
 * has to be in the ending (`aol.con`): one keystroke in a name that short
 * makes another short name, and many of those are real mail domains, such as
 * aon.com, love.com, msc.com and ge.com.
 *
 * The common domains get nothing, and so do mail.com, email.com and
 * ymail.com, real domains one keystroke from gmail.com. The check knows no
 * other real domain: any other domain one keystroke from gmail.com, yahoo.com,
 * hotmail.com, outlook.com, icloud.com or proton.me gets the suggestion. The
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

/** Real mail domains one keystroke from gmail.com, which get no suggestion. */
const OTHER_REAL_DOMAINS: ReadonlySet<string> = new Set(["mail.com", "email.com", "ymail.com"])

/** The longest common name, in letters, whose domain is fixed only in its ending. */
const SHORT_NAME = 4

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

/** Whether `domain` reads as `common` mistyped: one keystroke anywhere, or only in the ending of a short name. */
function mistyped(domain: string, common: string): boolean {
  const dot = common.indexOf(".")
  if (dot > SHORT_NAME) return oneKeystrokeApart(domain, common)
  const name = common.slice(0, dot + 1)
  return domain.startsWith(name) && oneKeystrokeApart(domain.slice(name.length), common.slice(name.length))
}

/** The address with its domain's likely typo fixed, or null when there is nothing to suggest. */
export function suggestAddress(address: string): string | null {
  const parts = address.split("@")
  if (parts.length !== 2 || !parts[0]) return null
  const [local, typed] = parts
  const domain = typed.toLowerCase()
  if (!WHOLE_DOMAIN.test(domain)) return null
  if ((COMMON_DOMAINS as readonly string[]).includes(domain) || OTHER_REAL_DOMAINS.has(domain)) return null
  const meant = COMMON_DOMAINS.find((common) => mistyped(domain, common))
  return meant ? `${local}@${meant}` : null
}

/**
 * What a Join press does: send the address, or show a suggestion instead.
 * `suggestedFor` is what the next press is given.
 */
export type JoinPress =
  | { send: true; suggestedFor: string | null }
  | { send: false; suggestion: string; suggestedFor: string }

/**
 * The first press on an address with a likely typo shows the suggestion and
 * sends nothing; a press on the address the suggestion was shown for sends it
 * as typed, and keeps it as `suggestedFor`, so a press after a send that
 * failed or found the list busy sends it again. `suggestedFor` is that
 * address, or null when none was shown.
 */
export function joinPress(address: string, suggestedFor: string | null): JoinPress {
  if (address === suggestedFor) return { send: true, suggestedFor }
  const suggestion = suggestAddress(address)
  return suggestion ? { send: false, suggestion, suggestedFor: address } : { send: true, suggestedFor: null }
}

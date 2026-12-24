/** The campaign tags the site keeps from a landing URL; every other query parameter is dropped. */
export const UTM_KEYS = ["utm_source", "utm_medium", "utm_campaign"] as const

export type UtmKey = (typeof UTM_KEYS)[number]

/** A longer tag is cut to this many characters, as the API cuts it. */
const MAX_TAG_CHARS = 100

/**
 * What is no tag: a control character, or an `@`, encoded any number of times.
 * So an email address is none.
 */
const NOT_A_TAG = /@|%(?:25)*40|\p{Cc}/u

/** The campaign tags a query string carries; a value that is no tag is dropped. */
export function utmFrom(params: URLSearchParams): Partial<Record<UtmKey, string>> {
  const utm: Partial<Record<UtmKey, string>> = {}
  for (const key of UTM_KEYS) {
    const value = params.get(key)
    if (value && !NOT_A_TAG.test(value)) utm[key] = [...value].slice(0, MAX_TAG_CHARS).join("")
  }
  return utm
}

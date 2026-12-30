"use client"

import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import { linkClass } from "@/components/landing/text-link"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { focusInside } from "@/design/wall"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/analytics"
import { joinPress } from "@/lib/email-typo"
import { UNCONFIRMED, waitlistRefusal } from "@/lib/waitlist-refusal"
import { type UtmKey, utmFrom } from "@/lib/utm"

interface WaitlistFormProps {
  variant?: "hero" | "footer"
  /** On a wall (`surface-wall`): one white pill on a phone too. */
  wall?: boolean
  className?: string
}

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const STORAGE_KEY = "storydump-waitlist-registered"

// "busy": a limit is reached, the list's or this visitor's own, and a minute
// clears it. Shown like an error, but the address is fine, so the field is
// not marked invalid.
type FormStatus = "idle" | "submitting" | "success" | "error" | "busy" | "duplicate"

function getUtmParams(): Partial<Record<UtmKey, string>> {
  if (typeof window === "undefined") return {}
  return utmFrom(new URLSearchParams(window.location.search))
}

/**
 * Whether this browser has signed up before. Read through
 * useSyncExternalStore rather than a useState initialiser: the server cannot
 * see localStorage and renders the form, so a client that rendered the
 * "already on the list" state on its first pass would not match the server
 * HTML (React error #418). The server snapshot is `false`, hydration matches,
 * and the stored value takes over straight after.
 */
function readRegistered(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) !== null
  } catch {
    return false
  }
}

// The browser's "storage" event reaches other tabs only, so a signup also
// announces itself here: the page's other form (hero and closing section)
// stops offering the input once either one succeeds.
const REGISTERED_EVENT = "storydump-waitlist-registered"

function subscribeToStorage(onChange: () => void): () => void {
  window.addEventListener("storage", onChange)
  window.addEventListener(REGISTERED_EVENT, onChange)
  return () => {
    window.removeEventListener("storage", onChange)
    window.removeEventListener(REGISTERED_EVENT, onChange)
  }
}

function markRegistered() {
  try {
    localStorage.setItem(STORAGE_KEY, "true")
  } catch {
    // Storage blocked (private mode, a policy): the form still worked.
  }
  window.dispatchEvent(new Event(REGISTERED_EVENT))
}

// The field and its button. On a page: one above the other on a phone, a pill
// from sm. On a wall: one white pill as soon as both fit beside each other.
const fields = {
  page: {
    row: "flex flex-col gap-2 sm:flex-row sm:items-center sm:rounded-full sm:border sm:border-ink sm:bg-white sm:p-1.5 sm:pl-5 sm:has-[input:focus-visible]:ring-2 sm:has-[input:focus-visible]:ring-ring sm:has-[input:focus-visible]:ring-offset-2",
    input: "h-12 rounded-full sm:flex-1 border-ink bg-white px-5 text-base sm:h-10 sm:border-0 sm:px-0 sm:shadow-none sm:focus-visible:ring-0",
    button: "text-base max-sm:h-12",
  },
  wall: {
    row: "flex flex-col gap-2 min-[360px]:h-13 min-[360px]:flex-row min-[360px]:rounded-full min-[360px]:bg-white min-[360px]:p-[3px] min-[360px]:pl-5 min-[360px]:has-[input:focus-visible]:outline-2 min-[360px]:has-[input:focus-visible]:outline-offset-2 min-[360px]:has-[input:focus-visible]:outline-white",
    input: "h-12 rounded-full border-0 bg-white px-5 text-base text-ink shadow-none placeholder:text-ink-muted focus-visible:ring-offset-2 focus-visible:ring-offset-[color:var(--wall)] min-[360px]:h-full min-[360px]:flex-1 min-[360px]:rounded-none min-[360px]:px-0 min-[360px]:focus-visible:ring-0 min-[360px]:focus-visible:ring-offset-0 md:text-base",
    button: `h-12 text-base min-[360px]:h-full min-[360px]:px-4.5 ${focusInside}`,
  },
}

export function WaitlistForm({
  variant = "hero",
  wall = false,
  className,
}: WaitlistFormProps) {
  const [email, setEmail] = useState("")
  const [status, setStatus] = useState<FormStatus>("idle")
  const [message, setMessage] = useState("")
  // "Waitlist Start" counts each form once per page view, on its first focus.
  const started = useRef(false)
  // A likely typo in the domain, shown on the first Join: the address it
  // suggests.
  const [suggestion, setSuggestion] = useState<string | null>(null)
  // The address that suggestion was shown for. Join on it sends it as typed,
  // again after a send that failed or found the list busy, until the address
  // is edited or a signup goes through.
  const suggestedFor = useRef<string | null>(null)
  // The address this page signed up, kept in its memory only: the browser
  // stores no more than that it signed up.
  const [signedUpAs, setSignedUpAs] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  // Set by bringFormBack: the form returns with its field focused and the
  // address in it, if any, selected.
  const selectOnReturn = useRef(false)
  // Once the visitor has asked for the form back, this page view keeps it. The
  // browser still stores that it signed up, so a later visit says so again.
  const [reopened, setReopened] = useState(false)
  const registered = useSyncExternalStore(
    subscribeToStorage,
    readRegistered,
    () => false
  )
  // A browser that signed up before shows "already on the list" until the
  // visitor asks for the form back or this visit submits something of its own.
  const seenBefore = status === "idle" && registered && !reopened
  const shownStatus: FormStatus = seenBefore ? "duplicate" : status
  const shownMessage = seenBefore ? "You're already on the list!" : message
  // Only a refused address marks the field. A signup without a clear answer
  // says nothing against the address.
  const addressRefused = status === "error" && message !== UNCONFIRMED
  // Header links and the blog's call to action point at #waitlist: the hero's
  // form. The closing section's form takes its own id so the page has one.
  const anchorId = variant === "hero" ? "waitlist" : "waitlist-footer"
  const field = wall ? fields.wall : fields.page
  // The closing form sits on the orange band, where the alarm red reads at
  // 2.5:1, and a wall is dark: what the form answers stands on a white chip
  // there, and an error stays red, at 7.9:1.
  const chip = (wall || variant === "footer") && "inline-block rounded-lg bg-white px-3 py-1.5"

  useEffect(() => {
    if (!selectOnReturn.current || !input.current) return
    selectOnReturn.current = false
    input.current.focus()
    input.current.select()
  }, [status, reopened])

  function bringFormBack() {
    selectOnReturn.current = true
    setReopened(true)
    setStatus("idle")
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()

    if (!email || !EMAIL_REGEX.test(email)) {
      setStatus("error")
      setMessage("Please enter a valid email address.")
      trackEvent("Waitlist Error", { reason: "invalid_email", variant })
      return
    }

    // The first Join on an address with a likely typo shows the suggestion
    // and sends nothing; Join again on the same address sends it as typed.
    const press = joinPress(email, suggestedFor.current)
    suggestedFor.current = press.suggestedFor
    if (!press.send) {
      setSuggestion(press.suggestion)
      return
    }
    setSuggestion(null)
    setStatus("submitting")
    const utm = getUtmParams()

    try {
      const res = await fetch("/api/waitlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, ...utm }),
      })

      const data = await res.json()

      if (data.status === "success") {
        suggestedFor.current = null
        setStatus("success")
        setMessage(data.message)
        setSignedUpAs(email)
        trackEvent("Waitlist Signup", { variant, ...utm })
        markRegistered()
      } else {
        const refusal = waitlistRefusal(res.status, data)
        setStatus(refusal.status)
        setMessage(data.message || UNCONFIRMED)
        trackEvent("Waitlist Error", { reason: refusal.reason, variant })
      }
    } catch {
      setStatus("error")
      setMessage(UNCONFIRMED)
      trackEvent("Waitlist Error", { reason: "network_error", variant })
    }
  }

  if (shownStatus === "success" || shownStatus === "duplicate") {
    return (
      <div
        id={anchorId}
        className={cn(
          "scroll-mt-20",
          variant === "hero" ? "text-left" : "text-center",
          className
        )}
        role="status"
        aria-live="polite"
      >
        <p className="font-display text-2xl font-extrabold tracking-[-0.02em] text-ink on-wall:text-white">
          {shownMessage.replace(/'/g, "’")}
        </p>
        <p className="mt-2 leading-relaxed text-ink/80 on-wall:text-white">
          We’re inviting people in small batches as spots open, and we’ll
          email you when yours is ready.
        </p>
        {seenBefore && (
          <button
            type="button"
            onClick={bringFormBack}
            className={cn(
              linkClass,
              "inline-flex min-h-11 items-center rounded-sm text-sm focus-visible:outline-2 focus-visible:outline-offset-2",
              // The closing form sits on the orange band, where the link's
              // hover and the focus ring read at 1.9:1: both stay ink there.
              variant === "footer" && "outline-ink hover:text-ink hover:decoration-ink"
            )}
          >
            Use another address
          </button>
        )}
        {shownStatus === "success" && signedUpAs && (
          <p className="mt-3 text-sm text-ink/80 on-wall:text-white">
            Signed up as <span className="break-words font-medium text-ink on-wall:text-white">{signedUpAs}</span>.{" "}
            <button
              type="button"
              onClick={bringFormBack}
              className="font-medium text-ink underline underline-offset-4 on-wall:text-white"
            >
              Wrong address?
            </button>
          </p>
        )}
      </div>
    )
  }

  return (
    <form
      id={anchorId}
      onSubmit={handleSubmit}
      className={cn("w-full scroll-mt-20", className)}
    >
      <div className={field.row}>
        <label htmlFor={`waitlist-email-${variant}`} className="sr-only">
          Email address
        </label>
        <Input
          ref={input}
          id={`waitlist-email-${variant}`}
          type="email"
          placeholder="you@example.com"
          value={email}
          onFocus={() => {
            if (started.current) return
            started.current = true
            trackEvent("Waitlist Start", { variant })
          }}
          onChange={(e) => {
            setEmail(e.target.value)
            setSuggestion(null)
            suggestedFor.current = null
            if (status === "error" || status === "busy") setStatus("idle")
          }}
          disabled={status === "submitting"}
          className={field.input}
          aria-invalid={addressRefused || undefined}
          aria-describedby={
            status === "error" || status === "busy"
              ? `waitlist-error-${variant}`
              : suggestion
                ? `waitlist-suggestion-${variant}`
                : undefined
          }
          required
        />
        <Button
          type="submit"
          disabled={status === "submitting"}
          size="xl"
          className={field.button}
        >
          {status === "submitting" ? "Joining…" : "Join the waitlist"}
        </Button>
      </div>
      {(status === "error" || status === "busy") && (
        <p
          id={`waitlist-error-${variant}`}
          className={cn(
            "mt-2 text-sm font-medium text-balance text-alarm",
            chip
          )}
          role="alert"
        >
          {message}
        </p>
      )}
      {suggestion && (
        <p
          id={`waitlist-suggestion-${variant}`}
          className={cn(
            "mt-2 text-sm text-balance text-ink/80",
            chip
          )}
          role="alert"
        >
          Did you mean{" "}
          <button
            type="button"
            onClick={() => {
              setEmail(suggestion)
              setSuggestion(null)
              input.current?.focus()
            }}
            className="break-words font-medium text-ink underline underline-offset-4"
          >
            {suggestion}
          </button>
          ?
        </p>
      )}
    </form>
  )
}

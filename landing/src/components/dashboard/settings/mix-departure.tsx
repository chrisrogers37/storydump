"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { PortalScope } from "@/components/ui/portal-scope";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Departure = {
  continue: () => void;
  keep: boolean;
  trigger: HTMLElement | null;
  focusOnContinue?: () => HTMLElement | null;
};
const RequestDeparture = createContext<((departure: Departure) => void) | null>(null);

export function useMixDeparture() {
  return useContext(RequestDeparture);
}

function departureTrigger(event: MouseEvent): HTMLElement | null {
  if (event.button !== 0 || event.defaultPrevented || !(event.target instanceof Element)) return null;
  const button = event.target.closest<HTMLButtonElement>("button[data-mix-leave]");
  if (button && !button.disabled) return button;
  // Modifiers change the browser's link destination, but a button can still leave this tab.
  if (event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return null;
  const link = event.target.closest<HTMLAnchorElement>("a[href]");
  if (!link || link.hasAttribute("data-mix-in-place") || (link.target && link.target !== "_self") || link.hasAttribute("download")) return null;
  const current = new URL(window.location.href);
  const target = new URL(link.href, current);
  if (!["http:", "https:"].includes(target.protocol)) return null;
  // A native fragment change keeps this same document and owner.
  if (target.origin === current.origin && target.pathname === current.pathname &&
      target.search === current.search && target.hash) return null;
  return link;
}

export function MixDepartureGuard({ dirty, busy, scopeHeld, discard, children }: {
  dirty: boolean;
  busy: boolean;
  scopeHeld: boolean;
  discard: () => void;
  children: ReactNode;
}) {
  const [departure, setDeparture] = useState<Departure | null>(null);
  const [withdrawn, setWithdrawn] = useState(false);
  if (withdrawn && !dirty) setWithdrawn(false);
  const portal = useContext(PortalScope);
  const held = scopeHeld || portal?.held === true;
  const canKeep = departure?.keep && !held;
  const bypass = useRef<HTMLElement | null>(null);
  const restore = useRef<(() => HTMLElement | null) | null>(null);
  const stay = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!dirty) return;
    function intercept(event: MouseEvent) {
      const trigger = departureTrigger(event);
      if (!trigger || trigger === bypass.current) return;
      event.preventDefault();
      event.stopPropagation();
      setWithdrawn(false);
      setDeparture({
        trigger,
        keep: false,
        continue: () => {
          if (!trigger.isConnected) return;
          bypass.current = trigger;
          try { trigger.click(); } finally { bypass.current = null; }
        },
      });
    }
    document.addEventListener("click", intercept, true);
    return () => document.removeEventListener("click", intercept, true);
  }, [dirty]);

  function request(next: Departure) {
    setWithdrawn(false);
    if (dirty) setDeparture(next);
    else next.continue();
  }

  function close(leave?: "discard" | "keep") {
    if (!departure || (leave === "discard" && busy) || (leave === "keep" && !canKeep)) return;
    // A workspace check can withdraw the action while the warning is open.
    // Do not discard a draft if the original action cannot be replayed.
    if (leave && departure.trigger && !departure.trigger.isConnected) {
      setDeparture(null);
      setWithdrawn(true);
      return;
    }
    // Focusing the dialog dismisses Account. Reveal its action again for
    // focus restoration or the result of a sign-out that fails.
    const menu = departure.trigger?.closest<HTMLDetailsElement>("details:not([open])");
    if (menu) menu.open = true;
    restore.current = leave ? departure.focusOnContinue ?? null : () => departure.trigger;
    setDeparture(null);
    if (leave === "discard") discard();
    if (leave) departure.continue();
  }

  return (
    <RequestDeparture.Provider value={request}>
      {withdrawn && dirty && <p role="status">That action is no longer available. Your edits are still here. Try again.</p>}
      {children}
      {/* During a workspace hold, the chooser can still open this prompt.
          Its content makes no claim about the workspace or role. */}
      <PortalScope.Provider value={held ? null : portal}>
        <Dialog open={departure !== null} onOpenChange={(open) => { if (!open) close(); }}>
          <DialogContent showCloseButton={false} className="max-h-[calc(100dvh-2rem)] overflow-y-auto"
            onOpenAutoFocus={(event) => { event.preventDefault(); stay.current?.focus(); }}
            onCloseAutoFocus={(event) => { event.preventDefault(); restore.current?.()?.focus(); }}
          >
            <DialogHeader>
              <DialogTitle>Leave the posting mix?</DialogTitle>
              <DialogDescription>
                {canKeep
                  ? "You can keep your changes in this open Settings page."
                  : "Continuing leaves this draft behind. Stay here if you want to review your changes first."}
                {busy && " A request is still in progress."}
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button ref={stay} type="button" variant="outline" onClick={() => close()}>Stay</Button>
              {canKeep && <Button type="button" variant="outline" onClick={() => close("keep")}>Keep and switch tab</Button>}
              <Button type="button" variant="destructive" disabled={busy} onClick={() => close("discard")}>Discard and continue</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </PortalScope.Provider>
    </RequestDeparture.Provider>
  );
}

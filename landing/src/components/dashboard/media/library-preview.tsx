"use client";

import { useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { LibrarySelection } from "./library-selection";
import { Button } from "@/components/ui/button";
import {
  dispatchLibraryPreview,
  loadLibraryPreview,
  type LibraryPreviewBudget,
  type PreviewKind,
} from "@/lib/library-previews";
import { scrollParent, watchProximity } from "@/lib/preview-loader";
import { cn } from "@/lib/utils";

type State = "idle" | "waiting" | "ready" | "failed" | "limit";

export function LibraryPreview({ url, kind, alt, budget, whole, viewer }: {
  url: string;
  kind: PreviewKind;
  alt: string;
  budget: LibraryPreviewBudget;
  /** Show the full thumbnail on a wide screen too, while comparing Story ideas. A phone always does. */
  whole?: boolean;
  /** What lies over the picture once it is there, given the picture: the button that opens it. */
  viewer?: (picture: string) => ReactNode;
}) {
  const verifySelection = useContext(LibrarySelection);
  const box = useRef<HTMLDivElement>(null);
  const request = useRef<ReturnType<typeof dispatchLibraryPreview> | null>(null);
  const mounted = useRef(false);
  const wasRetry = useRef(false);
  const [visible, setVisible] = useState(false);
  const [manualFallback, setManualFallback] = useState(false);
  const [state, setState] = useState<State>("idle");
  const [picture, setPicture] = useState<string>();

  function ask(retry: boolean) {
    if (request.current) return;
    wasRetry.current = retry;
    setState("waiting");
    const job = dispatchLibraryPreview(kind, async (signal) => {
      try {
        if (!mounted.current || signal.aborted || !verifySelection()) return;
        if (!budget.claim(url, kind, retry)) {
          setState("limit");
          return;
        }
        const image = await loadLibraryPreview(url, signal);
        if (mounted.current && !signal.aborted && verifySelection()) {
          setPicture(image);
          setState("ready");
        }
      } catch {
        if (request.current === job && mounted.current && verifySelection()) setState("failed");
      } finally {
        if (request.current === job) request.current = null;
      }
    });
    request.current = job;
  }

  useEffect(() => {
    mounted.current = true;
    const node = box.current;
    let stop: (() => void) | undefined;
    if (node && typeof IntersectionObserver !== "undefined") {
      stop = watchProximity(node, { rowPx: 0, root: scrollParent(node) }, (near) => {
        setVisible(near);
        if (!near && request.current?.cancel(true)) {
          request.current = null;
          setState(wasRetry.current ? "failed" : "idle");
        }
      });
    } else {
      queueMicrotask(() => { if (mounted.current) setManualFallback(true); });
    }
    function pageGone() {
      request.current?.cancel();
    }
    window.addEventListener("pagehide", pageGone);
    return () => {
      mounted.current = false;
      stop?.();
      if (request.current) {
        // React can restore this same tile after Back. Don't leave an
        // aborted attempt waiting forever or automatically fetch it again.
        const queued = request.current.cancel();
        request.current = null;
        setState(queued && !wasRetry.current ? "idle" : "failed");
      }
      window.removeEventListener("pagehide", pageGone);
    };
  }, []);

  useEffect(() => {
    if (visible && kind === "drive" && state === "idle") {
      // The observer triggered this effect. Defer until after mount cleanup
      // in development strict mode so it does not spend a duplicate slot.
      const scheduled = setTimeout(() => ask(false), 0);
      return () => clearTimeout(scheduled);
    }
    // ask only reads the keyed tile's immutable scope and the request ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, kind, state]);

  useSyncExternalStore(budget.subscribe, budget.snapshot, () => 0);
  const canRequest = budget.available(url, kind, state === "failed");
  const atLimit = state === "limit" || ((state === "idle" || state === "failed") && !canRequest);
  const available = visible || manualFallback;
  return (
    <div ref={box} tabIndex={-1} className="absolute inset-0 grid place-items-center p-2 text-center" aria-label={`Preview of ${alt}`}>
      {state === "ready" && picture ? (
        <>
          {/* Raster bytes already came through the existing thumbnail proxy. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={picture} alt={alt}
            className={cn("absolute inset-0 h-full w-full object-contain", !whole && "sm:static sm:object-cover")}
            onError={() => { setPicture(undefined); setState("failed"); }} />
          {viewer?.(picture)}
        </>
      ) : atLimit ? (
        <p className="relative z-10 rounded bg-muted px-2 text-xs">Preview limit reached. Use Next or refresh this page to preview more items.</p>
      ) : state === "waiting" ? (
        <span className="relative z-10 rounded bg-muted px-2 text-xs" role="status">Loading preview…</span>
      ) : state === "failed" || kind === "instagram" || manualFallback ? (
        <div className="relative z-10 grid justify-items-center gap-1">
          {state === "failed" && <span className="rounded bg-muted px-2 text-xs" role="status">Preview unavailable</span>}
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={!available}
            aria-label={`${state === "failed" ? "Retry preview" : "Show preview"} of ${alt}`}
            onClick={() => { box.current?.focus({ preventScroll: true }); ask(state === "failed"); }}
          >
            {state === "failed" ? "Retry preview" : "Show preview"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

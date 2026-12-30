"use client";

import {
  createContext, startTransition, useContext, useEffect, useEffectEvent, useLayoutEffect, useRef, useState,
  type MouseEvent, type ReactNode,
} from "react";
import { Button } from "@/components/ui/button";
import { askProgress, readingNews, type Heard, type Reading } from "@/lib/overview-reading";
import { coverageLine } from "@/lib/readiness";
import { cn } from "@/lib/utils";

/** When it asks, in seconds the page has been in view: after 15 minutes for the last time. */
const ASKS = [5, 15, 30, ...Array.from({ length: 15 }, (_, minute) => (minute + 1) * 60)];
/** Back in view it asks at once, but never twice within this. */
const APART_MS = 5_000;
/** While an account has no match, the page is read again for one no more often than this. */
const MATCH_EVERY_MS = 60_000;
/** This many questions without an answer, one after another, and it gives up. */
const MISSES = 3;
/** A tap this soon after the page changed was meant for what stood there before. */
const SETTLE_MS = 500;

export type OverviewView = { content: ReactNode; reading: Reading[]; heard: Heard };

type Phase = "reading" | "paused" | "failed";
const WORDS: Record<Phase, string> = {
  reading: "This page updates itself while past posts are being indexed.",
  paused: "This page has stopped updating itself. Reload it to see how far indexing is.",
  failed: "This page couldn’t update itself, so it may be out of date.",
};
const PHASES = Object.keys(WORDS) as Phase[];

/** `oldest`: of each account whose past posts are being indexed. Null while there is none. */
const Live = createContext<{ phase: Phase | null; oldest: Record<string, string | null> }>({ phase: null, oldest: {} });
/** No date is wider, so the line never takes one more row for a new one. */
const WIDEST = coverageLine({ oldestObservedAt: "2020-09-30T12:00:00Z" });

/**
 * Overview, which updates itself while past posts are being indexed
 * (`overview-reading.ts` says when that is worth it).
 *
 * It asks only in a visible tab, less often the longer it takes, and stops by
 * itself. Back in the tab, or back online, it asks once at once, also after it has
 * paused or given up. `refresh` gives it the page anew without leaving the one
 * that is there: `router.refresh()` turns a lost connection or an unanswered
 * session into another page, and nobody has touched this one.
 */
export function LiveOverview({ workspaceId, refresh, reading, heard, children }: {
  workspaceId: string;
  refresh: (workspaceId: string) => Promise<OverviewView | null>;
  reading: Reading[];
  heard: Heard;
  children: ReactNode;
}) {
  const [given, setGiven] = useState(children);
  const [fresh, setFresh] = useState<OverviewView | null>(null);
  const [stopped, setStopped] = useState<"paused" | "failed" | null>(null);
  const [oldest, setOldest] = useState<Record<string, string>>({});
  /** What a screen reader hears, each time it changes. */
  const [said, setSaid] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const focused = useRef<Element | null>(null);
  const words = useRef<string | null>(null);
  const changedAt = useRef(-Infinity);
  const refreshedAt = useRef(-Infinity);
  const misses = useRef(0);

  // The server drew the page again for another reason: that one counts.
  if (children !== given) {
    setGiven(children);
    setFresh(null);
    setStopped(null);
    setSaid("");
  }
  const view = fresh ?? { content: children, reading, heard };

  const stop = useEffectEvent((why: "paused" | "failed") => {
    if (why === stopped) return;
    setStopped(why);
    setSaid(WORDS[why]);
  });
  const goOn = useEffectEvent(() => {
    if (stopped !== "failed") return;
    setStopped(null);
    setSaid(WORDS.reading);
  });
  /** One question, and the page again where the answer is news. False when it gives up. */
  const look = useEffectEvent(async (signal: AbortSignal): Promise<boolean> => {
    const progress = await askProgress(workspaceId, signal);
    if (signal.aborted) return false;
    if (!progress) {
      misses.current += 1;
      if (misses.current < MISSES) return true;
      stop("failed");
      return false;
    }
    misses.current = 0;
    setOldest(Object.fromEntries(progress.flatMap(({ id, oldest: at }) => at ? [[id, at]] : [])));

    const why = readingNews(view.reading, progress);
    // Not while the tab is hidden, nor while the person reads on further down,
    // where a change above would push the text away under them.
    const notice = box.current?.querySelector("[data-live-notice]");
    if (!why || (why === "match" && Date.now() - refreshedAt.current < MATCH_EVERY_MS) ||
        document.visibilityState !== "visible" || (notice && notice.getBoundingClientRect().bottom < 0)) {
      goOn();
      return true;
    }

    refreshedAt.current = Date.now();
    const next = await refresh(workspaceId).catch(() => null);
    if (signal.aborted) return false;
    if (!next) {
      stop("failed");
      return false;
    }
    if (next.reading.length > 0) goOn();
    const changed = view.reading.map(({ accountId }) => accountId)
      .filter((id) => next.heard[id] && next.heard[id].key !== view.heard[id]?.key);
    if (changed.length > 0) setSaid(changed.map((id) => next.heard[id].text).join(" "));
    focused.current = box.current?.contains(document.activeElement) ? document.activeElement : null;
    words.current = box.current?.textContent ?? null;
    startTransition(() => {
      setFresh(next);
      setOldest({});
    });
    return true;
  });

  const watching = view.reading.length > 0;
  useEffect(() => {
    if (!watching) return;
    misses.current = 0;
    const run = new AbortController();
    let timer = 0;
    let asking = false;
    let askedAt = Date.now();
    // In view since then, and for so long before that.
    let since = Date.now();
    let before = 0;
    const visible = () => document.visibilityState === "visible";
    const plan = () => {
      const inView = (before + Date.now() - since) / 1000;
      // A timer can run a little early. That time is not asked for again.
      const next = ASKS.find((at) => at > inView + 1);
      if (next) timer = window.setTimeout(ask, (next - inView) * 1000);
      else stop("paused");
    };
    async function ask() {
      asking = true;
      askedAt = Date.now();
      const more = await look(run.signal);
      asking = false;
      if (more && !run.signal.aborted && visible()) plan();
    }
    const again = () => {
      window.clearTimeout(timer);
      if (visible() && !asking) timer = window.setTimeout(ask, askedAt + APART_MS - Date.now());
    };
    const turned = () => {
      if (visible()) since = Date.now();
      else before += Date.now() - since;
      again();
    };
    if (visible()) plan();
    document.addEventListener("visibilitychange", turned);
    window.addEventListener("online", again);
    return () => {
      run.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", turned);
      window.removeEventListener("online", again);
    };
    // `given`: a page the server drew again starts from the beginning.
  }, [watching, given]);

  useLayoutEffect(() => {
    if (!fresh) return;
    if (box.current!.textContent !== words.current) changedAt.current = Date.now();
    // The focus stays where it was. If its button is another one now, it goes
    // to the one with the same words, or else to the page.
    const was = focused.current;
    focused.current = null;
    if (!was || was.isConnected || document.activeElement !== document.body) return;
    const same = [...box.current!.querySelectorAll<HTMLElement>("a, button")]
      .find((each) => each.textContent === was.textContent);
    (same ?? box.current!).focus({ preventScroll: true });
  }, [fresh]);

  function settle(event: MouseEvent) {
    // `detail` is 0 for a click from the keyboard, which goes where the focus is.
    if (event.detail === 0 || Date.now() - changedAt.current >= SETTLE_MS) return;
    event.preventDefault();
    event.stopPropagation();
  }

  const phase = view.reading.length === 0 ? null : stopped ?? "reading";
  const live = Object.fromEntries(view.reading.map((source) => [source.accountId, oldest[source.sourceId] ?? source.oldest]));
  return (
    <div ref={box} tabIndex={-1} className="outline-none" onClickCapture={settle}>
      <p role="status" className="sr-only">{said}</p>
      <Live.Provider value={{ phase, oldest: live }}>{view.content}</Live.Provider>
    </div>
  );
}

/** The line that says how far back an account's posts are indexed: `line` as the page read it, or newer. */
export function OldestIndexed({ accountId, line }: { accountId: string; line: string }) {
  const { oldest } = useContext(Live);
  if (!(accountId in oldest)) return line;
  return (
    <span className="grid">
      <span className="col-start-1 row-start-1">{coverageLine({ oldestObservedAt: oldest[accountId] }) ?? line}</span>
      <span aria-hidden className="invisible col-start-1 row-start-1">{WIDEST}</span>
    </span>
  );
}

/**
 * Under the panel: whether the page updates itself. All three sentences and the
 * button take their room from the start, so that nothing below moves when it stops.
 */
export function LiveNotice() {
  const { phase } = useContext(Live);
  if (!phase) return null;
  return (
    <div data-live-notice className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-sm text-muted-foreground">
      <p className="grid min-w-0">
        {PHASES.map((each) => (
          <span key={each} className={cn("col-start-1 row-start-1", each !== phase && "invisible")}>{WORDS[each]}</span>
        ))}
      </p>
      <Button
        type="button" size="sm" variant="outline" className={cn(phase === "reading" && "invisible")}
        onClick={() => window.location.reload()}
      >
        Reload page
      </Button>
    </div>
  );
}

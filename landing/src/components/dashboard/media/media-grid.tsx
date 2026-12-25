"use client";

import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { MediaCard } from "@/components/dashboard/media/media-card";
import { LibrarySelection } from "./library-selection";
import { readScheduleTargets, type ScheduleTargets } from "@/lib/library-schedule";
import { ScheduleDialog } from "@/components/dashboard/media/schedule-dialog";
import { Button } from "@/components/ui/button";
import { pickReason, shortlist, shortlistGroup, slideGroup, type Shortlist } from "@/lib/library-shortlist";
import { pastPostsProvenance, withPastPostsName } from "@/lib/past-posts-media";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import { itemCheckCopy, type AccountCheck } from "@/lib/library-eligibility";
import { createLibraryPreviewBudget, type LibraryPreviewBudget } from "@/lib/library-previews";
import { formatInZone, instant } from "@/lib/zoned-dates";

export function MediaGridView({ items, workspaceId, tz, budget, answers, onSchedule, suggestions }: {
  items: LibraryItem[];
  workspaceId: string;
  tz: string;
  budget: LibraryPreviewBudget;
  answers?: AccountCheck | null;
  onSchedule: (item: LibraryItem, opener: HTMLButtonElement) => void;
  suggestions?: { picks: string[]; controls: (item: LibraryItem) => ReactNode };
}) {
  // A group takes the place of its first visible slide. Group only inside the
  // server page and by both source and parent, without implying completeness.
  const groups: { key: string; slides: LibraryItem[]; carousel: boolean }[] = [];
  const byPost = new Map<string, (typeof groups)[number]>();
  for (const item of items) {
    const parent = slideGroup(item);
    if (!parent) {
      groups.push({ key: item.id, slides: [item], carousel: false });
      continue;
    }
    const key = `${workspaceId}:${parent}`;
    let group = byPost.get(key);
    if (!group) {
      group = { key, slides: [], carousel: true };
      byPost.set(key, group);
      groups.push(group);
    }
    group.slides.push(item);
  }
  // Keep one mounted card per item across both views. Remounting would lose
  // its picture but still count it against the page's preview allowance.
  const selected = items.filter((item) => suggestions?.picks.includes(item.id));
  const cards = (item: LibraryItem) => {
    const picked = suggestions && selected.includes(item);
    const answer = answers && typeof answers === "object" ? answers[item.id] : undefined;
    // Every pick can be scheduled, and the line above them says so once. Its card starts with one line about it.
    return <MediaCard key={item.id} {...{ item, workspaceId, tz, onSchedule, previewBudget: budget }}
      apiPublishing={null} hidden={!!suggestions && !picked}
      suggestionActions={picked && suggestions.controls(item)}
      check={picked ? null : answers && itemCheckCopy(answers, item.id)}
      reason={picked ? pickReason(item, selected, answer, tz, new Date()) : null} />;
  };
  if (suggestions) {
    const position = (group: (typeof groups)[number]) =>
      suggestions.picks.findIndex((id) => group.slides.some((slide) => slide.id === id));
    groups.sort((a, b) => position(a) - position(b));
  }
  const columns = "grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4";
  return <div className={suggestions ? "grid gap-4 sm:grid-cols-2 lg:grid-cols-3" : columns}>
    {groups.map(({ key, slides, carousel }) => {
      if (!carousel) return cards(slides[0]);
      const original = pastPostsProvenance(slides[0])?.original_at;
      const day = original && !Number.isNaN(instant(original).getTime())
        ? formatInZone(original, tz, { month: "short", day: "numeric", year: "numeric" }) : null;
      return <section key={key} className={suggestions ? "contents" : "col-span-full space-y-2"}
        aria-label={suggestions ? undefined : "Instagram post slides"}>
        <h3 hidden={!!suggestions} className="text-sm font-semibold">Instagram post slides on this page{day ? ` · ${day}` : ""}</h3>
        <div className={suggestions ? "contents" : columns}>{slides.map(cards)}</div>
      </section>;
    })}
  </div>;
}

export function MediaGrid({ items, workspaceId, tz, accountId, answers, shortlistAccount, checking }: {
  items: LibraryItem[]; workspaceId: string; tz: string;
  /** The account the page is checked for, and what it can do with the items. */
  accountId?: string; answers?: AccountCheck | null;
  shortlistAccount?: string; checking?: boolean;
}) {
  const router = useRouter();
  const verifySelection = useContext(LibrarySelection);
  const [budget] = useState(createLibraryPreviewBudget);
  const [item, setItem] = useState<LibraryItem | null>(null);
  const [targets, setTargets] = useState<ScheduleTargets>(null);
  const [loading, setLoading] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const activeRead = useRef<AbortController | null>(null);
  const [edits, setEdits] = useState<Shortlist | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [invalidated, setInvalidated] = useState<AccountCheck | null>(null);
  const [fromShortlist, setFromShortlist] = useState(false);
  const waiting = checking || (!!invalidated && invalidated === answers);
  const answered = answers && typeof answers === "object" ? answers : null;
  const current = waiting ? null : answered;
  const { picks, spare } = shortlist(items, current, edits);
  const showing = !!shortlistAccount && expanded;
  const canReset = !!edits && (edits.passedGroups.length > 0 || picks.length < edits.picks.length);
  const toggle = useRef<HTMLButtonElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const focusIndex = useRef<number | null>(null);

  function startOver() {
    setEdits({ picks: shortlist(items, current).picks, passedGroups: [] });
    setExpanded(true);
    toggle.current?.focus();
  }

  useEffect(() => {
    if (focusIndex.current === null) return;
    const buttons = grid.current?.querySelectorAll<HTMLButtonElement>("[data-pick]");
    (buttons?.[focusIndex.current] ?? toggle.current)?.focus();
    focusIndex.current = null;
  }, [edits]);

  function changePick(row: LibraryItem, action: "swap" | "dismiss") {
    const index = picks.indexOf(row.id);
    const next = picks.filter((pick) => pick !== row.id);
    const passedGroups = [...(edits?.passedGroups ?? []), shortlistGroup(row)];
    if (action === "swap") {
      // Rank against the picks that stay, excluding the outgoing carousel too.
      const { spare: replacement } = shortlist(items, current, { picks: next, passedGroups });
      if (!replacement) return;
      next.splice(index, 0, replacement);
    }
    focusIndex.current = Math.min(index, next.length - 1);
    setEdits({ picks: next, passedGroups });
  }

  function controls(row: LibraryItem) {
    return <>
      <Button type="button" size="sm" variant="ghost" aria-label={`Dismiss ${row.file_name}`}
        onClick={() => changePick(row, "dismiss")}>Dismiss</Button>
      {spare && <Button type="button" size="sm" variant="outline" aria-label={`Swap ${row.file_name}`}
        onClick={() => changePick(row, "swap")}>Swap</Button>}
    </>;
  }

  useEffect(() => () => activeRead.current?.abort(), []);

  function close(recheck: boolean) {
    activeRead.current?.abort();
    activeRead.current = null;
    setItem(null);
    if (recheck && accountId) {
      // The pick hides immediately until a fresh check, so the opening
      // button cannot receive the dialog's return focus.
      if (fromShortlist) opener.current = toggle.current;
      if (answered) setInvalidated(answered);
      router.refresh();
    }
  }

  async function open(next: LibraryItem, button: HTMLButtonElement) {
    if (!verifySelection() || (showing && !picks.includes(next.id))) return;
    opener.current = button;
    activeRead.current?.abort();
    const controller = new AbortController();
    activeRead.current = controller;
    setFromShortlist(showing);
    setItem(next);
    setTargets(null);
    setLoading(true);
    let context: ScheduleTargets = null;
    try {
      const response = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/library/schedule-context`, {
        signal: controller.signal,
        cache: "no-store",
      });
      if (response.ok) context = readScheduleTargets(await response.json());
    } catch {
      // The dialog shows its unavailable state; the Library stays usable.
    } finally {
      if (activeRead.current === controller && verifySelection()) {
        if (!controller.signal.aborted) setTargets(context);
        setLoading(false);
      }
    }
  }

  let status: string | null = null;
  if (waiting) status = "Checking suggestions…";
  else if (!current) status = "Suggestions need a completed account check.";
  else if (!picks.length) status = canReset ? "No picks left. Reset to start over." : "No picks on this page qualify without an override.";
  else if (showing && !spare) status = "No more alternatives on this page.";

  const suggestion = fromShortlist && item
    ? showing && picks.includes(item.id) ? "current" : "changed"
    : undefined;
  return <>
    {shortlistAccount && <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0 flex-1 basis-64 space-y-1">
        <h3 className="break-words font-semibold">Shortlist for {shortlistAccount}</h3>
        <p className="text-sm text-muted-foreground">Up to three picks from this page{current && " that can be scheduled now"}. We favor variety in source, category and format, then fewer uses in workspace rotation.</p>
        {showing && <p className="text-sm">Swap or dismiss without changing your Library. Schedule adds one extra Story at a time.</p>}
        {status && <p role="status" className="text-sm">{status}</p>}
      </div>
      <div className="flex flex-wrap gap-2">
        {canReset && <Button variant="outline" onClick={startOver} disabled={!current}>Reset</Button>}
        <Button ref={toggle} variant={showing ? "outline" : "default"} disabled={!showing && !picks.length}
          onClick={() => edits ? setExpanded(!showing) : startOver()}>
          {showing ? "Back to results" : "Show shortlist"}
        </Button>
      </div>
    </div>}
    <div ref={grid}>
      <MediaGridView items={items.map(withPastPostsName)} workspaceId={workspaceId} tz={tz} budget={budget}
        answers={answers} onSchedule={open} suggestions={showing ? { picks, controls } : undefined} />
    </div>
    <ScheduleDialog workspaceId={workspaceId} item={item} targets={targets} checkedAccountId={accountId}
      suggestion={suggestion}
      loadingTargets={loading} onClose={close} returnFocusTo={opener} />
  </>;
}

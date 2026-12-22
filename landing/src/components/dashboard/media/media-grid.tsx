"use client";

import { useContext, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { MediaCard } from "@/components/dashboard/media/media-card";
import { LibrarySelection } from "./library-selection";
import { readScheduleTargets, type ScheduleTargets } from "@/lib/library-schedule";
import { ScheduleDialog } from "@/components/dashboard/media/schedule-dialog";
import { pastPostsProvenance, withPastPostsName } from "@/lib/past-posts-media";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import { itemCheckCopy, type AccountCheck } from "@/lib/library-eligibility";
import { createLibraryPreviewBudget, type LibraryPreviewBudget } from "@/lib/library-previews";
import { formatInZone, instant } from "@/lib/zoned-dates";

export function MediaGridView({ items, workspaceId, tz, budget, answers, onSchedule }: {
  items: LibraryItem[];
  workspaceId: string;
  tz: string;
  budget: LibraryPreviewBudget;
  answers?: AccountCheck | null;
  onSchedule: (item: LibraryItem, opener: HTMLButtonElement) => void;
}) {
  // A group takes the place of its first visible slide. Group only inside the
  // server page and by both source and parent, without implying completeness.
  const groups: { key: string; slides: LibraryItem[]; carousel: boolean }[] = [];
  const byPost = new Map<string, (typeof groups)[number]>();
  for (const item of items) {
    const slide = pastPostsProvenance(item)?.slide;
    if (!slide || !item.source_id) {
      groups.push({ key: item.id, slides: [item], carousel: false });
      continue;
    }
    const key = `${workspaceId}:${item.source_id}:${slide.post_ref}`;
    let group = byPost.get(key);
    if (!group) {
      group = { key, slides: [], carousel: true };
      byPost.set(key, group);
      groups.push(group);
    }
    group.slides.push(item);
  }
  const cards = (item: LibraryItem) => <MediaCard key={item.id} {...{
    item, workspaceId, tz, onSchedule, previewBudget: budget,
  }} apiPublishing={null} check={answers && itemCheckCopy(answers, item.id)} />;
  const columns = "grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4";
  return <div className={columns}>
    {groups.map(({ key, slides, carousel }) => {
      if (!carousel) return cards(slides[0]);
      const original = pastPostsProvenance(slides[0])?.original_at;
      const day = original && !Number.isNaN(instant(original).getTime())
        ? formatInZone(original, tz, { month: "short", day: "numeric", year: "numeric" }) : null;
      return <section key={key} className="col-span-full space-y-2" aria-label="Instagram post slides">
        <h3 className="text-sm font-semibold">Instagram post slides on this page{day ? ` · ${day}` : ""}</h3>
        <div className={columns}>{slides.map(cards)}</div>
      </section>;
    })}
  </div>;
}

export function MediaGrid({ items, workspaceId, tz, accountId, answers }: {
  items: LibraryItem[]; workspaceId: string; tz: string;
  /** The account the page is checked for, and what it can do with the items. */
  accountId?: string; answers?: AccountCheck | null;
}) {
  const router = useRouter();
  const verifySelection = useContext(LibrarySelection);
  const [budget] = useState(createLibraryPreviewBudget);
  const [item, setItem] = useState<LibraryItem | null>(null);
  const [targets, setTargets] = useState<ScheduleTargets>(null);
  const [loading, setLoading] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const activeRead = useRef<AbortController | null>(null);

  useEffect(() => () => activeRead.current?.abort(), []);

  function close(scheduled: boolean) {
    activeRead.current?.abort();
    activeRead.current = null;
    setItem(null);
    // The planned item now waits on the account, so its answer has changed.
    if (scheduled && accountId) router.refresh();
  }

  async function open(next: LibraryItem, button: HTMLButtonElement) {
    if (!verifySelection()) return;
    opener.current = button;
    activeRead.current?.abort();
    const controller = new AbortController();
    activeRead.current = controller;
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

  return <>
    <MediaGridView items={items.map(withPastPostsName)} workspaceId={workspaceId} tz={tz} budget={budget} answers={answers} onSchedule={open} />
    <ScheduleDialog workspaceId={workspaceId} item={item} targets={targets} checkedAccountId={accountId}
      loadingTargets={loading} onClose={close} returnFocusTo={opener} />
  </>;
}

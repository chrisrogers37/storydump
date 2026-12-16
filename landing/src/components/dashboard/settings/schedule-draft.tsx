"use client";

import { createContext, useContext, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import type { WorkspaceConfig } from "@/lib/dashboard-payloads";

type ScheduleRead = Pick<
  WorkspaceConfig,
  "posts_per_day" | "posting_hours_start" | "posting_hours_end" | "tz"
>;
type Fields = Record<keyof ScheduleRead, string>;

function validZone(tz: unknown): tz is string {
  // Keep named zones (including aliases outside the picker's list). Some
  // runtimes also accept numeric offsets here, which are not named zones.
  if (typeof tz !== "string" || !/^[A-Za-z]/.test(tz)) return false;
  try {
    new Intl.DateTimeFormat("en", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

function inRange(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max;
}

function validNumbers(read: ScheduleRead) {
  return (
    inRange(read.posts_per_day, 1, 50) &&
    inRange(read.posting_hours_start, 0, 23) &&
    inRange(read.posting_hours_end, 0, 23)
  );
}

function readFields(read: ScheduleRead | null): Fields | null {
  if (!read || !validNumbers(read) || !validZone(read.tz)) return null;
  const { posts_per_day, posting_hours_start, posting_hours_end, tz } = read;
  return {
    posts_per_day: String(posts_per_day),
    posting_hours_start: String(posting_hours_start),
    posting_hours_end: String(posting_hours_end),
    tz,
  };
}

/** A blank hour must never become midnight. Keep incomplete input as text. */
function parseFields(fields: Fields | null) {
  if (!fields) return null;
  const { posts_per_day, posting_hours_start, posting_hours_end, tz } = fields;
  if (
    ![posts_per_day, posting_hours_start, posting_hours_end].every(
      (value) => typeof value === "string" && /^\d+$/.test(value),
    ) || !validZone(tz)
  ) return null;
  const schedule = {
    posts_per_day: Number(posts_per_day),
    posting_hours_start: Number(posting_hours_start),
    posting_hours_end: Number(posting_hours_end),
    tz,
  };
  return validNumbers(schedule) ? schedule : null;
}

function same(a: Fields, b: Fields) {
  return a.posts_per_day === b.posts_per_day &&
    a.posting_hours_start === b.posting_hours_start &&
    a.posting_hours_end === b.posting_hours_end &&
    a.tz === b.tz;
}

type Draft = {
  actorId: string;
  workspaceId: string;
  fields: Fields;
  // Once lost, only explicit review can establish another baseline. Even
  // seeing the original tuple again doesn't undo an intervening change.
  basedOn: Fields | null;
};

type Read = {
  actorId: string;
  workspaceId: string;
  editable: boolean | null;
  read: ScheduleRead | null;
};

function useEditor({ actorId, workspaceId, editable, read }: Read) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const current = readFields(read);
  const allowed = editable === true && typeof actorId === "string" && !!actorId.trim();
  const sameEditor = draft && draft.actorId === actorId && draft.workspaceId === workspaceId;
  // Reconcile during render, before the old fields or handlers can reach
  // the screen. A missing role hides the draft; a known loss of access drops it.
  if (draft && (!sameEditor || editable === false)) {
    setDraft(null);
  } else if (draft?.basedOn && (!allowed || !current || !same(draft.basedOn, current))) {
    setDraft({ ...draft, basedOn: null });
  }

  const visible = allowed && sameEditor && current ? draft : null;
  const fields = visible?.fields ?? current;
  const review = visible?.basedOn === null;
  // A delayed activation of an old button must not forward its closed-over
  // values after a refresh. Only the committed render may submit.
  const latest = useRef<(() => unknown) | null>(null);
  useLayoutEffect(() => {
    latest.current = submission;
    return () => { latest.current = null; };
  });

  function submission() {
    if (latest.current !== submission || !allowed || !current) return null;
    if (draft && (!sameEditor || !draft.basedOn || !same(draft.basedOn, current))) return null;
    return parseFields(fields);
  }

  function edit(next: Fields) {
    if (latest.current !== submission || !allowed || !current) return;
    setDraft(same(next, current) ? null : { actorId, workspaceId, fields: next, basedOn: current });
  }

  return {
    current,
    fields,
    dirty: !!visible,
    allowed,
    review,
    submission,
    preview: parseFields(fields),
    change: (patch: Partial<Fields>) => {
      if (fields && !review) edit({ ...fields, ...patch });
    },
    keep: () => {
      if (visible && review) edit(visible.fields);
    },
    reload: () => setDraft((previous) => previous === draft ? null : previous),
  };
}

const ScheduleContext = createContext<ReturnType<typeof useEditor> | null>(null);

/** Stays mounted across the page's shared unavailable view and tab changes. */
export function ScheduleDraftProvider({ children, ...props }: Read & { children: ReactNode }) {
  const editor = useEditor(props);
  return <ScheduleContext.Provider value={editor}>{children}</ScheduleContext.Provider>;
}

export function useScheduleDraft() {
  const editor = useContext(ScheduleContext);
  if (!editor) throw new Error("Missing schedule draft provider");
  return editor;
}

export function RetrySettings() {
  const router = useRouter();
  return <Button type="button" variant="outline" onClick={() => router.refresh()}>Try again</Button>;
}

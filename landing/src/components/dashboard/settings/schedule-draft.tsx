"use client";

import { createContext, useContext, useLayoutEffect, useRef, useState, useTransition, type ReactNode } from "react";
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

type Editor = { actorId: string; workspaceId: string };
type Attempt = Editor & { refusal: string | null };

type Draft = Editor & {
  fields: Fields;
  // Once lost, only explicit review can establish another baseline. Even
  // seeing the original tuple again doesn't undo an intervening change.
  basedOn: Fields | null;
};

type Read = Editor & {
  editable: boolean | null;
  read: ScheduleRead | null;
};

function useEditor({ actorId, workspaceId, editable, read }: Read) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  // Radix unmounts the tab on a switch. The write and its follow-up read
  // must hold the remounted controls for the whole transition.
  const [saving, startSave] = useTransition();
  const current = readFields(read);
  const allowed = editable === true && typeof actorId === "string" && !!actorId.trim();
  const sameEditor = (editor: Editor) =>
    editor.actorId === actorId && editor.workspaceId === workspaceId;
  // Reconcile during render, before the old fields or handlers can reach
  // the screen. A missing role hides the draft; a known loss of access drops it.
  if (attempt && (!sameEditor(attempt) || editable === false)) setAttempt(null);
  if (draft && (!sameEditor(draft) || editable === false)) {
    setDraft(null);
  } else if (draft?.basedOn && (!allowed || !current || !same(draft.basedOn, current))) {
    setDraft({ ...draft, basedOn: null });
  }

  const visible = allowed && draft && sameEditor(draft) && current ? draft : null;
  const fields = visible?.fields ?? current;
  const review = visible?.basedOn === null;

  // Compare the normalized values on the wire, so a draft like "07" can
  // match a saved 7. A matching tuple in another session has no receipt here.
  function savedKey(value: ScheduleRead) {
    return JSON.stringify([
      actorId, workspaceId, value.posts_per_day, value.posting_hours_start,
      value.posting_hours_end, value.tz,
    ]);
  }

  // A delayed activation of an old button must not forward its closed-over
  // values after a refresh. Only the committed render may submit.
  const latest = useRef<(() => unknown) | null>(null);
  useLayoutEffect(() => {
    latest.current = beginSave;
    return () => { latest.current = null; };
  });

  function beginSave() {
    if (latest.current !== beginSave || saving || !allowed || !current) return null;
    if (draft && (!sameEditor(draft) || !draft.basedOn || !same(draft.basedOn, current))) return null;
    const change = parseFields(fields);
    if (!change) return null;
    // Also close the gap before React commits the pending render.
    latest.current = null;
    // A refusal can arrive while the tab is unmounted. Only the attempt
    // that sent the command may receive it, even if the editor changes back.
    const pending = { actorId, workspaceId, refusal: null };
    setAttempt(pending);
    return {
      change,
      key: savedKey(change),
      refuse: (refusal: string) =>
        setAttempt((active) => active === pending ? { ...pending, refusal } : active),
    };
  }

  function edit(next: Fields) {
    if (latest.current !== beginSave || saving || !allowed || !current) return;
    setAttempt(null);
    setDraft(same(next, current) ? null : { actorId, workspaceId, fields: next, basedOn: current });
  }

  return {
    current,
    fields,
    allowed,
    review,
    saving,
    startSave,
    beginSave,
    refusal: allowed && attempt && sameEditor(attempt) ? attempt.refusal : null,
    currentKey: allowed && !draft && current && read ? savedKey(read) : null,
    hasDraft: visible !== null,
    preview: parseFields(fields),
    change: (patch: Partial<Fields>) => {
      if (fields && !review) edit({ ...fields, ...patch });
    },
    keep: () => {
      if (visible && review) edit(visible.fields);
    },
    reload: () => {
      if (latest.current !== beginSave || saving || !review) return;
      setAttempt(null);
      setDraft(null);
    },
    // Never discard a later edit or a review hold observed during the write.
    accepted: () => {
      setAttempt(null);
      setDraft((previous) => previous === draft ? null : previous);
    },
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

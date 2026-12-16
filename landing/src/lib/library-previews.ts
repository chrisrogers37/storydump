import { THUMBNAIL_TYPES } from "./thumbnails";

export type PreviewKind = "drive" | "instagram";
export const LIBRARY_PREVIEW_LIMIT = { total: 4, instagram: 2, first: 24, instagramFirst: 6, instagramRetries: 2, timeoutMs: 12000 };

type Job = {
  kind: PreviewKind;
  controller: AbortController;
  run(signal: AbortSignal): Promise<void>;
  started: boolean;
};

/** One tab's lane. An abort requests cancellation. Settlement alone frees a dispatched slot. */
export function createLibraryPreviewDispatcher() {
  const waiting: Job[] = [];
  let active = 0;
  let instagram = 0;

  function drain() {
    while (active < LIBRARY_PREVIEW_LIMIT.total) {
      const at = waiting.findIndex((job) => job.kind === "drive" || instagram < LIBRARY_PREVIEW_LIMIT.instagram);
      if (at < 0) break;
      const [job] = waiting.splice(at, 1);
      job.started = true;
      active += 1;
      if (job.kind === "instagram") instagram += 1;
      const deadline = setTimeout(() => job.controller.abort(), LIBRARY_PREVIEW_LIMIT.timeoutMs);
      void Promise.resolve().then(() => job.run(job.controller.signal)).catch(() => {
        // The tile reports a failed preview. Always release the active slot.
      }).finally(() => {
        clearTimeout(deadline);
        active -= 1;
        if (job.kind === "instagram") instagram -= 1;
        drain();
      });
    }
  }

  return (kind: PreviewKind, run: Job["run"]) => {
    const job: Job = { kind, run, controller: new AbortController(), started: false };
    waiting.push(job);
    drain();
    return {
      cancel(queuedOnly = false) {
        if (job.started) {
          if (!queuedOnly) job.controller.abort();
          return false;
        }
        const at = waiting.indexOf(job);
        if (at >= 0) waiting.splice(at, 1);
        return at >= 0;
      },
    };
  };
}

export const dispatchLibraryPreview = createLibraryPreviewDispatcher();

/** Keys are workspace-scoped, versioned thumbnail URLs. Only a dispatch spends an allowance. */
export function createLibraryPreviewBudget() {
  const started = new Set<string>();
  const retried = new Set<string>();
  let instagramFirst = 0;
  let instagramRetries = 0;
  let revision = 0;
  const listeners = new Set<() => void>();

  function available(key: string, kind: PreviewKind, retry: boolean) {
    if (retry) return started.has(key) && !retried.has(key)
      && (kind === "drive" || instagramRetries < LIBRARY_PREVIEW_LIMIT.instagramRetries);
    return !started.has(key) && started.size < LIBRARY_PREVIEW_LIMIT.first
      && (kind === "drive" || instagramFirst < LIBRARY_PREVIEW_LIMIT.instagramFirst);
  }

  return {
    available,
    snapshot: () => revision,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    claim(key: string, kind: PreviewKind, retry: boolean) {
      if (!available(key, kind, retry)) return false;
      if (retry) {
        retried.add(key);
        if (kind === "instagram") instagramRetries += 1;
      } else {
        started.add(key);
        if (kind === "instagram") instagramFirst += 1;
      }
      revision += 1;
      for (const listener of listeners) listener();
      return true;
    },
  };
}

export type LibraryPreviewBudget = ReturnType<typeof createLibraryPreviewBudget>;

/** Read one raster from the existing same-origin proxy. A data URL fits the existing img-src policy. */
export async function loadLibraryPreview(url: string, signal: AbortSignal): Promise<string> {
  const response = await fetch(url, { signal, credentials: "same-origin", redirect: "error" });
  const type = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (!response.ok || !type || !THUMBNAIL_TYPES.includes(type)) {
    await response.body?.cancel();
    throw new Error("Preview unavailable");
  }
  const bytes = await response.blob();
  if (signal.aborted || bytes.size > 2 * 1024 * 1024) throw new Error("Preview unavailable");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Preview unavailable"));
    reader.onload = () => typeof reader.result === "string" && !signal.aborted
      ? resolve(reader.result) : reject(new Error("Preview unavailable"));
    reader.readAsDataURL(bytes);
  });
}

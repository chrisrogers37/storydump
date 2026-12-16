import { expect, it, vi } from "vitest";
import { createLibraryPreviewBudget, createLibraryPreviewDispatcher, LIBRARY_PREVIEW_LIMIT } from "./library-previews";

it("bounds total and Instagram in-flight work across mounts until even aborted transports settle", async () => {
  vi.useFakeTimers();
  try {
    const dispatch = createLibraryPreviewDispatcher();
    const active = new Map<string, { signal: AbortSignal; finish: () => void }>();
    const add = (id: string, kind: "drive" | "instagram") => dispatch(kind, (signal) => new Promise<void>((finish) => {
      active.set(id, { signal, finish });
    }));
    const a = add("old-a", "instagram");
    add("old-b", "instagram");
    add("drive-a", "drive");
    add("drive-b", "drive");
    const cancelled = add("queued-cancelled", "drive");
    expect(cancelled.cancel(true)).toBe(true);
    add("new-workspace", "instagram");
    add("drive-c", "drive");
    await Promise.resolve();
    expect([...active.keys()]).toEqual(["old-a", "old-b", "drive-a", "drive-b"]);
    a.cancel();
    expect(active.get("old-a")?.signal.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(LIBRARY_PREVIEW_LIMIT.timeoutMs);
    expect(active.get("drive-a")?.signal.aborted).toBe(true);
    expect(active.has("new-workspace")).toBe(false);
    active.get("old-a")!.finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(active.has("new-workspace")).toBe(true);
    expect(active.has("drive-c")).toBe(false);
    active.get("drive-a")!.finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(active.has("drive-c")).toBe(true);
    expect(active.has("queued-cancelled")).toBe(false);
    for (const job of active.values()) job.finish();
    await vi.advanceTimersByTimeAsync(0);
  } finally {
    vi.useRealTimers();
  }
});

it("keeps the six Instagram and 24 total first attempts distinct from manual retries", () => {
  const scope = createLibraryPreviewBudget();
  for (let i = 0; i < 6; i++) expect(scope.claim(`ig-${i}`, "instagram", false)).toBe(true);
  expect(scope.claim("ig-6", "instagram", false)).toBe(false);
  expect(scope.claim("ig-0", "instagram", false)).toBe(false);
  expect(scope.claim("ig-0", "instagram", true)).toBe(true);
  expect(scope.claim("ig-0", "instagram", true)).toBe(false);
  expect(scope.claim("ig-1", "instagram", true)).toBe(true);
  expect(scope.claim("ig-2", "instagram", true)).toBe(false);
  for (let i = 0; i < 18; i++) expect(scope.claim(`drive-${i}`, "drive", false)).toBe(true);
  expect(scope.claim("drive-18", "drive", false)).toBe(false);
  expect(scope.claim("drive-0", "drive", true)).toBe(true);
  expect(scope.claim("drive-0", "drive", true)).toBe(false);
  expect(createLibraryPreviewBudget().claim("ig-0", "instagram", false)).toBe(true);
});

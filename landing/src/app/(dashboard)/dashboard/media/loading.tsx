import { Skeleton } from "@/components/ui/skeleton";

export default function MediaLoading() {
  return (
    <div role="status" aria-label="Loading Library" className="space-y-5">
      <div aria-hidden className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-10 w-full" />)}
      </div>
      <p>Loading Library…</p>
      <div aria-hidden className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-48 w-full" />)}
      </div>
    </div>
  );
}

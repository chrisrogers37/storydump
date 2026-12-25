import { LIBRARY_COLUMNS } from "@/components/dashboard/media/library-columns";
import { LibraryHeader } from "@/components/dashboard/page-headers";
import { Skeleton } from "@/components/ui/skeleton";

export default function MediaLoading() {
  return (
    <div className="space-y-6">
      <LibraryHeader />
      <div role="status" aria-label="Loading Library" className="space-y-5">
        {/* The page folds its filters into one button on a phone. */}
        <Skeleton className="h-9 w-28 rounded-full pointer-coarse:h-11 sm:hidden" />
        <div aria-hidden className="hidden grid-cols-2 gap-3 sm:grid xl:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-10 w-full" />)}
        </div>
        <p>Loading Library…</p>
        <div aria-hidden className={LIBRARY_COLUMNS}>
          {Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-112 w-full rounded-xl" />)}
        </div>
      </div>
    </div>
  );
}

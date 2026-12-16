import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { SETTINGS_SECTIONS } from "@/lib/settings-sections";
import { SettingsHeader } from "@/components/dashboard/page-headers";

export default function SettingsLoading() {
  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <SettingsHeader />

      <div className="flex gap-3 sm:gap-7">
        {Object.keys(SETTINGS_SECTIONS).map(section => <Skeleton key={section} className="h-12 flex-1 sm:max-w-28" />)}
      </div>

      {/* Settings cards */}
      <div className="space-y-6">
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-36" />
            <Skeleton className="h-3 w-64 mt-1" />
          </CardHeader>
          <CardContent className="space-y-4">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="flex items-center justify-between">
                <div className="space-y-1">
                  <Skeleton className="h-4 w-32" />
                  <Skeleton className="h-3 w-48" />
                </div>
                <Skeleton className="h-5 w-9 rounded-full" />
              </div>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-40" />
          </CardHeader>
          <CardContent className="space-y-4">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="flex items-center gap-4">
                <Skeleton className="h-9 w-full" />
              </div>
            ))}
            <Skeleton className="h-9 w-24" />
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

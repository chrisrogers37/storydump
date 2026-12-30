import { PageHeader } from "@/design/page-header";

/* Each header is shared by its page and that page's loading.tsx, so the
 * placeholder's line under the title wraps exactly as the page's does. The
 * Overview keeps PageHeaderSkeleton: dashboard/loading.tsx also stands in for
 * other routes, so it must not show the Overview's words, and its one short
 * line doesn't wrap. */

export function SettingsHeader() {
  return (
    <h1 className="page-title text-3xl sm:text-4xl">Settings</h1>
  );
}

/** `tz` is the zone's name, or the placeholder's stand-in for it. */
export function QueueHeader({ tz }: { tz: React.ReactNode }) {
  return (
    <PageHeader
      title="Queue"
      description={
        <>
          Stories in progress, in slot order. {tz == null
            ? "The workspace time zone could not be confirmed."
            : <>Workspace time uses {tz}.</>}
        </>
      }
    />
  );
}

// These two headers also supply a route title during streaming. React hoists
// the title to <head>; the media layout clears the inherited Dashboard title.
export function LibraryHeader() {
  return (
    <>
      <title>Library</title>
      <PageHeader title="Library" description="Find media and plan a Story." />
    </>
  );
}

export function CalendarHeader({ action }: { action?: React.ReactNode }) {
  return (
    <>
      <title>Calendar</title>
      <PageHeader
        title="Calendar"
        action={action}
        description="See planned Stories, repeats, and regular times."
      />
    </>
  );
}

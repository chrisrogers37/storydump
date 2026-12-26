"use client";

import { useOptimistic, useTransition } from "react";
import { useRouter } from "next/navigation";
import { ChevronDown } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { calendarHref, type Month } from "@/lib/calendar-month";
import { cn } from "@/lib/utils";

/** An Instagram account the Calendar can show on its own. */
export type CalendarAccount = { id: string; name: string };

/**
 * Whose month the Calendar shows: every account's, or one's. The choice lives
 * in the address, as the Library's account does, so a reload, Back and a shared
 * link keep it. The month and the day that are open stay open.
 */
export function CalendarAccountSelect({
  accounts,
  account,
  month,
  day,
}: {
  accounts: CalendarAccount[];
  /** The id of the account on screen, or null for all of them. */
  account: string | null;
  month: Month;
  day: string | null;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  // The one on screen, or the one just chosen while its month is on the way.
  const [shown, setShown] = useOptimistic(account ?? "");

  function choose(id: string) {
    startTransition(() => {
      setShown(id);
      router.push(calendarHref(month, id || null) + (day ? `&day=${day}` : ""), { scroll: false });
    });
  }

  return (
    // A finger's 44px, without making the title's line higher. As wide as the
    // name it shows, where the browser can, else as its longest one.
    <div className="relative min-w-0 pointer-coarse:-my-1">
      <select
        aria-label="Instagram account"
        aria-busy={pending}
        value={shown}
        onChange={(event) => choose(event.target.value)}
        className={cn(
          buttonVariants({ variant: "outline" }),
          "field-sizing-content w-full max-w-60 appearance-none truncate pr-9 text-base font-medium sm:text-sm",
        )}
      >
        <option value="">All accounts</option>
        {accounts.map(({ id, name }) => (
          <option key={id} value={id}>{name}</option>
        ))}
      </select>
      <ChevronDown
        className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
    </div>
  );
}

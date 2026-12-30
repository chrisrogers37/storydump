"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type MouseEvent, type SyntheticEvent } from "react";
import Link from "next/link";
import { ChevronDown, X } from "lucide-react";
import { LIBRARY_ENTRY_KEY } from "./library-history";
import { LibrarySelection } from "./library-selection";
import { emptyLibrary } from "@/lib/past-posts-media";
import { Button } from "@/components/ui/button";
import { MediaGrid } from "./media-grid";
import { accountChoiceLabel, plannableAccounts } from "./schedule-dialog";
import { destinationName } from "@/lib/destination";
import { libraryCoverage, sourceAccountName } from "@/lib/library-coverage";
import { pageCheckCopy, type AccountCheck, type ItemEligibility } from "@/lib/library-eligibility";
import type { ScheduleAccount } from "@/lib/library-schedule";
import type { LibraryOptions, LibraryPage, LibrarySource } from "@/lib/dashboard-payloads";
import {
  civilDate, filtersFromForm, isPreviousLibraryVisit, libraryHref,
  LIBRARY_CURSOR_REFUSED, LIBRARY_LENGTH_COPY, LIBRARY_PATH, LIBRARY_READ_TIMEOUT, LIBRARY_URL_MAX,
  type LibraryFilters, type LibraryQuery,
} from "@/lib/library-query";
import { cn } from "@/lib/utils";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import { formatCalendarDate } from "@/lib/zoned-dates";
import type { TargetResult } from "@/lib/target-api";

const PENDING_HISTORY_KEY = "storydump.library.next";
// On a phone 44px to tap, and 16px text, below which an iPhone zooms in on a field.
const fieldClass = "min-h-11 min-w-0 w-full rounded-md border border-input bg-background px-2 py-2 text-base sm:min-h-0 sm:text-sm";
type Entry = { workspaceId: string; canGoBack: boolean };

/** The words of the form's choices. A filter in use goes by the same ones. */
const CHOICES = {
  provider: { instagram_past_posts: "Instagram past posts", gdrive: "Google Drive" },
  kind: { image: "Photo", video: "Video" },
  date: { original: "Original post", added: "Added to Library", unknown: "Original date unavailable (Instagram)" },
  use: { workspace_unused: "None recorded", workspace_used: "Used in rotation", workspace_rejected: "Rejected" },
};
const UNKNOWN_SOURCE = "Selected source (details unavailable)";
const UNKNOWN_ACCOUNT = "Selected account (details unavailable)";
const USABLE_ONLY = "Show only what this account can use now";

function choices(words: Record<string, string>) {
  return Object.entries(words).map(([value, word]) => <option key={value} value={value}>{word}</option>);
}

function sourceLabel({ label, provider, status, coverage }: LibrarySource) {
  const trouble = status === "off" ? " · Off" : status === "unavailable" ? " · Unavailable"
    : coverage === "paused" ? " · Paused" : status === "unknown" ? " · Status unknown" : "";
  return `${label} · ${provider === "gdrive" ? "Drive" : "Instagram"}${trouble}`;
}

/** Every filter in use by name, with the address that is left once it is taken away. */
function appliedFilters(filters: LibraryFilters, options: LibraryOptions | null, accounts: ScheduleAccount[]) {
  const { provider, source, kind, category, date, from, to, use, account, show } = filters;
  // An address can carry anything. What isn't one of the choices goes by its value.
  const word = (words: Record<string, string>, value: string) => Object.hasOwn(words, value) ? words[value] : value;
  const day = (value: string) => civilDate(value)
    ? formatCalendarDate(value, { month: "short", day: "numeric", year: "numeric" }) : value;
  const listed = options?.sources.find(({ id }) => id === source);
  const chosen = accounts.find(({ id }) => id === account);
  const named: [name: string | undefined, without: LibraryFilters][] = [
    [provider && word(CHOICES.provider, provider), { provider: undefined }],
    [source && (listed ? sourceLabel(listed) : UNKNOWN_SOURCE), { source: undefined }],
    [kind && word(CHOICES.kind, kind), { kind: undefined }],
    [category && `Category · ${category}`, { category: undefined }],
    [[date && word(CHOICES.date, date), from && `From ${day(from)}`, to && `Before ${day(to)}`].filter(Boolean).join(" · "),
      { date: undefined, from: undefined, to: undefined }],
    [use && `Workspace rotation · ${word(CHOICES.use, use)}`, { use: undefined }],
    // Only an account can use something, so `show` goes with it.
    [account && (chosen ? accountChoiceLabel(chosen) : UNKNOWN_ACCOUNT), { account: undefined, show: undefined }],
    [show && USABLE_ONLY, { show: undefined }],
  ];
  return named.filter(([name]) => name).map(([name, without]) => ({ name, href: libraryHref({ ...filters, ...without }) }));
}

function LibraryFiltersForm({ filters, invalid, options, accounts, accountId, onAccount }: {
  filters: LibraryFilters; invalid: boolean; options: LibraryOptions | null; accounts: ScheduleAccount[] | null;
  accountId: string; onAccount: (id: string) => void;
}) {
  const [mode, setMode] = useState(filters.date ?? "");
  const [error, setError] = useState<string | null>(null);
  // Folded on a phone only: a wide screen shows the form whatever this says.
  // A form in use counts as open, so turning a phone upright does not hide it.
  const [open, setOpen] = useState(false);
  const formId = useId();
  const dates = mode === "original" || mode === "added";
  const currentSource = filters.source;
  const sourceListed = options?.sources.some(({ id }) => id === currentSource);
  const plannable = plannableAccounts(accounts ?? []);
  const accountListed = plannable.some(({ id }) => id === filters.account);
  const applied = appliedFilters(filters, options, accounts ?? []);
  function toggle() {
    // The shortlist goes by the account picked in the form. Folded, that is the one in the address again.
    if (open) onAccount(filters.account ?? "");
    setOpen(!open);
  }
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = filtersFromForm(new FormData(event.currentTarget));
    if (next.error) {
      setError(next.error === "length" ? LIBRARY_LENGTH_COPY : "Check the filter values and date range.");
      return;
    }
    window.location.assign(libraryHref(next.filters));
  }
  return <>
  {/* What is set can be seen and taken away without opening the form. */}
  <div className="flex flex-wrap gap-2 sm:hidden">
    <Button type="button" variant="outline" aria-expanded={open} aria-controls={formId} onClick={toggle}>
      {applied.length ? `Filters: ${applied.length} set` : "Filters"}
      <ChevronDown aria-hidden className={open ? "rotate-180" : undefined} />
    </Button>
    {!open && applied.map(({ name, href }) => <Button key={href} asChild variant="secondary" className="h-auto max-w-full text-left whitespace-normal">
      <a href={href}>
        <span className="sr-only">Clear filter: </span>
        <span className="line-clamp-2 [overflow-wrap:anywhere]">{name}</span>
        <X aria-hidden />
      </a>
    </Button>)}
    {!open && (invalid || applied.length > 1) && <Button asChild variant="link"><a href={LIBRARY_PATH}>Clear filters</a></Button>}
  </div>
  <form id={formId} action={LIBRARY_PATH} method="get" onSubmit={apply} onFocusCapture={() => setOpen(true)} onChangeCapture={() => setOpen(true)}
    className={cn("space-y-3 sm:block", !open && "hidden")}>
    <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
      <label className="space-y-1 text-sm">Provider
        <select className={fieldClass} name="provider" defaultValue={filters.provider ?? ""}>
          <option value="">All providers</option>{choices(CHOICES.provider)}
        </select>
      </label>
      <label className="space-y-1 text-sm">Source
        <select className={fieldClass} name="source" defaultValue={currentSource ?? ""}>
          <option value="">All sources</option>
          {currentSource && !sourceListed && <option value={currentSource}>{UNKNOWN_SOURCE}</option>}
          {options?.sources.map((source) => <option key={source.id} value={source.id}>{sourceLabel(source)}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-sm">Media kind
        <select className={fieldClass} name="kind" defaultValue={filters.kind ?? ""}>
          <option value="">All kinds</option>{choices(CHOICES.kind)}
        </select>
      </label>
      <label className="space-y-1 text-sm">Exact category
        <input className={fieldClass} name="category" list="library-categories" defaultValue={filters.category ?? ""} placeholder="Any category" />
        <datalist id="library-categories">
          {options?.categories.map((value) => <option value={value} key={value} />)}
        </datalist>
      </label>
      <label className="space-y-1 text-sm">Date
        <select className={fieldClass} name="date" value={mode} onChange={(event) => setMode(event.target.value)}>
          <option value="">Any date</option>{choices(CHOICES.date)}
        </select>
      </label>
      <label className="space-y-1 text-sm">From (inclusive)
        <input className={fieldClass} name="from" type="date" disabled={!dates} defaultValue={filters.from ?? ""} />
      </label>
      <label className="space-y-1 text-sm">Before (exclusive)
        <input className={fieldClass} name="to" type="date" disabled={!dates} defaultValue={filters.to ?? ""} />
      </label>
      <label className="space-y-1 text-sm">Workspace rotation
        <select className={fieldClass} name="use" defaultValue={filters.use ?? ""}>
          <option value="">Any rotation use</option>{choices(CHOICES.use)}
        </select>
      </label>
    </div>
    <label className="block space-y-1 text-sm sm:max-w-sm">Account
      <select className={fieldClass} name="account" value={accountId} onChange={(event) => onAccount(event.target.value)}>
        <option value="">No account</option>
        {filters.account && !accountListed && <option value={filters.account}>{UNKNOWN_ACCOUNT}</option>}
        {plannable.map((account) => <option key={account.id} value={account.id}>{accountChoiceLabel(account)}</option>)}
      </select>
    </label>
    <label className="flex min-h-11 items-center gap-2 text-sm has-disabled:text-muted-foreground sm:min-h-0">
      <input type="checkbox" name="show" value="usable" disabled={!accountId} defaultChecked={!!filters.show} />
      {USABLE_ONLY}
    </label>
    <p className="text-xs text-muted-foreground">Choose an account and apply filters to check items and see suggestions. Tick the box to hide what it can’t use.</p>
    {!accounts && <p role="status" className="text-sm text-muted-foreground">Account choices could not be loaded.</p>}
    {filters.limit && <input type="hidden" name="limit" value={filters.limit} />}
    <p className="text-xs text-muted-foreground">Dates use the workspace calendar. Drive items can be filtered by Added. Test runs count toward rotation use.</p>
    {!options && <p role="status" className="text-sm text-muted-foreground">Source and category choices could not be loaded. You can still type an exact category.</p>}
    {options && (options.sources_truncated || options.categories_truncated) && <p className="text-sm text-muted-foreground">
      {options.sources_truncated ? "Some sources are missing from the picker. " : ""}
      {options.categories_truncated ? "Some categories are missing from the suggestions. Type an exact category to filter." : ""}
    </p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <Button type="submit">Apply filters</Button>
      <Button asChild variant="outline"><a href={LIBRARY_PATH}>Clear filters</a></Button>
    </div>
  </form>
  </>;
}

function EmptyLibrary({ options }: { options: LibraryOptions | null }) {
  const sources = options && !options.sources_truncated && !options.categories_truncated ? options.sources : null;
  if (sources?.length === 0) {
    return <p>
      No sources connected.{" "}
      <Link href="/dashboard/settings?tab=accounts" prefetch={false} className="underline">Check Instagram options</Link> or{" "}
      <Link href="/dashboard/settings?tab=integrations" prefetch={false} className="underline">Set up Google Drive</Link>.
    </p>;
  }
  const instagram = sources?.filter((source) => source.provider === "instagram_past_posts");
  const known = sources?.every(({ status }) => status === "connected" || status === "off");
  // Even a complete picker lists sources only. Drive rows cannot establish Instagram capability.
  const pastPosts = !known || !instagram?.length ? "unknown"
    : instagram.every(({ status }) => status === "off") ? "off"
    // This page has no item and no filter, so posts that were all read left nothing.
    : instagram.every(({ coverage }) => coverage === "complete") ? "none" : "on";
  const folders = sources?.filter((source) => source.provider === "gdrive") ?? [];
  // A folder syncs while it is Off in Posting mix too, so its `coverage` decides and not its status.
  const waiting = pastPosts !== "on" && folders.some(({ coverage }) => coverage === "not_synced");
  const who = instagram?.length === 1 ? `${sourceAccountName(instagram[0])} has` : "Your Instagram accounts have";
  const empty = emptyLibrary(waiting ? "drive-waiting" : pastPosts, folders.length > 0, who);
  return <p>
    No indexed items are available yet. {empty.description}{" "}
    <Link href={empty.action.href} prefetch={false} className="underline">{empty.action.label}</Link>
  </p>;
}

/**
 * What the chosen account can do with the page's items. The check settles after
 * the results have drawn, and a page read again (a toggle, a planned Story) keeps
 * the last answers until the new ones come. So state and not `use`: a refresh is
 * a transition, which `use` would keep waiting for its answers.
 */
function useAccountCheck(check: Promise<AccountCheck> | null, account?: string) {
  const [read, setRead] = useState<{ check: typeof check; account?: string; answers: AccountCheck }>();
  useEffect(() => {
    let current = true;
    const settle = (answers: AccountCheck) => { if (current) setRead({ check, account, answers }); };
    check?.then(settle, () => settle("unread"));
    return () => { current = false; };
  }, [check, account]);
  // Ordinary cards keep their last answer during a refresh. Suggestions wait
  // for this exact read, even when all the same item IDs are still present.
  return {
    answers: check && (read && read.account === account ? read.answers : "pending" as const),
    current: read?.check === check && read?.account === account,
  };
}

export function LibraryView({ query, page, options, accounts, check, usable, workspaceId }: {
  query: LibraryQuery; page: TargetResult<LibraryPage> | null; options: LibraryOptions | null; workspaceId: string;
  accounts: ScheduleAccount[] | null;
  /** What the chosen account can do with the page's items, still in flight; null when there is nothing to check. */
  check: Promise<AccountCheck> | null;
  /** The same, as it came with a page that lists only what the account can use; null for any other page. */
  usable: Record<string, ItemEligibility> | null;
}) {
  const result = page?.ok ? page.data : null;
  const { filters, cursor } = query;
  const first = result?.first;
  const [previous, setPrevious] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const canonical = libraryHref(filters, cursor ?? first);
  const urlIsSafe = canonical.length <= LIBRARY_URL_MAX;
  const next = result?.next ? libraryHref(filters, result.next) : null;
  const [draftAccount, setDraftAccount] = useState(filters.account ?? "");
  const checkAnswers = useAccountCheck(check, filters.account);
  const answers = usable ?? checkAnswers.answers;
  const coverage = libraryCoverage(options, filters);

  // An item that leaves the page, as one just planned does when only usable items
  // are shown, takes the focus with it. The results take it over.
  const focused = useRef<Element | null>(null);
  useEffect(() => {
    if (focused.current?.isConnected === false && document.activeElement === document.body) heading.current?.focus();
  }, [page]);

  const [changedWorkspace, setChangedWorkspace] = useState(false);
  const verifySelection = useCallback(() => {
    if (isSelectedWorkspace(document.cookie, workspaceId)) return true;
    setChangedWorkspace(true);
    return false;
  }, [workspaceId]);

  // A response or a hidden route can outlive the preference it was read for.
  // The ref reattaches before paint when React reveals a route after Back.
  const attach = useCallback((node: HTMLDivElement | null) => {
    if (node && !verifySelection()) node.hidden = true;
  }, [verifySelection]);

  useLayoutEffect(() => {
    function hide(event: PageTransitionEvent) {
      if (event.persisted) document.documentElement.style.visibility = "hidden";
    }
    function restore(event: PageTransitionEvent) {
      if (!event.persisted) return;
      if (verifySelection()) window.location.reload();
      else document.documentElement.style.visibility = "";
    }
    function visible() {
      if (document.visibilityState === "visible") verifySelection();
    }
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", restore);
    window.addEventListener("popstate", verifySelection);
    window.addEventListener("focus", visible);
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", restore);
      window.removeEventListener("popstate", verifySelection);
      window.removeEventListener("focus", visible);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [verifySelection]);

  useEffect(() => {
    if (!first || !urlIsSafe || changedWorkspace) return;
    // Let the App Router install its history wrapper first. It supplies its
    // own markers. Copying them ourselves skips the router's URL update.
    let active = true;
    queueMicrotask(() => {
      if (!active || window.location.pathname !== LIBRARY_PATH || !verifySelection()) return;
      const prior = window.history.state?.[LIBRARY_ENTRY_KEY] as Entry | undefined;
      let arrivedFromNext = false;
      try {
        arrivedFromNext = sessionStorage.getItem(PENDING_HISTORY_KEY) === `${workspaceId}${canonical}`;
        sessionStorage.removeItem(PENDING_HISTORY_KEY);
      } catch { /* Paging remains usable when history metadata cannot be stored. */ }
      const fromPrevious = isPreviousLibraryVisit(document.referrer, canonical, libraryHref(filters, first), window.location.origin);
      const canGoBack = arrivedFromNext || fromPrevious || (prior?.workspaceId === workspaceId && prior.canGoBack === true);
      const updateUrl = location.pathname + location.search !== canonical;
      if (updateUrl || prior?.workspaceId !== workspaceId || prior.canGoBack !== canGoBack) {
        window.history.replaceState({ [LIBRARY_ENTRY_KEY]: { workspaceId, canGoBack } }, "", updateUrl ? canonical : undefined);
      }
      setPrevious(canGoBack);
      if (arrivedFromNext || fromPrevious) heading.current?.focus();
    });
    return () => { active = false; };
  }, [canonical, changedWorkspace, filters, first, urlIsSafe, verifySelection, workspaceId]);

  if (changedWorkspace) return <p role="alert">Your workspace changed. <a href="/workspaces" className="underline">Choose workspace</a></p>;

  function checkAction(event: SyntheticEvent) {
    if (verifySelection()) return;
    event.preventDefault();
    event.stopPropagation();
  }

  function rememberNext(event: MouseEvent<HTMLAnchorElement>, url: string) {
    if (event.button !== 0 || event.ctrlKey || event.altKey || event.shiftKey || event.metaKey) return;
    try { sessionStorage.setItem(PENDING_HISTORY_KEY, `${workspaceId}${url}`); } catch { /* Direct entry still works. */ }
  }

  const failure = !page?.ok ? page : null;
  const resetCursor = query.error === "cursor" || failure?.error === LIBRARY_CURSOR_REFUSED;
  const invalidFilters = query.error === "filters" || query.error === "length" || failure?.status === 414;
  const filtered = Object.entries(filters).some(([key, value]) => key !== "limit" && key !== "account" && value);
  const checked = accounts?.find(({ id }) => id === filters.account);
  const accountName = checked ? destinationName(checked) : "the selected account";
  const changed = result && cursor && cursor !== first && result.items.length === 0;
  const empty = result && !result.items.length && !changed && !filtered && <EmptyLibrary options={options} />;
  return <LibrarySelection.Provider value={verifySelection}>
    <div ref={attach} className="space-y-5" onClickCapture={checkAction} onSubmitCapture={checkAction}
      onFocusCapture={(event) => { focused.current = event.target; }}>
      {/* On a phone the way on from an empty Library comes first, for the eye and for the keyboard.
          A wide screen keeps it under the results. */}
      {empty && <div className="sm:hidden [&_a]:inline-flex [&_a]:min-h-11 [&_a]:items-center">{empty}</div>}
      <LibraryFiltersForm filters={filters} invalid={invalidFilters} options={options} accounts={accounts}
        accountId={draftAccount} onAccount={setDraftAccount} />
      <div className="space-y-1">
        <h2 ref={heading} tabIndex={-1} className="text-lg font-semibold">Library results</h2>
        <p className="text-sm text-muted-foreground">{["Indexed items only", coverage.summary, result?.workspace_tz].filter(Boolean).join(" · ")}</p>
        {coverage.lines.map((line, i) => <p key={i} className="text-sm">{line}</p>)}
        {result && <p role="status" className="text-sm">{result.items.length} {result.items.length === 1 ? "item" : "items"} on this page.</p>}
        {answers && !!result?.items.length && <p role="status" className="text-sm">{pageCheckCopy(answers, accountName)}</p>}
      </div>
      {result ? (
        result.items.length ? <MediaGrid key={filters.account} items={result.items} workspaceId={workspaceId} tz={result.workspace_tz}
          accountId={filters.account} answers={answers}
          shortlistAccount={checked && draftAccount === checked.id && plannableAccounts([checked]).length
            ? accountChoiceLabel(checked) : undefined}
          checking={!!check && !checkAnswers.current} />
          : changed ? <p>Results changed. Restart with these filters.</p>
          : filters.show ? <p>Nothing that matches can be scheduled on {accountName} now.</p>
          : filtered ? <p>No indexed items match these filters.</p>
          : <div className="hidden sm:block">{empty}</div>
      ) : <p role="alert">{resetCursor ? "This Library page has expired or the search changed. Restart with the current filters."
        : invalidFilters ? query.error === "filters" ? "Check the filter values and date range." : LIBRARY_LENGTH_COPY
        : failure?.status === 404 && filters.show ? filters.source
          ? "The selected source, account or workspace is unavailable. Clear the source, choose another account or check workspace access."
          : pageCheckCopy("account", accountName)
        : failure?.status === 404 && filters.source ? "The selected source or workspace is unavailable. Clear the source or check workspace access."
        : failure?.error === LIBRARY_READ_TIMEOUT && filters.show ? `Checking what ${accountName} can use took too long, so nothing is shown.`
        : "Your Library could not be loaded. Retry to check again."}</p>}
      <nav aria-label="Library pages" className="flex flex-wrap items-center gap-3">
        {previous && <Button variant="outline" onClick={() => window.history.back()}>Previous</Button>}
        {next && next.length <= LIBRARY_URL_MAX && <Button asChild>
          {/* Native navigation re-authorizes instead of restoring a client route cache. */}
          <a href={next} onClick={(event) => rememberNext(event, next)}>Next</a>
        </Button>}
        {next && next.length > LIBRARY_URL_MAX && <p className="text-sm">{LIBRARY_LENGTH_COPY}</p>}
        {result && <Button asChild variant="outline"><a href={urlIsSafe ? canonical : libraryHref(filters, cursor)}>Refresh this page</a></Button>}
        {(result || resetCursor) && <Button asChild variant="outline"><a href={libraryHref(filters)}>Restart results</a></Button>}
        {!result && !resetCursor && !invalidFilters && <Button asChild variant="outline"><a href={libraryHref(filters, cursor)}>Retry</a></Button>}
        {filters.show && !result?.items.length && !resetCursor && !invalidFilters && <Button asChild variant="outline">
          <a href={libraryHref({ ...filters, show: undefined })}>Show all items</a>
        </Button>}
      </nav>
    </div>
  </LibrarySelection.Provider>;
}

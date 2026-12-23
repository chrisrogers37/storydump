"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type MouseEvent, type SyntheticEvent } from "react";
import Link from "next/link";
import { LIBRARY_ENTRY_KEY } from "./library-history";
import { LibrarySelection } from "./library-selection";
import { emptyLibrary } from "@/lib/past-posts-media";
import { Button } from "@/components/ui/button";
import { MediaGrid } from "./media-grid";
import { accountChoiceLabel, plannableAccounts } from "./schedule-dialog";
import { destinationName } from "@/lib/destination";
import { libraryCoverage } from "@/lib/library-coverage";
import { pageCheckCopy, type AccountCheck, type ItemEligibility } from "@/lib/library-eligibility";
import type { ScheduleAccount } from "@/lib/library-schedule";
import type { LibraryOptions, LibraryPage } from "@/lib/dashboard-payloads";
import {
  filtersFromForm, isPreviousLibraryVisit, libraryHref,
  LIBRARY_CURSOR_REFUSED, LIBRARY_LENGTH_COPY, LIBRARY_PATH, LIBRARY_READ_TIMEOUT, LIBRARY_URL_MAX,
  type LibraryFilters, type LibraryQuery,
} from "@/lib/library-query";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import type { TargetResult } from "@/lib/target-api";

const PENDING_HISTORY_KEY = "storydump.library.next";
const fieldClass = "min-w-0 w-full rounded-md border border-input bg-background px-2 py-2 text-sm";
type Entry = { workspaceId: string; canGoBack: boolean };

function LibraryFiltersForm({ filters, options, accounts, accountId, onAccount }: {
  filters: LibraryFilters; options: LibraryOptions | null; accounts: ScheduleAccount[] | null;
  accountId: string; onAccount: (id: string) => void;
}) {
  const [mode, setMode] = useState(filters.date ?? "");
  const [error, setError] = useState<string | null>(null);
  const dates = mode === "original" || mode === "added";
  const currentSource = filters.source;
  const sourceListed = options?.sources.some(({ id }) => id === currentSource);
  const plannable = plannableAccounts(accounts ?? []);
  const accountListed = plannable.some(({ id }) => id === filters.account);
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = filtersFromForm(new FormData(event.currentTarget));
    if (next.error) {
      setError(next.error === "length" ? LIBRARY_LENGTH_COPY : "Check the filter values and date range.");
      return;
    }
    window.location.assign(libraryHref(next.filters));
  }
  return <form action={LIBRARY_PATH} method="get" onSubmit={apply} className="space-y-3">
    <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
      <label className="space-y-1 text-sm">Provider
        <select className={fieldClass} name="provider" defaultValue={filters.provider ?? ""}>
          <option value="">All providers</option><option value="instagram_past_posts">Instagram past posts</option><option value="gdrive">Google Drive</option>
        </select>
      </label>
      <label className="space-y-1 text-sm">Source
        <select className={fieldClass} name="source" defaultValue={currentSource ?? ""}>
          <option value="">All sources</option>
          {currentSource && !sourceListed && <option value={currentSource}>Selected source (details unavailable)</option>}
          {options?.sources.map((source) => <option key={source.id} value={source.id}>
            {source.label} · {source.provider === "gdrive" ? "Drive" : "Instagram"}{source.status === "off" ? " · Off" : source.status === "unavailable" ? " · Unavailable" : source.coverage === "paused" ? " · Paused" : source.status === "unknown" ? " · Status unknown" : ""}
          </option>)}
        </select>
      </label>
      <label className="space-y-1 text-sm">Media kind
        <select className={fieldClass} name="kind" defaultValue={filters.kind ?? ""}>
          <option value="">All kinds</option><option value="image">Photo</option><option value="video">Video</option>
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
          <option value="">Any date</option><option value="original">Original post</option><option value="added">Added to Library</option>
          <option value="unknown">Original date unavailable (Instagram)</option>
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
          <option value="">Any rotation use</option><option value="workspace_unused">None recorded</option><option value="workspace_used">Used in rotation</option>
        </select>
      </label>
    </div>
    <label className="block space-y-1 text-sm sm:max-w-sm">Account
      <select className={fieldClass} name="account" value={accountId} onChange={(event) => onAccount(event.target.value)}>
        <option value="">No account</option>
        {filters.account && !accountListed && <option value={filters.account}>Selected account (details unavailable)</option>}
        {plannable.map((account) => <option key={account.id} value={account.id}>{accountChoiceLabel(account)}</option>)}
      </select>
    </label>
    <label className="flex items-center gap-2 text-sm has-disabled:text-muted-foreground">
      <input type="checkbox" name="show" value="usable" disabled={!accountId} defaultChecked={!!filters.show} />
      Show only what this account can use now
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
  </form>;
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
  const empty = emptyLibrary(!known || !instagram?.length ? "unknown"
    : instagram.every(({ status }) => status === "off") ? "off" : "on");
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
  return <LibrarySelection.Provider value={verifySelection}>
    <div ref={attach} className="space-y-5" onClickCapture={checkAction} onSubmitCapture={checkAction}
      onFocusCapture={(event) => { focused.current = event.target; }}>
      <LibraryFiltersForm filters={filters} options={options} accounts={accounts}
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
          : <EmptyLibrary options={options} />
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

export const LIBRARY_PATH = "/dashboard/media";
export const CATEGORY_MAX = 4096;
export const LIBRARY_URL_MAX = 6500;
/** The two API codes the Library page has a sentence for: a page link the API can't continue from, and a read that ran out of time. */
export const LIBRARY_CURSOR_REFUSED = "invalid_library_cursor";
export const LIBRARY_READ_TIMEOUT = "library_read_timeout";

type SearchParams = Record<string, string | string[] | undefined>;
const fields = ["provider", "source", "kind", "category", "date", "from", "to", "use", "account", "show", "limit"] as const;
type Field = (typeof fields)[number];
export type LibraryFilters = Partial<Record<Field, string>>;
export type LibraryQuery = { filters: LibraryFilters; cursor?: string; error?: "cursor" | "filters" | "length" };

const options = {
  provider: ["gdrive", "instagram_past_posts"],
  kind: ["image", "video"],
  date: ["original", "added", "unknown"],
  use: ["workspace_unused", "workspace_used", "workspace_rejected"],
  // Only what the chosen account can use.
  show: ["usable"],
};

/** Whether this is a day that exists, as `YYYY-MM-DD`. */
export function civilDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

export function readLibraryQuery(params: SearchParams): LibraryQuery {
  const filters: LibraryFilters = {};
  let invalid = false;
  for (const field of fields) {
    const value = params[field];
    if (Array.isArray(value)) { invalid = true; continue; }
    if (!value) continue;
    filters[field] = value;
    if (field in options && !(options[field as keyof typeof options] as readonly string[]).includes(value)) invalid = true;
    if ((field === "source" || field === "account") && !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value)) invalid = true;
    if (field === "category" && (!value.trim() || value.includes("\0"))) invalid = true;
    if (field === "limit" && !/^(?:[1-9]|1[0-9]|2[0-4])$/.test(value)) invalid = true;
    if ((field === "from" || field === "to") && !civilDate(value)) invalid = true;
  }
  const { date, from, to, category } = filters;
  if ((from || to) && date !== "original" && date !== "added") invalid = true;
  if (from && to && from >= to) invalid = true;
  if (filters.show && !filters.account) invalid = true;
  if (invalid) return { filters, error: "filters" };
  if (category && ([...category].length > CATEGORY_MAX || libraryHref(filters).length > LIBRARY_URL_MAX)) {
    return { filters, error: "length" };
  }
  const cursor = params.cursor;
  if (cursor !== undefined && (typeof cursor !== "string" || !/^[A-Za-z0-9_-]{1,1024}$/.test(cursor))) {
    return { filters, error: "cursor" };
  }
  if (libraryHref(filters, cursor).length > LIBRARY_URL_MAX) {
    return { filters, error: cursor ? "cursor" : "length" };
  }
  return { filters, cursor };
}

export function libraryParams(filters: LibraryFilters, cursor?: string): string {
  const params = new URLSearchParams();
  for (const field of fields) {
    const value = filters[field];
    if (value) params.set(field, value);
  }
  if (cursor) params.set("cursor", cursor);
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function libraryHref(filters: LibraryFilters, cursor?: string): string {
  return LIBRARY_PATH + libraryParams(filters, cursor);
}

/** The API's read of one page. The chosen account is part of it only to leave out what the account
 * can't use. Otherwise it marks the results and is no part of the search. */
export function libraryRead({ filters: { account, show, ...search }, cursor }: LibraryQuery): string {
  const params = libraryParams(search, cursor);
  return `library${params}${show && account ? `${params ? "&" : "?"}usable_on=${account}` : ""}`;
}

export function filtersFromForm(form: FormData): LibraryQuery {
  const params: SearchParams = {};
  for (const [field, value] of form) {
    if (typeof value === "string") params[field] = value;
  }
  if (!params.date || params.date === "unknown") {
    delete params.from;
    delete params.to;
  }
  if (!params.account) delete params.show;
  // Leave room for a server-produced keyset cursor on this filtered traversal.
  const query = readLibraryQuery(params);
  if (!query.error && libraryHref(query.filters, "a".repeat(1024)).length > LIBRARY_URL_MAX) {
    return { filters: query.filters, error: "length" };
  }
  return query;
}

export const LIBRARY_LENGTH_COPY =
  "This filter is too long for a Library link. Clear the category or choose a shorter exact category.";

/** Native Next also works before hydration. A same-search referrer identifies
 * the actual preceding document without inventing an inverse cursor. */
export function isPreviousLibraryVisit(referrer: string, current: string, first: string, origin: string): boolean {
  if (!referrer || current === first) return false;
  try {
    const from = new URL(referrer);
    const target = new URL(current, origin);
    if (from.origin !== origin || from.pathname !== LIBRARY_PATH || target.pathname !== LIBRARY_PATH) return false;
    if (from.searchParams.get("cursor") === target.searchParams.get("cursor")) return false;
    from.searchParams.delete("cursor");
    target.searchParams.delete("cursor");
    from.searchParams.sort();
    target.searchParams.sort();
    return from.searchParams.toString() === target.searchParams.toString();
  } catch {
    return false;
  }
}

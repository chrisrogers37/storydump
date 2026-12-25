import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { LIBRARY_COLUMNS } from "@/components/dashboard/media/library-columns";
import { MediaGridView } from "@/components/dashboard/media/media-grid";
import { createLibraryPreviewBudget } from "@/lib/library-previews";
import MediaLoading from "./loading";

describe("Library loading", () => {
  it("announces loading and reserves filters and cards without suggesting counts", () => {
    const markup = renderToStaticMarkup(<MediaLoading />);
    expect(markup).toContain('role="status"');
    expect(markup).toContain("Loading Library");
    expect(markup).toContain("grid-cols-2");
    expect(markup).not.toMatch(/pool|ready to post|items on this page/i);
  });

  it("sets its cards in the columns the page has, so that none moves when it is there", () => {
    const grid = MediaGridView({ items: [], workspaceId: "w", tz: "UTC", budget: createLibraryPreviewBudget(), onSchedule: () => {} });
    expect(grid.props.className).toBe(LIBRARY_COLUMNS);
    expect(renderToStaticMarkup(<MediaLoading />)).toContain(`class="${LIBRARY_COLUMNS}"`);
  });

  it("reserves one 44 px button for the filters on a phone, as the page shows them", () => {
    const markup = renderToStaticMarkup(<MediaLoading />);
    const bars = [...markup.matchAll(/class="([^"]*)"/g)].map((match) => match[1].split(" "));
    expect(bars.filter((names) => names.includes("pointer-coarse:h-11") && names.includes("sm:hidden"))).toHaveLength(1);
    const fields = bars.find((names) => names.includes("grid-cols-2"))!;
    expect(fields).toEqual(expect.arrayContaining(["hidden", "sm:grid"]));
  });
});

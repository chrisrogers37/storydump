import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import type { LibraryItem } from "@/lib/dashboard-payloads";
import { createLibraryPreviewBudget } from "@/lib/library-previews";
import { withPastPostsName } from "@/lib/past-posts-media";
import { MediaGridView } from "./media-grid";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh() {} }) }));
const workspaceId = "11111111-1111-4111-8111-111111111111";
const base: LibraryItem = {
  id: "fixture-drive", source_id: "source-drive", file_name: "Drive photo", media_kind: "image",
  mime_type: "image/jpeg", file_size: 2048, category: "Trips", has_thumbnail: true,
  thumbnail_version: "driveversion", link_url: null, auto_approve: false, state: "available", times_posted: 2,
  created_at: "2026-12-04T00:30:00Z",
};
const origin = {
  provider: "instagram_past_posts" as const, origin_handle: null, original_at: "2026-04-19T00:30:00Z",
  slide: { post_ref: "fixture-post", position: 1, count: 4 },
};
const first = withPastPostsName({
  ...base, id: "fixture-slide-1", source_id: "source-instagram", file_name: "Instagram synthetic-provider-id",
  provenance: origin,
});
const second = withPastPostsName({
  ...first, id: "fixture-slide-2", provenance: { ...origin, slide: { ...origin.slide, position: 2 } },
});
const draw = (items: LibraryItem[]) => renderToStaticMarkup(<MediaGridView
  items={items} workspaceId={workspaceId} tz="America/New_York" budget={createLibraryPreviewBudget()} onSchedule={() => {}}
/>);

it("renders only supplied rows and partial slide groups in server order", () => {
  const markup = draw([base, first, second]);
  expect(markup.match(/aria-label="Instagram post slides"/g)).toHaveLength(1);
  expect(markup).toContain("Instagram post slides on this page");
  expect(markup.indexOf("Drive photo")).toBeLessThan(markup.indexOf("Instagram post slides on this page"));
  expect(markup).not.toContain("synthetic-provider-id");
  expect(markup).not.toContain('src="/api/');
});

it("does not combine matching parent references across sources", () => {
  const markup = draw([first, { ...second, source_id: "other-source" }]);
  expect(markup.match(/aria-label="Instagram post slides"/g)).toHaveLength(2);
});

it("labels the civil dates and the rotation count without implying a publication", () => {
  const markup = draw([base, first, { ...first, id: "missing", provenance: { ...origin, original_at: null, slide: null } }]);
  expect(markup).toContain("Added · Dec 3, 2026");
  expect(markup).toContain("Original post · Apr 18, 2026");
  expect(markup).toContain("Original date unavailable");
  expect(markup).toContain('Workspace <span class="whitespace-nowrap">rotation ·</span> 2 uses');
  expect(markup).not.toMatch(/Never posted|Posted once|whole library/);
  expect(markup).toContain("Show preview");
});

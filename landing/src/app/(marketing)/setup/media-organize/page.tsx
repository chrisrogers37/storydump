import type { Metadata } from "next";
import { pageMetadata } from "@/lib/seo";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { StepCard } from "@/components/setup/step-card";
import { Callout } from "@/components/setup/callout";
import { UiTerm } from "@/components/setup/ui-term";
import { SetupPager } from "@/components/setup/setup-pager"

const description =
  "How to set up your Google Drive folders for Storydump. Each folder you connect gets its own share of your Instagram Stories, and you set the mix.";

export const metadata: Metadata = pageMetadata({
  title: "Organize Your Media",
  description,
  path: "/setup/media-organize",
});

export default function MediaOrganize() {
  return (
    <div>
      <h1 className="page-title text-4xl text-ink">
        Organizing Your Media
      </h1>
      <p className="mt-4 text-lg text-muted-foreground">
        You can skip Google Drive if you use eligible past posts from Instagram.
        If past posts are off or unavailable, use a Drive folder with eligible
        photos or videos. In <UiTerm>Settings &rarr; Connections</UiTerm>,
        choose <UiTerm>Connect Google Drive</UiTerm> for read-only access,
        then <UiTerm>Add folder</UiTerm> for each folder you want to use.
      </p>

      <div className="mt-10 space-y-10">
        <StepCard number={1} title="Connected folders = groups">
          <p>
            Each folder you connect is a group of its own: everything inside it
            syncs, at any depth, and the group can carry a share of your posts.
            To weight two kinds of content separately, connect them as two
            folders — subfolders inside a connected folder are just structure.
            Rename folders freely; the weight follows the folder.
          </p>
          <pre className="mt-3 overflow-x-auto rounded-lg bg-muted p-4 text-xs max-md:scroll-hint sm:text-sm">
            {`My Instagram Stories/
├── events/                    ← connect this folder  (group "events", 70%)
│   ├── 2025/
│   │   └── photo-03.jpg       ← synced: any depth
│   └── photo-04.png
└── tips/                      ← connect this folder  (group "tips", 30%)
    ├── photo-01.jpg
    └── photo-02.png`}
          </pre>
        </StepCard>

        <StepCard number={2} title="Media requirements">
          <ul className="list-inside list-disc space-y-1">
            <li>
              <span className="font-medium text-foreground">Aspect ratio:</span>{" "}
              9:16 (1080x1920 ideal). Other shapes are framed to fit, never
              cropped.
            </li>
            <li>
              <span className="font-medium text-foreground">Formats:</span>{" "}
              images and videos
            </li>
            <li>
              <span className="font-medium text-foreground">Max size:</span>{" "}
              8 MB per image, 40 MB per video
            </li>
          </ul>
          <Callout type="tip" className="mt-3">
            Storydump fits each file to 9:16 when it posts for you, so you
            don&apos;t need to resize anything. Do trim long videos: a file
            over the limit can&apos;t go out through Instagram.
          </Callout>
        </StepCard>

        <StepCard number={3} title="Set your posting mix">
          <p>
            Open <UiTerm>Settings &rarr; Publishing &rarr; Posting mix</UiTerm>.
            In the source-aware mix, <UiTerm>Equal shares</UiTerm> gives enabled
            sources equal weight. Use <UiTerm>Custom percentages</UiTerm> to
            choose target shares, or turn a source <UiTerm>Off</UiTerm> to leave
            it out of the rotation.
          </p>
          <p className="mt-2">
            In the older folder-only mix, <UiTerm>Automatic</UiTerm> weights
            folders by their available media. <UiTerm>Weight</UiTerm> sets a
            fixed share and <UiTerm>Off</UiTerm> leaves a folder out of selection.
            <UiTerm>Split evenly</UiTerm> sets equal weights in this older editor.
          </p>
        </StepCard>

        <StepCard number={4} title="How many files do you need?">
          <p>
            Start with media you would be happy to share. A small library
            may need fewer scheduled checks or more eligible files. Check
            Overview for the account&apos;s supply and review conditions.
          </p>
        </StepCard>

        <StepCard number={5} title="Tips">
          <ul className="list-inside list-disc space-y-1">
            <li>
              Keep filenames descriptive — they show up in your Queue on the web
            </li>
            <li>
              Choose folders with content you would be happy to post. Set a
              folder to Off to keep it out of the posting mix.
            </li>
            <li>
              You can add or remove files anytime — Storydump syncs on its own,
              and <UiTerm>Sync Now</UiTerm>{" "}
              in Settings &rarr; Connections requests a fresh sync
            </li>
          </ul>
        </StepCard>
      </div>

      <SetupPager>
        <Link
          href="/setup"
          className="inline-flex items-center gap-2 text-sm text-muted-foreground transition-colors hover:text-foreground"
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          Back to setup
        </Link>
      </SetupPager>
    </div>
  );
}

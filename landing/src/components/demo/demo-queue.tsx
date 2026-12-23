"use client";

import { useEffect, useRef } from "react";
import { QueueView } from "@/components/dashboard/queue/queue-view";
import { useDemo } from "@/components/demo/demo-provider";
import { FeedReviewExample } from "@/components/demo/feed-review-example";
import { SAMPLE_ZONE_NAME } from "@/lib/demo/fixtures";
import { demoActionsFor } from "@/lib/demo/state";
import { storyAnchor } from "@/lib/intents";

/** The guided example and the sample workspace's separate practice rows. */
export function DemoQueue() {
  const { state, sample, tz, act } = useDemo();
  const decidedRow = useRef<string | null>(null);
  useEffect(() => {
    // The action buttons (including the Reject dialog trigger) disappear
    // after a decision. Continue from the outcome on that same row.
    if (!decidedRow.current) return;
    const row = document.getElementById(decidedRow.current);
    decidedRow.current = null;
    const outcome = row?.querySelector<HTMLElement>('[role="status"]');
    if (outcome) {
      outcome.tabIndex = -1;
      outcome.focus();
    }
  }, [state.outcomes]);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Queue</h1>
      <FeedReviewExample />

      <div>
        <h2 className="text-lg font-semibold">Practice with the sample Queue</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          These examples use Google Drive. If Instagram past posts are off or unavailable,
          scheduled suggestions need an enabled Drive folder with eligible media.
          Telegram is optional.
        </p>
        <p className="mt-1 text-sm text-muted-foreground">
          Choices stay in this sample. Reset or reload to start over. Times are in {SAMPLE_ZONE_NAME}.
        </p>
      </div>

      <QueueView
        intents={state.queue}
        workspaceId={null}
        tz={tz}
        truncatedAt={null}
        pending={null}
        actionsOf={demoActionsFor}
        // Use the shared manual guidance and workspace-wide Reject confirmation.
        reviewSettings={{
          apiPublishingEnabled: sample.config.api_publishing_enabled,
          dryRun: sample.config.dry_run_mode,
        }}
        noteFor={(intent) => {
          const text = state.outcomes[intent.id];
          return text ? { text, tone: "status" } : null;
        }}
        onAction={(intent, action) => {
          decidedRow.current = storyAnchor(intent.media_item_id, intent.ig_account_id);
          act(intent, action);
        }}
      />
    </div>
  );
}

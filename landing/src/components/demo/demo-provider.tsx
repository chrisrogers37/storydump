"use client";

import {
  createContext,
  useContext,
  useMemo,
  useReducer,
  useState,
  type ReactNode,
} from "react";
import { examples, type CreatorExample } from "@/lib/demo/creator-examples";
import { Skeleton } from "@/components/ui/skeleton";
import { wallOf } from "@/design/wall";
import type { Intent, QueueAction } from "@/lib/intents";
import { sampleNow, type SampleWorkspace } from "@/lib/demo/fixtures";
import { demoReducer, initialDemoState, type DemoState, type ExampleStep } from "@/lib/demo/state";

type DemoActions = {
  /** Decisions on the six practice rows. */
  act: (intent: Intent, action: QueueAction) => void;
  /** The illustrated review never acts on a row. */
  showExample: (step: ExampleStep) => void;
  /** Starts the illustrated review over, with the next photo. */
  reviewNext: () => void;
  dismiss: () => void;
};

type DemoContextValue = DemoActions & {
  state: DemoState;
  photo: CreatorExample;
  /** The sample as it was built when this visit opened it, before any tap. */
  sample: SampleWorkspace;
  tz: string;
};

const DemoContext = createContext<DemoContextValue | null>(null);

/**
 * The sample workspace's state, held by its layout (#1480). A layout survives
 * navigation between the pages beneath it, so a decision in the Queue reaches
 * the Calendar and the Overview; it lives in memory only, so a reload starts
 * the sample over.
 *
 * BUILT IN THE VISITOR'S BROWSER (#1649). The sample is counted from now, so
 * it has no form that can be made ahead of the visit: the prerendered page,
 * and the browser while it takes that page over, draw a placeholder. Once the
 * page is the browser's, the sample is built from the visitor's own clock, the
 * clock their taps are timed by.
 */
export function DemoProvider({ photo, wall, onNextPhoto, children }: {
  photo: CreatorExample | null;
  /** The photo whose wall the page begins with, if it has one. */
  wall?: CreatorExample;
  onNextPhoto: () => void;
  children: ReactNode;
}) {
  if (!photo) return <DemoPlaceholder wall={wall} />;
  return <DemoSession photo={photo} onNextPhoto={onNextPhoto}>{children}</DemoSession>;
}

/**
 * One visit to the sample: its stories, and what the visitor has done with
 * them. Exported so the pages can be rendered over a built sample in tests,
 * where no browser takes the page over.
 */
export function DemoSession({ photo = examples[0], onNextPhoto, children }: {
  photo?: CreatorExample;
  onNextPhoto?: () => void;
  children: ReactNode;
}) {
  const [sample] = useState(sampleNow);
  const [state, dispatch] = useReducer(demoReducer, sample.queue, initialDemoState);

  const actions = useMemo<DemoActions>(
    () => ({
      act: (intent, action) =>
        dispatch({ type: "act", intentId: intent.id, action, at: new Date().toISOString() }),
      showExample: (step) => dispatch({ type: "example", step }),
      reviewNext: () => {
        onNextPhoto?.();
        dispatch({ type: "example", step: "review" });
      },
      dismiss: () => dispatch({ type: "dismiss" }),
    }),
    [onNextPhoto],
  );

  const value = useMemo(
    () => ({ ...actions, state, photo, sample, tz: sample.config.tz ?? "UTC" }),
    [actions, state, photo, sample],
  );

  return <DemoContext.Provider value={value}>{children}</DemoContext.Provider>;
}

/** A page's title, its line and its content, before there is a sample to draw. */
function DemoPlaceholder({ wall }: { wall?: CreatorExample }) {
  const label = { role: "status", "aria-label": "Loading the sample workspace" };
  // The page will stand on the wall, so the wall is there first.
  if (wall) return <div {...label} className="surface-wall flex-1" style={wallOf(wall)} />;
  return (
    <div {...label} className="space-y-6 p-4 sm:p-6">
      <div className="space-y-2">
        <Skeleton className="motion-reduce:animate-none h-8 w-40" />
        <Skeleton className="motion-reduce:animate-none h-4 w-72 max-w-full" />
      </div>
      <Skeleton className="motion-reduce:animate-none h-64 w-full rounded-lg" />
    </div>
  );
}

export function useDemo(): DemoContextValue {
  const value = useContext(DemoContext);
  if (value === null) {
    throw new Error("useDemo must be used inside DemoProvider");
  }
  return value;
}

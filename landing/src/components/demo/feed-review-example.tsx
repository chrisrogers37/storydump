"use client";

import { CreatorFrames } from "./creator-frames";
import Link from "next/link";
import { useEffect, useRef } from "react";
import { ArrowRight } from "lucide-react";
import { demoFor } from "@/lib/demo/creator-examples";
import { Button } from "@/components/ui/button";
import { useDemo } from "./demo-provider";
import { DEMO_QUEUE } from "./nav";

const TITLES = {
  intro: "From feed post to Story",
  review: "Use this photo for a Story?",
  handoff: "You post it in Instagram",
  skipped: "You skipped this photo",
};

/** A guided choice, never a Queue action or a story in the sample's history. */
export function FeedReviewExample({ overview = false }: { overview?: boolean }) {
  const { state, showExample, photo } = useDemo();
  const { example } = state;
  const title = useRef<HTMLHeadingElement>(null);
  const previous = useRef(example);
  useEffect(() => {
    // The pressed button disappears. Keep the reader at the new step, without
    // taking focus on navigation or when restoring a previously visited page.
    if (previous.current !== example) title.current?.focus();
    previous.current = example;
  }, [example]);

  const step = overview ? "intro" : example;

  return (
    <section
      aria-labelledby="sample-review"
      className="grid items-center gap-5 rounded-2xl border border-line bg-paper p-4 text-ink sm:p-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] md:gap-8 lg:px-10"
    >
      <div className="mx-auto w-full max-w-[18rem] sm:max-w-[22rem]">
        <CreatorFrames example={photo} />
      </div>
      <div className="max-w-md space-y-3 text-sm leading-relaxed sm:text-base">
        <p className="kicker text-tap-ink">Manual review · Simulation</p>
        <h2 id="sample-review" tabIndex={-1} ref={title} className="page-title text-2xl sm:text-3xl">
          {TITLES[step]}
        </h2>

        {step === "intro" && (
          <>
            <p>
              Storydump suggests an older photo from your professional Instagram
              feed. You or a teammate decide whether to use it. You create and
              post the Story in Instagram.
            </p>
            <Button asChild size="xl">
              <Link href={demoFor(photo, DEMO_QUEUE)}>
                {example === "review" ? "Review in Queue" : "See your choice in Queue"}
                <ArrowRight aria-hidden />
              </Link>
            </Button>
          </>
        )}
        {step === "review" && (
          <>
            <p>
              Storydump found this older feed photo in the sample Library.
              You or a teammate decide. You create and post the Story in Instagram.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button className="h-11" onClick={() => showExample("handoff")}>Use this photo</Button>
              <Button className="h-11" variant="outline" onClick={() => showExample("skipped")}>
                Skip for now
              </Button>
            </div>
          </>
        )}
        {step === "handoff" && (
          <>
            <p>Nothing was sent. Here’s how you’d finish a real Story.</p>
            <ol className="list-decimal space-y-1 pl-5 marker:font-semibold">
              <li>Find the original photo.</li>
              <li>Create and share your Story in Instagram.</li>
              <li>Return to Queue and choose <strong>Posted myself</strong> to record it.</li>
            </ol>
            <p className="text-sm text-ink-muted">
              In a live workspace with direct publishing enabled, Approve asks
              Storydump to post through Instagram’s API. A rule can approve
              an eligible Story without a tap. This sample stays manual.
            </p>
          </>
        )}
        {step === "skipped" && (
          <p>
            Nothing was sent. In a workspace, Skip puts the photo on hold for
            everyone. A later check could suggest it again.
          </p>
        )}
        {(step === "handoff" || step === "skipped") && (
          <Button className="h-11" variant="outline" onClick={() => showExample("review")}>
            Review again
          </Button>
        )}
        <p className="text-sm text-ink-muted">
          A scheduled check looks for eligible photos in the Library.
          Sometimes it finds none. Feed sync runs separately.
        </p>
      </div>
    </section>
  );
}

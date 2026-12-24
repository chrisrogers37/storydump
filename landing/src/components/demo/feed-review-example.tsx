"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { ArrowRight } from "lucide-react";
import { PairScreen } from "@/components/pair/pair-screen";
import { Button } from "@/components/ui/button";
import { focusInside, pillClass } from "@/design/wall";
import { demoFor } from "@/lib/demo/creator-examples";
import { cn } from "@/lib/utils";
import { useDemo } from "./demo-provider";
import styles from "./feed-review-example.module.css";
import { DEMO_QUEUE } from "./nav";

const TITLES = {
  intro: "From feed post to Story",
  review: "Use this photo for a Story?",
  handoff: "You post it in Instagram",
  skipped: "You skipped this photo",
};

/** The pill's black half, and its white half. */
const yes = cn("h-full flex-1 text-base", focusInside);
const quiet = cn(yes, "text-ink hover:bg-ink/5 hover:text-ink");

/** A guided choice, never a Queue action or a story in the sample's history.
 *  It opens the sample's Overview and Queue, their headings included. */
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
    <PairScreen
      example={photo}
      labelledBy="sample-review"
      className="-mx-4 -mt-4 sm:-mx-6 sm:-mt-6"
      title={
        <>
          <div className="flex items-baseline justify-between gap-4 text-sm font-semibold leading-tight">
            <h1>{overview ? "Overview" : "Queue"}</h1>
            <p>Manual review · Simulation</p>
          </div>
          <h2
            id="sample-review"
            tabIndex={-1}
            ref={title}
            className={`font-headline text-balance tracking-[-0.025em] ${styles.title}`}
          >
            {TITLES[step]}
          </h2>
        </>
      }
      action={
        <div className={cn(pillClass, "max-w-lg")}>
          {step === "intro" && (
            <Button asChild className={yes}>
              <Link href={demoFor(photo, DEMO_QUEUE)}>
                {example === "review" ? "Review in Queue" : "See your choice in Queue"}
                <ArrowRight aria-hidden />
              </Link>
            </Button>
          )}
          {step === "review" && (
            <>
              <Button variant="ghost" className={quiet} onClick={() => showExample("skipped")}>
                Skip for now
              </Button>
              <Button className={yes} onClick={() => showExample("handoff")}>Use this photo</Button>
            </>
          )}
          {(step === "handoff" || step === "skipped") && (
            <Button variant="ghost" className={quiet} onClick={() => showExample("review")}>
              Review again
            </Button>
          )}
        </div>
      }
    >
      <div className="max-w-lg space-y-3 text-pretty font-medium leading-snug">
        {step === "intro" && (
          <p>
            Storydump suggests an older photo from your professional Instagram
            feed. You or a teammate decide whether to use it. You create and
            post the Story in Instagram.
          </p>
        )}
        {step === "review" && (
          <p>
            Storydump found this older feed photo in the sample Library.
            You or a teammate decide. You create and post the Story in Instagram.
          </p>
        )}
        {step === "handoff" && (
          <>
            <p>Nothing was sent. Here’s how you’d finish a real Story.</p>
            <ol className="list-decimal space-y-1 pl-5 marker:font-semibold">
              <li>Find the original photo.</li>
              <li>Create and share your Story in Instagram.</li>
              <li>Return to Queue and choose <strong>Posted myself</strong> to record it.</li>
            </ol>
            <p className="text-sm font-normal">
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
        <p className="text-sm font-normal">
          A scheduled check looks for eligible photos in the Library.
          Sometimes it finds none. Feed sync runs separately.
        </p>
      </div>
    </PairScreen>
  );
}

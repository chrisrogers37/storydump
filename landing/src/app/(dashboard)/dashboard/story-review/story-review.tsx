"use client";

import { useContext, useLayoutEffect, useState, useSyncExternalStore } from "react";
import { ImageOff, RefreshCw } from "lucide-react";
import { callOwner } from "@/components/dashboard/settings/owner-connections-client";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { PortalScope } from "@/components/ui/portal-scope";
import { isOwnerId } from "@/lib/owner-connections";
import { isStoryReference, isStoryReview, STORY_REVIEW_URL, type StoryReview } from "@/lib/story-review";
import type { WorkspaceContext } from "@/lib/workspace-context";
import { selectionIsCurrent } from "@/lib/workspace-selection";

function watchLink(check: () => void) {
  window.addEventListener("hashchange", check);
  window.addEventListener("popstate", check);
  return () => {
    window.removeEventListener("hashchange", check);
    window.removeEventListener("popstate", check);
  };
}

// Keep the locator out of navigations and request URLs. The API checks
// ownership and the original connection on every read.
function currentReference(context: WorkspaceContext) {
  const reference = location.hash.slice(1);
  return isStoryReference(reference) && location.href === STORY_REVIEW_URL + reference
    && context.role === "owner" && context.state === "active"
    && isOwnerId(context.userId) && isOwnerId(context.workspaceId) && selectionIsCurrent(context.workspaceId)
    ? reference : "";
}

export function StoryReviewPanel({ context }: { context: WorkspaceContext }) {
  const reference = useSyncExternalStore(watchLink, () => currentReference(context), () => null);
  const [attempt, retry] = useState(0);
  const held = useContext(PortalScope)?.held;
  const refresh = () => retry(count => count + 1);
  // Discard the previous result for the whole session recheck. A return
  // to the same workspace still requires a fresh read of the connection.
  if (held || reference === null) return <Loading />;
  if (!reference) return <Unavailable retry={refresh} />;
  return <Review key={JSON.stringify([context.userId, context.workspaceId, reference, attempt])}
    context={context} reference={reference} refresh={refresh} />;
}

function Loading() {
  return <p role="status" className="py-6 text-sm text-muted-foreground">Checking the Story outcome…</p>;
}

function Unavailable({ retry, signedOut }: { retry: () => void; signedOut?: boolean }) {
  return <Card className="rounded-2xl shadow-none">
    <CardHeader role="status">
      <CardTitle><h2>This Story review is unavailable</h2></CardTitle>
      <p className="text-sm text-muted-foreground">Sign in as the owner, choose the workspace where you requested the review,
        then reopen the original link.</p>
      <p className="text-sm text-muted-foreground">Links cover the latest 199 Stories and require the original connection
        to still have access to Story history.</p>
    </CardHeader>
    <CardFooter className="flex-wrap gap-4">
      <Button type="button" variant="outline" onClick={retry}><RefreshCw aria-hidden />Try again</Button>
      {signedOut ? <a className="text-sm font-medium underline" href="/login">Sign in</a>
        : <a className="text-sm font-medium underline" href="/workspaces">Choose workspace</a>}
    </CardFooter>
  </Card>;
}

function Review({ context, reference, refresh }: {
  context: WorkspaceContext; reference: string; refresh: () => void;
}) {
  const [result, setResult] = useState<StoryReview | "unavailable" | "signed-out" | null>(null);
  useLayoutEffect(() => {
    let stale = false;
    queueMicrotask(async () => {
      if (stale) return;
      if (currentReference(context) !== reference) return setResult("unavailable");
      const response = await callOwner(context.userId, "/story-review", {
        workspace_id: context.workspaceId, review_ref: reference,
      });
      if (stale) return;
      if (currentReference(context) === reference && response.ok && response.status === 200
        && isStoryReview(response.data, reference)) {
        setResult(response.data);
      } else {
        setResult(response.status === 401 ? "signed-out" : "unavailable");
      }
    });
    return () => { stale = true; };
  }, [context, reference]);

  if (!result) return <Loading />;
  if (typeof result === "string") return <Unavailable retry={refresh} signedOut={result === "signed-out"} />;

  const confirmed = result.evidence === "Instagram confirmation recorded";
  const simulated = result.evidence === "Dry run only";
  const state = result.state === "publishing_ambiguous" ? "Publishing outcome uncertain"
    : result.state[0].toUpperCase() + result.state.slice(1).replaceAll("_", " ");
  return <Card className="gap-5 rounded-2xl shadow-none">
    <CardHeader className="gap-3" role="status">
      <Badge className={TONE_CLASS[confirmed ? "active" : simulated ? "inert" : "attention"]}>
        {confirmed ? "Confirmed" : simulated ? "Simulation" : "Publication unconfirmed"}
      </Badge>
      <CardTitle><h2 className="text-xl sm:text-2xl">{result.evidence}</h2></CardTitle>
      <p className="text-sm text-muted-foreground">{confirmed
        ? "Instagram confirmed publication. This record can’t tell you whether the Story is still visible."
        : simulated ? "This run simulated posting. It didn’t send a Story to Instagram."
          : "Storydump has no confirmation from Instagram for this Story."}</p>
    </CardHeader>
    <CardContent className="space-y-5">
      <dl className="grid gap-4 rounded-xl bg-muted/60 p-4 text-sm sm:grid-cols-2">
        <div><dt className="text-muted-foreground">Recorded state</dt><dd className="font-medium">{state}</dd></div>
        <div><dt className="text-muted-foreground">Source</dt>
          <dd className="font-medium">{result.origin === "planned" ? "Planned by a member" : "Automatic schedule"}</dd>
        </div>
        <div><dt className="text-muted-foreground">Scheduled for</dt><dd><UtcTime value={result.scheduled_at} /></dd></div>
        <div><dt className="text-muted-foreground">In this state since</dt><dd><UtcTime value={result.state_since} /></dd></div>
      </dl>
      {result.state === "posted" && <p className="flex gap-3 text-sm text-muted-foreground">
        <ImageOff aria-hidden className="size-5 shrink-0" />
        This review shows the recorded outcome only. It doesn’t load media or captions.
      </p>}
    </CardContent>
    <CardFooter className="flex-wrap justify-between gap-3 border-t">
      <span className="text-sm text-muted-foreground">This review uses Storydump’s latest record.</span>
      <Button type="button" variant="outline" onClick={refresh}><RefreshCw aria-hidden />Refresh</Button>
    </CardFooter>
  </Card>;
}

function UtcTime({ value }: { value: string }) {
  return <time dateTime={value} className="font-medium tabular-nums">{value.slice(0, 19).replace("T", " ")} UTC</time>;
}

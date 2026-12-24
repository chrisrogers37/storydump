"use client";

import { useContext } from "react";
import { BeingDeleted } from "@/components/dashboard/being-deleted";
import { Notice } from "@/components/ui/notice";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";
import { useMixReadEvidence } from "./mix-drafts";
import { useCheckSchedule } from "./settings-tabs";
import { RESOLVED_IN } from "@/lib/conditions";
import {
  SUPERSEDED_COPY,
  connectionOutcomeCopy,
  isSuperseded,
  type ConnectionResult,
} from "@/lib/connection-result";

export function ConnectionResultBanner({
  result, workspaceId, sourceMixRevision, pastPostsAvailable = false, editable = false,
}: {
  result: ConnectionResult;
  workspaceId: string;
  sourceMixRevision: number | null;
  pastPostsAvailable?: boolean;
  editable?: boolean;
}) {
  const openSchedule = useCheckSchedule();
  const editor = useMixReadEvidence();
  const beingDeleted = useContext(BeingDeleted);
  if (beingDeleted) {
    return (
      <Notice tone="info">
        <WorkspaceReadActions workspaceId={workspaceId} actions={[]}>
          Earlier result. {connectionOutcomeCopy(result, false)}
        </WorkspaceReadActions>
      </Notice>
    );
  }
  const superseded = isSuperseded(result, sourceMixRevision, editor?.latestRevision);
  const review = result.outcome === "connected_history_off_mix_conflict";
  // A document navigation opens General. ScrollToHash then reveals the mix
  // card inside the dashboard's scroll container after it mounts.
  const mix = {
    href: RESOLVED_IN.mix.href,
    label: review ? "Review posting mix" : RESOLVED_IN.mix.action,
  };
  const schedule = { href: RESOLVED_IN.schedule.href, label: RESOLVED_IN.schedule.action };
  const queue = { href: RESOLVED_IN.queue.href, label: RESOLVED_IN.queue.action };
  // Editor evidence can retire advice, but never replace either server read.
  const current = !superseded && !editor?.uncertain &&
    result.currentMixRevision === result.mixRevision && sourceMixRevision === result.mixRevision &&
    (result.outcome === "reconnected_preserved" || result.historyEnabled === (result.outcome === "connected_history_on"));
  const canEnable = current && !result.historyEnabled && pastPostsAvailable && !editor?.activationUnavailable;
  const overview = {
    href: "/dashboard",
    label: result.historyEnabled ? "See current status" : "Check sources on Overview",
  };
  return (
    <Notice tone="success">
      <WorkspaceReadActions
        workspaceId={workspaceId}
        navigateInPlace={openSchedule}
        actions={!current ? [mix, schedule] : review ? [mix, overview, queue, schedule] : [overview, mix, queue, schedule]}
      >
        <p className="break-words">
          <span className="font-medium">{connectionOutcomeCopy(result, canEnable && editable)}</span>
          {canEnable && !editable && " A workspace owner or admin can turn past posts on in Posting mix."}
          {superseded && <> {SUPERSEDED_COPY}</>}
        </p>
        {current && (
          <p>
            {!result.historyEnabled && "With past posts Off, scheduled checks need eligible media from a Google Drive folder. "}
            Check your sources on Overview. Review waiting Stories in Queue.
            An empty Queue shows the next scheduled check when available.
          </p>
        )}
      </WorkspaceReadActions>
    </Notice>
  );
}

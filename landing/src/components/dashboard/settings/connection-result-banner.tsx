"use client";

import { Notice } from "@/components/ui/notice";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";
import { useCheckSchedule } from "./settings-tabs";
import { RESOLVED_IN } from "@/lib/conditions";
import {
  SUPERSEDED_COPY,
  connectionOutcomeCopy,
  isSuperseded,
  type ConnectionResult,
} from "@/lib/connection-result";

export function ConnectionResultBanner({
  result, workspaceId,
}: {
  result: ConnectionResult;
  workspaceId: string;
}) {
  const openSchedule = useCheckSchedule();
  const superseded = isSuperseded(result);
  const review = result.outcome === "connected_history_off_mix_conflict";
  // A document navigation opens General. ScrollToHash then reveals the mix
  // card inside the dashboard's scroll container after it mounts.
  const mix = {
    href: RESOLVED_IN.mix.href,
    label: review ? "Review posting mix" : RESOLVED_IN.mix.action,
  };
  const schedule = { href: RESOLVED_IN.schedule.href, label: RESOLVED_IN.schedule.action };
  const currentOn = (result.outcome === "connected_history_on" || result.outcome === "reconnected_preserved") &&
    result.historyEnabled &&
    result.currentMixRevision === result.mixRevision;
  return (
    <Notice tone="success">
      <WorkspaceReadActions
        workspaceId={workspaceId}
        navigateInPlace={openSchedule}
        actions={currentOn ? [{ href: "/dashboard", label: "See current status" }, mix, schedule] : [mix, schedule]}
      >
        <p className="break-words">
          <span className="font-medium">{connectionOutcomeCopy(result)}</span>
          {superseded && <> {SUPERSEDED_COPY}</>}
        </p>
      </WorkspaceReadActions>
    </Notice>
  );
}

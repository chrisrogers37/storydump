import { Notice } from "@/components/ui/notice";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";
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
  const superseded = isSuperseded(result);
  const review = result.outcome === "connected_history_off_mix_conflict";
  // A document navigation opens General. ScrollToHash then reveals the mix
  // card inside the dashboard's scroll container after it mounts.
  const mix = {
    href: RESOLVED_IN.mix.href,
    label: review ? "Review posting mix" : RESOLVED_IN.mix.action,
  };
  const currentOn = (result.outcome === "connected_history_on" || result.outcome === "reconnected_preserved") &&
    result.historyEnabled &&
    result.currentMixRevision === result.mixRevision;
  return (
    <Notice tone="success">
      <WorkspaceReadActions
        workspaceId={workspaceId}
        actions={currentOn ? [{ href: "/dashboard", label: "See current status" }, mix] : [mix]}
      >
        <p className="break-words">
          <span className="font-medium">{connectionOutcomeCopy(result)}</span>
          {superseded && <> {SUPERSEDED_COPY}</>}
        </p>
      </WorkspaceReadActions>
    </Notice>
  );
}

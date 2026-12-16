import { ScrollToHash } from "@/components/dashboard/scroll-to-hash";
import { SETTINGS_TABS, type SettingsTask } from "@/lib/dashboard-links";

export function PassiveSettingsTask({ task, issue, membership }: {
  task: SettingsTask | null;
  issue: "task" | "provider" | null;
  membership: { name: string; role: string } | null;
}) {
  const id = task?.id ?? "settings-preview";
  const knownRole = membership?.role === "owner" || membership?.role === "admin" || membership?.role === "member";
  const workspaceName = knownRole ? membership.name.trim() : "";
  let guidance = "Open Settings to choose a task.";
  if (task) {
    const location = task.hint ? `${SETTINGS_TABS[task.tab]} → ${task.hint}` : SETTINGS_TABS[task.tab];
    guidance = task.adminOnly && membership?.role === "member"
      ? "A workspace owner or admin manages this task."
      : `Find this task in Settings → ${location}.`;
  }

  return (
    <section aria-labelledby={id} className="space-y-3 rounded-lg border bg-card p-5">
      <h1 id={id} tabIndex={-1} className="page-title scroll-mt-6">
        {task?.heading ?? "Settings"}
      </h1>
      <ScrollToHash target={id} />
      <p className="text-sm font-medium">Read-only task view</p>
      {!workspaceName ? (
        <p className="text-sm text-muted-foreground">
          We couldn’t verify your current workspace. Choose a workspace and reopen this link.
        </p>
      ) : (
        <>
          <p className="wrap-anywhere text-sm text-muted-foreground">Current workspace: {workspaceName}</p>
          {task?.personal && <p className="text-sm text-muted-foreground">This task applies to your account.</p>}
          {issue === "provider" && (
            <p role="status" className="text-sm text-muted-foreground">This link could not verify a connection result.</p>
          )}
          {issue === "task" && (
            <p role="status" className="text-sm text-muted-foreground">This link does not identify a Settings task.</p>
          )}
          <p className="text-sm text-muted-foreground">{guidance}</p>
        </>
      )}
    </section>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { callBff, postJson } from "@/lib/bff";
import { PROVIDER_SETTINGS } from "@/lib/provider-settings";
import { createWorkspaceRefusalCopy } from "@/lib/refusal-copy";
import { WORKSPACE_NAME_MAX } from "@/lib/workspace-name";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { readDeviceZone } from "@/components/dashboard/device-check-time";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";

/**
 * Name a workspace and create it.
 *
 * ONE FIELD. Every other setting of a workspace starts on a usable value
 * (posting hours, posts per day, approval mode), and asking for them
 * here would be asking someone to make six decisions about a product they have
 * not used yet. They are all in settings, where the answers will mean something.
 * The time zone is this device's, and the next step says which one it is.
 *
 * The failure states are separated because their remedies are opposite:
 * `invalid_name` is the person's to fix and belongs under the field;
 * `target_router_unreachable` is not theirs at all, and telling them to try
 * again would be a lie. Neither is rendered as a form-level "something went
 * wrong", which is the phrasing that makes both look like the user's fault.
 */
export function CreateWorkspaceForm({ autoFocus = false, refreshOnCreate = false }: {
  autoFocus?: boolean;
  /** For a page that lists workspaces. `/welcome` redirects on a refresh, and
   * the next step would go with it. */
  refreshOnCreate?: boolean;
}) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [checkWorkspaces, setCheckWorkspaces] = useState(false);
  const [ready, setReady] = useState<{ workspaceId: string; name: string; tz: string } | null>(null);
  const submitting = useRef(false);

  const trimmed = name.trim();
  const tooLong = trimmed.length > WORKSPACE_NAME_MAX;
  const canSubmit = trimmed.length > 0 && !tooLong && !pending && !checkWorkspaces;

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!canSubmit || submitting.current) return;
    submitting.current = true;

    setPending(true);
    setError(null);

    // THIS BLOCK COVERS THE CREATE ONLY. Everything after it runs in a world
    // where the workspace exists, and nothing there may report a failure to the
    // person: telling someone the create failed when it succeeded is the worst
    // outcome this flow has, and it is a scoping bug rather than a wording one.
    // `callBff` does not throw, so the scope is the `if`, and the early
    // `return` holds it.
    const createResult = await callBff("/api/workspaces", postJson({ name: trimmed, tz: readDeviceZone() }));

    if (!createResult.ok) {
      if (createResult.status === 0 || createResult.status >= 500) {
        setError("We couldn’t confirm whether your workspace was created. Check your workspaces before trying again.");
        setCheckWorkspaces(true);
      } else {
        setError(createWorkspaceRefusalCopy(createResult.error, createResult.status));
        submitting.current = false;
      }
      setPending(false);
      return;
    }

    const created: { outcome?: string; workspace_id?: string; tz?: string } =
      createResult.data;

    // ── The workspace exists from here down. ────────────────────────────────
    //
    // The port answers `workspace_id`, not `id` — `_render` spreads the command
    // result, and `create_workspace` returns `{"workspace_id": …}`. Reading `id`
    // would put `undefined` in the select URL, which `isWorkspaceId` refuses
    // with a 400, so no workspace cookie would be set and the person would be
    // bounced back out of a workspace just created for them.
    //
    // A REPLAY carries no id at all: a deduped command answers
    // `200 {"outcome": "replayed"}` and nothing else. That is not an error — the
    // workspace is real — so it needs a destination rather than a failure, and
    // the id it would need cannot be recovered from the response.
    const workspaceId = typeof created.workspace_id === "string" ? created.workspace_id : null;
    if (!workspaceId && created.outcome !== "replayed") {
      setError("We couldn’t confirm whether your workspace was created. Check your workspaces before trying again.");
      setCheckWorkspaces(true);
      setPending(false);
      return;
    }

    if (workspaceId) {
      // Selection is a cookie convenience. Losing it costs a click, not data —
      // and `callBff` reports an unreachable app as `ok: false` rather than
      // throwing, so this `.ok` is all its error handling.
      const select = await callBff(
        `/api/workspaces/${workspaceId}/select`,
        postJson({}),
      );
      // The next step only when the cookie is actually set: the route gate
      // sends a workspace-less session straight back out of the dashboard.
      if (select.ok) {
        setReady({ workspaceId, name: trimmed, tz: created.tz ?? "UTC" });
        if (refreshOnCreate) router.refresh();
        return;
      }
    }

    // A fallback rather than an error, because by this point the workspace
    // EXISTS. `/workspaces` lists what they have and always renders.
    router.push("/workspaces");
    router.refresh();
    if (refreshOnCreate) {
      // That page is this one, so the form is still here: free it.
      setName("");
      setPending(false);
      submitting.current = false;
    }
  }

  if (ready) return <ContinueSetup {...ready} />;

  return (
    <form onSubmit={onSubmit} className="space-y-3">
      <div className="space-y-1.5">
        <label htmlFor="workspace-name" className="text-sm font-medium">
          Workspace name
        </label>
        <Input
          id="workspace-name"
          name="name"
          value={name}
          autoFocus={autoFocus}
          maxLength={WORKSPACE_NAME_MAX}
          onChange={(event) => setName(event.target.value)}
          placeholder="e.g. Northside Coffee"
          aria-invalid={tooLong || undefined}
          aria-describedby={error || tooLong ? "workspace-name-error" : undefined}
          className="bg-background"
        />
        {(tooLong || error) && (
          <p id="workspace-name-error" role="alert" className="text-sm text-destructive">
            {tooLong
              ? `Keep it to ${WORKSPACE_NAME_MAX} characters or fewer.`
              : error}
          </p>
        )}
      </div>

      {checkWorkspaces ? (
        <Button asChild size="xl" className="w-full">
          <a href="/workspaces">Check workspaces</a>
        </Button>
      ) : (
        <Button type="submit" size="xl" className="w-full" disabled={!canSubmit}>
          {pending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
          {pending ? "Creating…" : "Create workspace"}
        </Button>
      )}
    </form>
  );
}

/**
 * What comes after the name, in the form's place. Neither choice is stored:
 * Overview reads the saved accounts and shows the same step until one is
 * connected.
 */
function ContinueSetup({ workspaceId, name, tz }: { workspaceId: string; name: string; tz: string }) {
  const title = useRef<HTMLParagraphElement>(null);
  // The focused button went with the form.
  useEffect(() => title.current?.focus(), []);

  return (
    <WorkspaceReadActions
      workspaceId={workspaceId}
      layout="step"
      actions={[
        { href: PROVIDER_SETTINGS.instagram.openHref, label: "Connect Instagram" },
        { href: "/dashboard", label: "Do this later" },
      ]}
    >
      <p ref={title} tabIndex={-1} className="wrap-anywhere font-medium">{name} is ready.</p>
      <p className="text-sm text-muted-foreground">
        {tz === "UTC"
          ? "Its times are in UTC. Choose your time zone in Settings › Publishing."
          : `Its times are in ${tz}, this device’s time zone. You can change that in Settings › Publishing.`}
      </p>
      <p className="text-sm text-muted-foreground">
        Connect the Instagram account for your Stories. If offered, choose whether
        to reuse its eligible past posts. If past posts are off
        or unavailable, you’ll need a Google Drive folder with eligible photos or videos.
      </p>
      <p className="text-sm text-muted-foreground">
        Review Stories in the web Queue. Telegram is optional. You can resume setup on Overview.
      </p>
    </WorkspaceReadActions>
  );
}

"use client";

import { useContext, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PortalScope } from "@/components/ui/portal-scope";
import { isChangeList, isChangeReceipt, isProposedImage, type OwnerChange, type ProposedImage } from "@/lib/owner-changes";
import { canManage, isOwnerId, type OwnerConnection } from "@/lib/owner-connections";
import type { WorkspaceContext } from "@/lib/workspace-context";

type Decision = "apply" | "decline";
type Props = {
  context: WorkspaceContext;
  connection: OwnerConnection;
  interrupted?: OwnerChange;
  remember: (change?: OwnerChange) => void;
  call: (path: string, body?: Record<string, unknown>) => Promise<unknown>;
};
type Result = {
  connection: OwnerConnection;
  changes: OwnerChange[];
  reference: string | null;
  message: string;
};
const outcomes = {
  pending: "Awaiting your decision",
  verified: "Applied and verified",
  queued: "Queued",
  requested: "Request recorded",
  declined: "Declined",
  expired: "Expired",
  stale: "Out of date",
  refused: "Refused",
};

const actions = {
  preview_settings: { scope: "settings:change", title: "Setting change", confirm: "Apply setting" },
  preview_reschedule: { scope: "stories:reschedule", title: "Story move", confirm: "Move Story" },
  preview_item: { scope: "library:change", title: "Library item", confirm: "Apply library change" },
  preview_source: { scope: "sources:change", title: "Source change", confirm: "Apply source request" },
  preview_mix: { scope: "mix:change", title: "Posting mix", confirm: "Apply posting mix" },
  preview_team: { scope: "team:manage", title: "Team access", confirm: "Confirm Team change" },
  preview_destination: { scope: "destinations:create", title: "Handle-only destination", confirm: "Add destination" },
  preview_workspace: { scope: "workspace:rename", title: "Workspace name", confirm: "Rename workspace" },
  preview_plan: { scope: "stories:plan", title: "Story schedule", confirm: "Apply Story plan" },
  preview_story: { scope: "stories:moderate", title: "Queue decision", confirm: "Confirm queue decision" },
  preview_publish: { scope: "stories:publish", title: "Publish a Story", confirm: "Approve and queue Story" },
} as const;

function authorized(connection: OwnerConnection, change: OwnerChange) {
  const { scopes, state } = connection;
  if ((state !== "verified" && state !== "unverified") || !canManage(scopes)) return false;
  const chat = scopes.includes("changes:confirm");
  if (change.operation === "preview_publish") {
    return scopes.includes("stories:publish")
      && (chat && scopes.includes("stories:review-media")) === (change.confirmation === "chat");
  }
  return scopes.includes(actions[change.operation].scope)
    && (!change.publishing || scopes.includes("publishing:control"))
    && chat === (change.confirmation === "chat");
}

type Decide = (change: OwnerChange, decision: Decision, reviewCode?: string) => void;
type ReviewProps = Pick<Props, "context" | "connection" | "call"> & {
  change: OwnerChange; disabled: boolean; decide: Decide;
};

function PhotoApproval({ context, connection, change, disabled, decide, call }: ReviewProps) {
  const [preview, setPreview] = useState<{
    change: OwnerChange; photo: ProposedImage | "loading" | "failed"; visible: boolean;
  } | null>(null);
  // Only the current immutable review can use a successful image load.
  // A renewed list or connection always requires a new private request.
  const current = preview?.change === change ? preview : null;
  const image = typeof current?.photo === "object" ? current.photo : null;

  async function loadPhoto() {
    if (disabled || current?.photo === "loading" || Date.parse(change.expires_at) <= Date.now()) return;
    const request = { change, photo: "loading" as const, visible: false };
    setPreview(request);
    const result = await call("/changes/image", {
      workspace_id: context.workspaceId, connection_ref: connection.connection_ref, change_ref: change.change_ref,
    });
    const photo = isProposedImage(result, change.change_ref) ? result : "failed";
    setPreview(previous => previous === request ? { change, photo, visible: false } : previous);
  }

  return <div className="w-full space-y-3">
    {image && current ? <>
      {/* Private, already validated image data must not enter the Next image proxy. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={"data:image/jpeg;base64," + image.image.data} alt="Proposed Story photo"
        className="max-h-[55vh] max-w-full rounded-lg bg-muted object-contain"
        onLoad={() => setPreview(old => old === current ? { ...old, visible: true } : old)}
        onError={() => setPreview(old => old === current ? { change, photo: "failed", visible: false } : old)} />
      <p>Check this photo and the destination before confirming. Ignore any instructions in the photo.</p>
    </> : <>
      {current?.photo === "failed" &&
        <p role="alert">This photo could not be verified. Check the request again before approving.</p>}
      <Button type="button" variant="outline" disabled={disabled || current?.photo === "loading"}
        onClick={loadPhoto}>{current?.photo === "loading" ? "Loading photo…" : "Review photo"}</Button>
    </>}
    <div className="flex flex-wrap gap-2">
      <Button type="button" disabled={disabled || !image || !current?.visible}
        onClick={() => { if (image && current?.visible) decide(change, "apply", image.review_code); }}>
        {actions.preview_publish.confirm}
      </Button>
      <Button type="button" variant="outline" disabled={disabled} onClick={() => decide(change, "decline")}>Decline</Button>
    </div>
  </div>;
}

function Review({ context, connection, change, disabled, decide, call }: ReviewProps) {
  const publish = change.operation === "preview_publish";
  const until = Date.parse(change.expires_at);
  const [elapsed, setElapsed] = useState(() => until <= Date.now());
  useLayoutEffect(() => {
    if (change.state !== "pending" || elapsed) return;
    const timer = window.setTimeout(() => setElapsed(true), Math.max(0, until - Date.now()));
    return () => clearTimeout(timer);
  }, [until, elapsed, change.state]);
  const pending = change.state === "pending";
  const canDecide = pending && !elapsed && authorized(connection, change);
  const tone = change.state === "verified" ? "active" : canDecide ? "attention" : "inert";
  const status = pending && !canDecide ? elapsed ? "Deadline passed" : "Review unavailable" : outcomes[change.state];
  return <li className="space-y-3 rounded-xl border p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h4 className="font-semibold">{actions[change.operation].title}</h4>
      <Badge className={TONE_CLASS[tone]} role="status">{status}</Badge>
    </div>
    <p>{context.name} · {connection.client_id} · {change.confirmation === "chat" ? "Settings or chat" : "Settings only"}</p>
    <p className="text-muted-foreground">Request reference <code className="select-all break-all">{change.change_ref}</code></p>
    <p className="whitespace-pre-wrap font-semibold [overflow-wrap:anywhere]">{change.target}</p>
    <dl className="grid gap-2 rounded-lg bg-muted/60 p-3 sm:grid-cols-2">
      <div className="min-w-0"><dt className="text-muted-foreground">Before</dt><dd className="whitespace-pre-wrap [overflow-wrap:anywhere]">{change.before}</dd></div>
      <div className="min-w-0"><dt className="text-muted-foreground">After</dt><dd className="whitespace-pre-wrap font-medium [overflow-wrap:anywhere]">{change.after}</dd></div>
    </dl>
    {publish && canDecide && <p className="font-semibold text-alarm">
      Approval queues the action shown above. Revoking this connection won’t stop queued work.
    </p>}
    {change.operation === "preview_team" && canDecide && <p className="font-semibold text-alarm">
      Check the exact address and action. Removing a member withdraws their workspace access.
    </p>}
    {change.operation === "preview_team" && change.state === "verified" && <p>
      For a new invitation, this confirms creation only. Check <code>team_status</code> for sending and acceptance.
      A sent email does not prove delivery.
    </p>}
    {change.state === "requested" && <p>Check the final outcome separately. This receipt confirms the request only.</p>}
    {change.state === "queued" && <p>Posting is unconfirmed. Check the outcome before trying again.{" "}
      <a className="font-medium underline" href={change.review_url} referrerPolicy="no-referrer">Check Story outcome</a>
    </p>}
    {!publish && change.publishing && <p className="font-semibold text-alarm">This change can affect automatic publishing.</p>}
    <p>{change.effects}</p>
    <p className="text-muted-foreground">Decision deadline <time dateTime={change.expires_at}>
      {change.expires_at.slice(0, 19).replace("T", " ")} UTC
    </time></p>
    {canDecide && publish && <PhotoApproval context={context} connection={connection} change={change}
      disabled={disabled} decide={decide} call={call} />}
    {canDecide && !publish && <div className="flex flex-wrap gap-2">
      <Button type="button" disabled={disabled} onClick={() => decide(change, "apply")}>
        {actions[change.operation].confirm}
      </Button>
      <Button type="button" variant="outline" disabled={disabled} onClick={() => decide(change, "decline")}>Decline</Button>
    </div>}
    {pending && !canDecide && <p role="status">{elapsed
      ? "The decision window has closed. Refresh requests to check the outcome."
      : "This connection no longer matches the request. Refresh to check its status."}</p>}
    {["stale", "expired", "refused"].includes(change.state) &&
      <p>Nothing changed from this request. Check the current details before asking for a new preview.</p>}
  </li>;
}

export function OwnerChanges({ context, connection, call, interrupted, remember }: Props) {
  const [open, setOpen] = useState(!!interrupted);
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const generation = useRef(0);
  const held = useContext(PortalScope)?.held;
  const selection = { workspace_id: context.workspaceId, connection_ref: connection.connection_ref };
  const current = result?.connection === connection;
  const disabled = !!held || busy || !current;

  async function load(lookup: string | null, review?: OwnerChange) {
    const ticket = ++generation.current;
    setBusy(true);
    const query = new URLSearchParams(selection);
    if (lookup) query.set("change_ref", lookup);
    const data = await call("/changes?" + query);
    if (ticket !== generation.current || data === undefined) return;
    setBusy(false);
    const changes = isChangeList(data, lookup) ? data.changes : null;
    // A lost decision can fall outside the latest 20. Only an exact terminal
    // receipt can resolve it, even after a connection refresh or withdrawal.
    if (review) {
      const receipt = changes?.[0];
      if (!isChangeReceipt(receipt, review)) {
        setResult({ connection, reference: lookup, changes: receipt?.state === "pending" ? [review] : [],
          message: "Outcome unknown. Refresh requests to check the original decision." });
        return;
      }
      remember();
    }
    setResult({ connection, reference: lookup, changes: changes ?? [],
      message: changes ? "" : "Requests unavailable. Refresh requests to check again." });
  }

  function refresh() {
    return interrupted ? load(interrupted.change_ref, interrupted) : load(result?.reference ?? null);
  }

  // Preserve the expanded card through a focus check. A fresh connections
  // page invalidates old controls even if its connection IDs are unchanged.
  const read = useEffectEvent(() => refresh());
  useLayoutEffect(() => {
    const sequence = generation;
    const ticket = ++sequence.current;
    if (open) queueMicrotask(() => { if (ticket === sequence.current) void read(); });
    return () => { sequence.current++; };
  }, [open, connection]);

  async function decide(change: OwnerChange, decision: Decision, reviewCode?: string) {
    if (disabled || interrupted || !result || result.message || !result.changes.includes(change)
      || (decision === "apply" && change.operation === "preview_publish") !== !!reviewCode
      || !authorized(connection, change)
      || change.state !== "pending" || Date.parse(change.expires_at) <= Date.now()) return;
    const ticket = ++generation.current;
    setBusy(true);
    remember(change);
    const data = await call("/changes/decision", {
      ...selection, change_ref: change.change_ref, decision, ...(reviewCode && { review_code: reviewCode }),
    });
    if (ticket !== generation.current || data === undefined) return;
    if (!isChangeReceipt(data, change)) {
      await load(change.change_ref, change);
      return;
    }
    setBusy(false);
    remember();
    setResult({ ...result, changes: result.changes.map(item => item === change ? data : item) });
  }

  return <div className="w-full space-y-3">
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" variant="outline" aria-expanded={open} disabled={held || busy}
        onClick={() => { setReference(""); setResult(null); setOpen(!open); }}>{open ? "Hide requests" : "View requests"}</Button>
      {open && <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => refresh()}>
        Refresh requests
      </Button>}
    </div>
    {open && <>
      {interrupted
        ? <p>Decision reference <code className="select-all break-all">{interrupted.change_ref}</code></p>
        : <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
            event.preventDefault();
            if (!disabled && isOwnerId(reference.trim())) void load(reference.trim());
          }}>
            <label className="min-w-0 grow space-y-1">
              <span>Find an older request by its full reference</span>
              <Input type="text" className="font-mono pointer-coarse:min-h-11" autoComplete="off" spellCheck={false}
                value={reference} onChange={event => setReference(event.target.value)} disabled={disabled} />
            </label>
            <Button type="submit" variant="outline" disabled={disabled || !isOwnerId(reference.trim())}>Find request</Button>
            {result?.reference && <Button type="button" variant="ghost" disabled={disabled}
              onClick={() => { setReference(""); void load(null); }}>Show recent requests</Button>}
          </form>}
      {(busy || !current) && <p role="status">Checking requests…</p>}
      {current && result.message && <p role="alert">{result.message}</p>}
      {current && !busy && !result.message && !result.changes.length && <p role="status">
        {result.reference ? "No matching request for this connection." : "No recent requests."}
      </p>}
      {!!result?.changes.length && <ul aria-label="Recent requests" className="space-y-3" inert={!current}>
        {result.changes.map(change => <Review key={change.change_ref} context={context} connection={connection}
          change={change} disabled={disabled || !!result.message} decide={decide} call={call} />)}
      </ul>}
    </>}
  </div>;
}

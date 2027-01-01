"use client";

import { useContext, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PortalScope } from "@/components/ui/portal-scope";
import { isChangeList, isChangeReceipt, type OwnerChange } from "@/lib/owner-changes";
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
  declined: "Declined",
  expired: "Expired",
  stale: "Out of date",
  refused: "Refused",
};

function authorized(connection: OwnerConnection, change: OwnerChange) {
  const { scopes, state } = connection;
  return (state === "verified" || state === "unverified") && canManage(scopes)
    && scopes.includes(change.operation === "preview_settings" ? "settings:change" : "stories:reschedule")
    && (!change.publishing || scopes.includes("publishing:control"))
    && scopes.includes("changes:confirm") === (change.confirmation === "chat");
}

function Review({ context, connection, change, disabled, decide }: Pick<Props, "context" | "connection"> & {
  change: OwnerChange; disabled: boolean; decide: (change: OwnerChange, decision: Decision) => void;
}) {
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
      <h4 className="font-semibold">{change.operation === "preview_settings" ? "Setting change" : "Story move"}</h4>
      <Badge className={TONE_CLASS[tone]} role="status">{status}</Badge>
    </div>
    <p>{context.name} · {connection.client_id} · {change.confirmation === "chat" ? "Settings or chat" : "Settings only"}</p>
    <p className="text-muted-foreground">Request reference <code className="select-all break-all">{change.change_ref}</code></p>
    <p className="font-semibold">{change.target}</p>
    <dl className="grid gap-2 rounded-lg bg-muted/60 p-3 sm:grid-cols-2">
      <div><dt className="text-muted-foreground">Before</dt><dd>{change.before}</dd></div>
      <div><dt className="text-muted-foreground">After</dt><dd className="font-medium">{change.after}</dd></div>
    </dl>
    {change.publishing && <p className="font-semibold text-alarm">This change can affect automatic publishing.</p>}
    <p>{change.effects}</p>
    <p className="text-muted-foreground">Decision deadline <time dateTime={change.expires_at}>
      {change.expires_at.slice(0, 19).replace("T", " ")} UTC
    </time></p>
    {canDecide && <div className="flex flex-wrap gap-2">
      <Button type="button" disabled={disabled} onClick={() => decide(change, "apply")}>
        {change.operation === "preview_settings" ? "Apply setting" : "Move Story"}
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

  async function decide(change: OwnerChange, decision: Decision) {
    if (disabled || interrupted || !result || result.message || !authorized(connection, change)
      || change.state !== "pending" || Date.parse(change.expires_at) <= Date.now()) return;
    const ticket = ++generation.current;
    setBusy(true);
    remember(change);
    const data = await call("/changes/decision", { ...selection, change_ref: change.change_ref, decision });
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
          change={change} disabled={disabled || !!result.message} decide={decide} />)}
      </ul>}
    </>}
  </div>;
}

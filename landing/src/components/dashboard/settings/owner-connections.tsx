"use client";

import { useContext, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { LockKeyhole, RefreshCw } from "lucide-react";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { PortalScope } from "@/components/ui/portal-scope";
import {
  isOwnerCallback, isOwnerOperationId, isOwnerPage, isOwnerReceipt, isOwnerReview, isOwnerRevoke,
  type OwnerDecision, type OwnerPage, type OwnerRequest, type OwnerReview, type OwnerScope,
} from "@/lib/owner-connections";
import { workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { selectionIsCurrent } from "@/lib/workspace-selection";
import { atReview, callOwner, synthetic, takeRequest, type OwnerProfile } from "./owner-connections-client";

type Props = { context: WorkspaceContext; profile: OwnerProfile; navigate?: (url: string) => void };
const fields: Record<OwnerScope, string> = {
  "workspace:status": "Pause and dry-run settings",
  "stories:planned": "Planned Story times in UTC and approval states",
};
const timestamp = (date: string) => new Date(date).toISOString().slice(0, 19).replace("T", " ") + " UTC";
const restart = "Start again from your client to review a new request.";

/** Only the private fixture supplies a profile. A URL never enables a connection. */
export function OwnerConnections({ context, profile, navigate }: Omit<Props, "profile"> & { profile?: OwnerProfile }) {
  const held = useContext(PortalScope)?.held;
  const enabled = !held && context.state === "active" && synthetic(profile);
  useLayoutEffect(() => {
    if (!enabled) takeRequest();
  }, [enabled]);
  if (!enabled) return null;
  return <Panel key={JSON.stringify([workspaceEditorKey(context), context.name, profile])}
    context={context} profile={profile} navigate={navigate} />;
}

type Call = (path: string, body?: Record<string, unknown>) => Promise<unknown>;

function Consent({ context, profile, navigate, call, refresh }: Props & { call: Call; refresh: () => void }) {
  const [request, setRequest] = useState<OwnerRequest | null>(null);
  const [review, setReview] = useState<OwnerReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const mounted = useRef(false);
  const receive = useEffectEvent(() => {
    const incoming = takeRequest(profile);
    if (incoming === null) return;
    // Strip the fragment immediately, then notify the still-mounted screen.
    queueMicrotask(() => {
      if (!mounted.current) return;
      if (incoming === false) setMessage(restart);
      else setRequest(incoming);
    });
  });
  useLayoutEffect(() => {
    mounted.current = true;
    receive();
    return () => { mounted.current = false; };
  }, []);
  useLayoutEffect(() => {
    if (request || message) heading.current?.focus();
    if (!review) return;
    const timer = window.setTimeout(() => {
      setRequest(null);
      setReview(null);
      setMessage("Request expired. " + restart);
    }, Math.max(0, Date.parse(review.pending_until) - Date.now()));
    return () => clearTimeout(timer);
  }, [request, review, message]);

  function current() {
    return mounted.current && atReview() && !location.hash && selectionIsCurrent(context.workspaceId);
  }

  async function choose(request: OwnerRequest) {
    if (!current() || busy) return;
    setBusy(true);
    const data = await call("/review", { workspace_id: context.workspaceId, request });
    if (!current() || data === undefined) return;
    setBusy(false);
    if (isOwnerReview(data, request) && Date.parse(data.pending_until) > Date.now()) {
      setReview(data);
    } else {
      setRequest(null);
      setMessage("Couldn’t verify this request. " + restart);
      refresh();
    }
  }

  async function decide(decision: OwnerDecision) {
    if (!request || !review || !current() || busy || Date.parse(review.pending_until) <= Date.now()) return;
    setBusy(true);
    const data = await call("/decision", {
      workspace_id: context.workspaceId, connection_ref: review.connection_ref, decision, state: request.state,
    });
    if (!current() || data === undefined) return;
    setRequest(null);
    setReview(null);
    if (Date.parse(review.pending_until) > Date.now() && isOwnerCallback(data, request.state, decision, review)) {
      setMessage("Returning to your client…");
      if (navigate) navigate(data.redirect_uri);
      else location.replace(data.redirect_uri);
    } else {
      setMessage("Decision unconfirmed. Check your connections before starting again.");
      refresh();
    }
  }

  if (message) return <h3 tabIndex={-1} ref={heading} role="status">{message}</h3>;
  if (!request) return (
    <details>
      <summary className="cursor-pointer font-medium">How to connect</summary>
      <ul className="mt-2 space-y-2 text-muted-foreground">
        {profile.clients.map(client => <li key={client.client_id}>
          {client.audience === "cli"
            ? <>In a terminal, run <code>storydump owner connect --alias studio</code>.</>
            : <>In {client.label}, open the Storydump connector and choose Connect.</>}
        </li>)}
        <li>Sign in, select one workspace and review access. Run a permitted read, then refresh here to verify it.</li>
      </ul>
    </details>
  );
  return (
    <section className="space-y-3 rounded-xl border bg-muted/40 p-4">
      <h3 ref={heading} tabIndex={-1} className="scroll-mt-8 font-semibold">
        {review ? "Review read access" : "Choose your workspace"}
      </h3>
      {review ? <>
        <p><strong>{review.client_id}</strong> · {review.audience.toUpperCase()} · {context.name} only</p>
        <ul className="space-y-2">
          {review.scopes.map(scope => <li key={scope}>
            {fields[scope]} <code className="text-xs text-muted-foreground">{scope}</code>
          </li>)}
        </ul>
        <p>Return to <strong>{new URL(review.redirect_uri).host}</strong> by {timestamp(review.pending_until)}.</p>
        {review.audience === "cli" && <p>Only allow this local callback if you started the CLI on this device.</p>}
        <p>This client may keep earlier results after you revoke access.</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" disabled={busy} onClick={() => decide("allow")}>Allow read access</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={() => decide("deny")}>Deny</Button>
        </div>
      </> : <>
        <p>Review <strong>{request.client_id}</strong> for <strong>{context.name}</strong> only.
          To use another workspace, switch first and start again from your client.</p>
        <Button type="button" disabled={busy} onClick={() => choose(request)}>
          {busy ? "Checking request…" : "Use this workspace"}
        </Button>
      </>}
    </section>
  );
}

// Created only from the explicit confirmation, then used unchanged for readback.
function newStopId() {
  return `${Date.now()}.${crypto.randomUUID()}`;
}

function Confirmation({ label, children, cancel, confirm }: {
  label: string; children: React.ReactNode; cancel: () => void; confirm: () => void;
}) {
  return <div className="w-full space-y-3 rounded-xl border p-4">
    <p role="alert">{children}</p>
    <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" autoFocus onClick={cancel}>Cancel</Button>
      <Button type="button" variant="destructive" onClick={confirm}>{label}</Button>
    </div>
  </div>;
}

function Panel(props: Props) {
  const { workspaceId, userId, name } = props.context;
  const [page, setPage] = useState<OwnerPage | null | "loading">("loading");
  const [confirm, setConfirm] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [signedOut, setSignedOut] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [stoppedAt, setStoppedAt] = useState("");
  const epoch = useRef(0);
  const pageRequest = useRef(0);
  const storageKey = `storydump.owner.stop:${props.profile.issuer}:${userId}`;

  // A stale screen must neither act on another session nor deliver its callback.
  async function call(path: string, body?: Record<string, unknown>) {
    const ticket = epoch.current;
    const response = selectionIsCurrent(workspaceId) ? await callOwner(userId, path, body) : null;
    if (ticket !== epoch.current) return;
    if (!response || response.status === 401 || !selectionIsCurrent(workspaceId)) {
      epoch.current++;
      setSignedOut(true);
      return;
    }
    return response.ok && response.status === 200 ? response.data : null;
  }

  async function refresh(cursor?: string) {
    const ticket = ++pageRequest.current;
    setPage("loading");
    setConfirm(null);
    const query = new URLSearchParams({ workspace_id: workspaceId });
    if (cursor) query.set("cursor", cursor);
    const data = await call("?" + query);
    if (data !== undefined && ticket === pageRequest.current) setPage(isOwnerPage(data) ? data : null);
  }

  async function revoke(connection_ref: string) {
    setConfirm(null);
    setPage("loading");
    const data = await call("/revoke", { workspace_id: workspaceId, connection_ref });
    if (data === undefined) return;
    setMessage(isOwnerRevoke(data) ? "Connection revoked." : "Revoke unconfirmed. Check the latest status.");
    void refresh();
  }

  async function checkStop(operation_id: string, submit = false) {
    setChecking(true);
    setPending(operation_id);
    let data = submit ? await call("/stop", { operation_id }) : null;
    if (data === undefined) return;
    if (!isOwnerReceipt(data, operation_id)) data = await call("/stop-status", { operation_id });
    if (data === undefined) return;
    setChecking(false);
    if (!isOwnerReceipt(data, operation_id)) {
      // Missing proof must not lock the member out of withdrawal. Keep the
      // original lookup independent of the list, even if it comes back empty.
      void refresh();
      return;
    }
    setStoppedAt(timestamp(data.retired_at));
    setPending(null);
    try { sessionStorage.removeItem(storageKey); } catch { /* A later check is read-only. */ }
    void refresh();
  }

  function submitStop(operation: string) {
    try { sessionStorage.setItem(storageKey, operation); } catch {
      setMessage("Can’t save the stop request in this browser. No request sent.");
      return;
    }
    epoch.current++;
    setConfirm(null);
    setMessage("");
    setStoppedAt("");
    setPage("loading");
    void checkStop(operation, true);
  }

  const open = useEffectEvent(() => {
    let saved;
    try { saved = sessionStorage.getItem(storageKey); } catch { /* Still allow ordinary reads. */ }
    if (isOwnerOperationId(saved)) void checkStop(saved);
    else void refresh();
  });
  useLayoutEffect(() => {
    const generation = epoch;
    const ticket = generation.current;
    queueMicrotask(() => {
      if (ticket === generation.current) open();
    });
    return () => { generation.current++; };
  }, []);

  if (signedOut) return <p role="alert">Sign in again and reopen Connections for your current workspace.</p>;
  const cursor = page && page !== "loading" ? page.next_cursor : null;
  return (
    <Card className="min-w-0 gap-4 rounded-2xl text-sm shadow-none [overflow-wrap:anywhere]">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="page-title flex items-center gap-2 text-lg sm:text-xl">
            <LockKeyhole aria-hidden className="size-5 text-tap-ink" />Agent connections
          </h2>
          <Badge variant="secondary">Read only</Badge>
        </div>
        <p>Assistants and CLI sessions for <strong>{name}</strong>. No media, captions, scheduling or publishing.</p>
      </CardHeader>
      <CardContent className="space-y-4">
        {!checking && <>
          {!pending && confirm !== "stop" && <Consent {...props} call={call} refresh={refresh} />}
          <section aria-label="Your connections">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
              <h3 className="font-semibold">Your connections</h3>
              <Button type="button" variant="ghost" size="sm" disabled={page === "loading"} onClick={() => refresh()}>
                <RefreshCw aria-hidden />Refresh
              </Button>
            </div>
            {message && <p role="status" className="mt-3">{message}</p>}
            {!page || page === "loading" || !page.connections.length ?
              <p role="status" className="py-4 text-muted-foreground">
                {!page ? "Connections unavailable. Refresh to check again." :
                  page === "loading" ? "Checking connections…" : "No connections in this workspace."}
              </p> :
              <ul className="divide-y">
                {page.connections.map(row => {
                  const active = row.state !== "expired" && row.state !== "revoked";
                  const tone = !active ? "inert" : row.state === "verified" ? "active" : "attention";
                  return <li key={row.connection_ref} className="flex flex-wrap items-center justify-between gap-3 py-4">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong>{row.client_id}</strong>
                        <Badge className={TONE_CLASS[tone]}>{row.state[0].toUpperCase() + row.state.slice(1)}</Badge>
                      </div>
                      <p>{row.audience.toUpperCase()} · {row.connection_ref.slice(0, 8)} · {row.scopes.map(s => fields[s]).join(" · ")}</p>
                      <p className="text-muted-foreground">
                        {row.last_read_at && <>Last verified read {timestamp(row.last_read_at)} · </>}
                        {active ? "Expires" : "Ended"} {timestamp(row.expires_at)}
                      </p>
                    </div>
                    {active && (confirm === row.connection_ref ?
                      <Confirmation label="Confirm revoke" cancel={() => setConfirm(null)} confirm={() => revoke(row.connection_ref)}>
                        Revoke this connection? The client may keep previous results.
                      </Confirmation>
                      : <Button type="button" variant="outline" size="sm" onClick={() => setConfirm(row.connection_ref)}>Revoke</Button>)}
                  </li>;
                })}
              </ul>}
            {cursor && <Button type="button" variant="outline" onClick={() => refresh(cursor)}>Older connections</Button>}
          </section>
        </>}
        <div className="space-y-3 border-t pt-4">
          {stoppedAt && <p role="status">Connections stopped at {stoppedAt}. New permissions granted later still apply.</p>}
          {pending && <p role="status">{checking ? "Checking stop…" : "Stop unconfirmed. Connections may still have access."}</p>}
          {!checking && (confirm === "stop" ?
            <Confirmation label="Confirm stop" cancel={() => setConfirm(null)} confirm={() => submitStop(newStopId())}>
              {pending && "A new stop replaces the previous receipt lookup and includes connections made since that request. "}
              Stop your active and pending connections across every workspace? Other members keep their access.
            </Confirmation> :
            <div className="flex flex-wrap gap-2">
              {pending && <Button type="button" variant="outline" onClick={() => checkStop(pending)}>Check stop status</Button>}
              <Button type="button" variant="outline" onClick={() => setConfirm("stop")}>Stop all my connections</Button>
            </div>)}
        </div>
      </CardContent>
    </Card>
  );
}

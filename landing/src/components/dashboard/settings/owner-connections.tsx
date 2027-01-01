"use client";

import { createContext, useCallback, useContext, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { LockKeyhole, RefreshCw } from "lucide-react";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { PortalScope } from "@/components/ui/portal-scope";
import {
  enrolled, isHostedProfile, isOwnerId, offers, OWNER_ISSUER, OWNER_WEB, synthetic, type OwnerProfile,
  isOwnerCallback, isOwnerOperationId, isOwnerPage, isOwnerReceipt, isOwnerReview, isOwnerRevoke,
  type OwnerConnection, type OwnerDecision, type OwnerPage, type OwnerRequest, type OwnerReview, type OwnerScope,
} from "@/lib/owner-connections";
import { hostedReads, inspectionReads, planningReads, readinessReads } from "@/lib/owner-read-tools";
import { workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { selectionIsCurrent } from "@/lib/workspace-selection";
import { atReview, callOwner, takeRequest } from "./owner-connections-client";

type Props = {
  context: WorkspaceContext;
  profile: OwnerProfile;
  navigate?: (url: string) => void;
  receiveRequest?: typeof takeRequest;
};
const fields: Record<OwnerScope, string> = {
  "workspace:status": "Pause and dry-run settings",
  "stories:planned": "Planned Story times in UTC and approval states",
  "workspace:readiness": "Account and source setup counts and issues",
  "workspace:settings": "Workspace defaults and publishing settings",
  "stories:history": "Recent Story states and posting outcomes",
};
const timestamp = (date: string) => new Date(date).toISOString().slice(0, 19).replace("T", " ") + " UTC";
const restart = "Start again from your client to review a new request.";
const stopKey = (issuer: string, actor: string) => "storydump.owner.stop:" + issuer + ":" + actor;

// Client events only. An in-flight ID must survive a client-side redirect
// even when the whole dashboard unmounts and session storage is blocked.
// Never store a receipt, credential, or authorization result here.
const pendingStops = new Map<string, string>();

function forgetStop(key: string, operation: string) {
  if (pendingStops.get(key) === operation) pendingStops.delete(key);
  try {
    if (sessionStorage.getItem(key) === operation) sessionStorage.removeItem(key);
  } catch { /* A later check is read-only. */ }
}

/** Only the private fixture may inject a profile. */
export function OwnerConnections({ context, profile, navigate }: Pick<Props, "context" | "navigate"> & { profile?: OwnerProfile }) {
  const held = useContext(PortalScope)?.held;
  const enabled = !held && context.state === "active" && synthetic(profile);
  useLayoutEffect(() => {
    if (!enabled) takeRequest();
  }, [enabled]);
  if (!enabled) return null;
  return <Panel key={JSON.stringify([workspaceEditorKey(context), context.name, profile])}
    userId={context.userId} context={context} profile={profile} navigate={navigate} />;
}

const PersonalStop = createContext<{
  userId: string;
  operation: string | null;
  remember: (operation: string | null) => void;
} | null>(null);

/** This account receipt must outlive the workspace editor during revalidation. */
export function OwnerStopScope({ userId, children }: { userId: string; children: React.ReactNode }) {
  const held = useContext(PortalScope)?.held;
  const [operation, remember] = useState<string | null>(null);
  return <PersonalStop.Provider value={{ userId, operation, remember }}>
    {held && operation && <StopLookup key={operation} userId={userId} operation={operation} />}
    {children}
  </PersonalStop.Provider>;
}

function StopLookup({ userId, operation }: { userId: string; operation: string }) {
  const [checking, setChecking] = useState(false);
  const [message, setMessage] = useState("A previous stop request is unconfirmed. Keep this page open to check the result.");
  async function check() {
    setChecking(true);
    const reply = await callOwner(userId, "/stop-status", { operation_id: operation });
    setChecking(false);
    if (reply.ok && reply.status === 200 && isOwnerReceipt(reply.data, operation)) {
      forgetStop(stopKey(OWNER_ISSUER, userId), operation);
      setMessage(`Connections stopped at ${timestamp(reply.data.retired_at)}. New permissions granted later still apply.`);
    } else {
      setMessage(reply.status === 401 ? "Sign in again to check your connections." : "Stop unconfirmed. Connections may still have access.");
    }
  }
  return <div className="mb-4 space-y-2 rounded-xl border p-4 text-sm">
    <p role="status">{message}</p>
    <Button type="button" variant="outline" disabled={checking} onClick={check}>Check stop status</Button>
  </div>;
}

type RetainedView = "consent" | "list" | null;
const RetainOnFocus = createContext<((view: RetainedView) => void) | null>(null);

/** Fetch only on the visible Connections tab, or on the account recovery screen.
 * The selection is a browser preference. The session API decides eligibility. */
export function HostedOwnerConnections(props: ({ context: WorkspaceContext } | { userId: string }) & Pick<Props, "navigate">) {
  const portal = useContext(PortalScope);
  const [view, retain] = useState<RetainedView>(null);
  // Keep an idle list in place through all three checks. For an interrupted
  // action discard the controls and reserve only the height of the last card.
  const slot = useRef<HTMLDivElement>(null);
  const holdPanel = useCallback((hold: boolean) => {
    const box = slot.current;
    if (box) {
      box.toggleAttribute("inert", hold);
      box.style.minHeight = hold ? box.offsetHeight + "px" : "";
    }
  }, []);
  const context = "context" in props ? props.context : null;
  const userId = "context" in props ? props.context.userId : props.userId;
  // A focus check makes the page inert. Keep the one-use request in place
  // only while the member is choosing, never during a call or a scope change.
  if (portal?.held && !portal.rechecking) return null;
  return <div key={context ? JSON.stringify(context) : userId} ref={slot}>
    {(!portal?.held || view) && <RetainOnFocus.Provider value={retain}>
      <HostedSelection userId={userId} holdPanel={holdPanel} rechecking={portal?.held && view === "list"}
        context={context?.state === "active" ? context : null} navigate={props.navigate} />
    </RetainOnFocus.Provider>}
  </div>;
}

type Screen = {
  userId: string;
  context: WorkspaceContext | null;
  rechecking?: boolean;
  holdPanel?: (hold: boolean) => void;
} & Pick<Props, "navigate">;

function HostedSelection({ userId, context, navigate, holdPanel, rechecking = false }: Screen) {
  const [profile, setProfile] = useState<OwnerProfile | "unavailable" | "hidden" | null>(null);
  const handoff = useRef<ReturnType<typeof takeRequest>>(null);
  const workspaceId = context?.workspaceId;
  const owner = context?.role === "owner";
  useLayoutEffect(() => {
    if (rechecking) return;
    const incoming = takeRequest();
    if (location.origin !== OWNER_WEB || !isOwnerId(userId)) return;
    if (incoming !== null) handoff.current = incoming;
    let stale = false;
    function current() {
      if (stale) return false;
      if (!workspaceId || selectionIsCurrent(workspaceId)) return true;
      setProfile("hidden");
      return false;
    }
    queueMicrotask(async () => {
      if (!current()) return;
      const response = await callOwner(userId, "/profile", undefined, workspaceId);
      if (!current()) return;
      if (response.ok && response.status === 200 && isHostedProfile(response.data)
        && (workspaceId || response.data.clients.length === 0)) {
        const offer = response.data;
        setProfile(offer.contract && !owner ? { issuer: offer.issuer, clients: offer.clients, contract: "sd3" } : offer);
      } else {
        setProfile(response.status === 404 ? "hidden" : "unavailable");
      }
    });
    return () => {
      stale = true;
      holdPanel?.(true);
    };
  }, [userId, workspaceId, owner, holdPanel, rechecking]);

  // On a failed check, release the hold only after the old controls are gone.
  useLayoutEffect(() => {
    if (profile === "hidden" || profile === "unavailable") holdPanel?.(false);
  }, [profile, holdPanel]);

  function receiveRequest() {
    const incoming = handoff.current;
    handoff.current = null;
    return incoming;
  }

  if (!profile || profile === "hidden") return null;
  if (profile === "unavailable") return <p role="status">Agent connections unavailable. Refresh to try again. {restart}</p>;
  return <Panel userId={userId} context={context} holdPanel={holdPanel} rechecking={rechecking}
    profile={profile} navigate={navigate} receiveRequest={receiveRequest} />;
}

type Call = (path: string, body?: Record<string, unknown>) => Promise<unknown>;

function readCatalog(contract: OwnerProfile["contract"]) {
  if (contract === "sd5") return inspectionReads;
  if (contract === "sd4") return readinessReads;
  return contract === "sd3" ? planningReads : hostedReads;
}

function readTools(grant: OwnerReview | OwnerConnection, scopes = grant.scopes) {
  // Synthetic fixtures have the four planning reads without a wire marker.
  const catalog = grant.resource.startsWith(OWNER_ISSUER + "/") ? readCatalog(grant.contract) : planningReads;
  return catalog.filter(tool => scopes.includes(tool.scope));
}

type AccessChoice = {
  title: string;
  contract: NonNullable<OwnerProfile["contract"]>;
  access?: string;
  suffix: string;
  only?: OwnerScope;
};
const choices: readonly AccessChoice[] = [
  { title: "Planning only", contract: "sd3", suffix: "" },
  { title: "Planning and readiness", contract: "sd4", access: "planning-and-readiness", suffix: "ready" },
  { title: "Workspace settings only", contract: "sd5", access: "settings", suffix: "settings", only: "workspace:settings" },
  { title: "Story history only", contract: "sd5", access: "history", suffix: "history", only: "stories:history" },
  { title: "All reads", contract: "sd5", access: "all-reads", suffix: "all" },
];

function clientSetup(client: OwnerProfile["clients"][number], profile: OwnerProfile, choice?: AccessChoice) {
  if (client.audience === "cli") {
    const alias = choice?.suffix ? "studio-" + choice.suffix : "studio";
    return <><strong>CLI</strong> · With Storydump installed and your OS keychain available, use a fresh alias for each new connection.
      <p className="my-2"><code>storydump owner connect --alias {alias}{choice?.access && " --access " + choice.access}</code></p>
      After approval, run <code>storydump owner list --workspace {alias}</code> with your alias to see your reads.</>;
  }
  if (client.client_id !== "storydump-codex" || profile.issuer !== OWNER_ISSUER) {
    return <>In {client.label}, open the Storydump connector and choose Connect.</>;
  }
  const server = choice?.suffix ? "storydump_" + choice.suffix : "storydump";
  const tools = readCatalog(choice?.contract ?? profile.contract).filter(tool => !choice?.only || tool.scope === choice.only);
  const scopes = [...new Set(tools.map(tool => tool.scope))].sort();
  return <>
    <strong>Codex</strong> · Add a separate entry in <code>~/.codex/config.toml</code> and run <code>codex mcp login {server}</code>.
    If the name is taken, use a fresh name in both the entry and login command.
    <pre className="mt-2 whitespace-pre-wrap break-all rounded bg-muted p-3 text-xs"><code>{`[mcp_servers.${server}]
url = "${OWNER_ISSUER}/mcp"
scopes = [${scopes.map(scope => JSON.stringify(scope)).join(", ")}]
enabled_tools = [${tools.map(tool => JSON.stringify(tool.name)).join(", ")}]

[mcp_servers.${server}.oauth]
client_id = "storydump-codex"
callback_url = "http://127.0.0.1/callback"
resource = "${OWNER_ISSUER}/mcp"`}</code></pre>
    After approval, open a new Codex session and ask which Storydump tools this connection can use.
  </>;
}

function ClientInstructions({ profile, choice }: Pick<Props, "profile"> & { choice?: AccessChoice }) {
  return <ul className="mt-2 space-y-3 break-words text-muted-foreground">
    {profile.clients.map(client => <li key={client.client_id}>{clientSetup(client, profile, choice)}</li>)}
  </ul>;
}

function Consent({ context, profile, navigate, receiveRequest, call, refresh, idle }: Props & { call: Call; refresh: () => void; idle: boolean }) {
  const [request, setRequest] = useState<OwnerRequest | null>(null);
  const [review, setReview] = useState<OwnerReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const mounted = useRef(false);
  const retain = useContext(RetainOnFocus);
  const held = useContext(PortalScope)?.held;
  useLayoutEffect(() => {
    if (!retain || busy || message || (!request && !idle)) return;
    retain(request ? "consent" : "list");
    return () => retain(null);
  }, [retain, request, busy, message, idle]);
  const receive = useEffectEvent(() => {
    const incoming = (receiveRequest ?? takeRequest)();
    if (incoming === null) return;
    // Strip the fragment immediately, then notify the still-mounted screen.
    queueMicrotask(() => {
      if (!mounted.current) return;
      if (incoming === false || !enrolled(profile, incoming)) setMessage(restart);
      else setRequest(incoming);
    });
  });
  useLayoutEffect(() => {
    mounted.current = true;
    receive();
    return () => { mounted.current = false; };
  }, [profile]);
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
    return mounted.current && !held && atReview() && !location.hash && selectionIsCurrent(context.workspaceId);
  }

  async function choose(request: OwnerRequest) {
    if (!current() || busy) return;
    setBusy(true);
    const data = await call("/review", { workspace_id: context.workspaceId, request });
    if (!current() || data === undefined) return;
    setBusy(false);
    if (isOwnerReview(data, request, profile) && Date.parse(data.pending_until) > Date.now()) {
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
  if (!profile.clients.length) return <p>New connections are unavailable for this workspace. You can still revoke access.</p>;
  if (!request) return <>
    <p>If sign-in interrupted your request, start again from your client.</p>
    <details>
      <summary className="cursor-pointer font-medium pointer-coarse:min-h-11">How to connect</summary>
      <p className="mt-2">Connect each client separately. You can add the other later. Only start a connection on your own device.</p>
      {profile.contract === "sd4" || profile.contract === "sd5" ? <>
        <p className="mt-2">Planning is the default. Only workspace owners can approve additional reads on a new connection. Existing connections keep their permissions.</p>
        {choices.filter(choice => offers(profile, choice.contract)).map(choice =>
          <details key={choice.title} className="mt-2">
            <summary className="cursor-pointer py-2 font-medium pointer-coarse:min-h-11">{choice.title}</summary>
            {choice.access === "all-reads" && <p>Includes planning, account and source readiness, workspace settings and Story history. This won’t let a client change settings or publish.</p>}
            <ClientInstructions profile={profile} choice={choice} />
          </details>)}
      </> : <ClientInstructions profile={profile} />}
      <p className="mt-2">Sign in and check the workspace and read permissions before approving. Run one listed read, then refresh here to verify access. Listing tools alone won’t verify it. Sessions expire and you can revoke individual connections at any time.</p>
    </details>
  </>;
  return (
    <section className="space-y-3 rounded-xl border bg-muted/40 p-4">
      <h3 ref={heading} tabIndex={-1} className="scroll-mt-8 font-semibold">
        {review ? "Review read access" : "Choose your workspace"}
      </h3>
      {review ? <>
        <p><strong>{review.client_id}</strong> · {review.audience.toUpperCase()} · {context.name} only</p>
        <p>Read from <strong>{review.resource}</strong> using your current Storydump session.</p>
        {review.contract && <p>
          Approve each client separately. Existing connections keep their permissions. This client can only read. It cannot change settings or publish Stories.
        </p>}
        <ul className="space-y-2">
          {review.scopes.map(scope => <li key={scope}>
            {fields[scope]} <code className="text-xs text-muted-foreground">{scope}</code>
            {review.contract && scope === "stories:planned" && <p>
              Includes daily counts in UTC and a list of planned Stories awaiting approval. Results can be partial.
            </p>}
            {scope === "workspace:readiness" && <p>
              Includes aggregate counts and suggested next steps. Account names and workspace settings stay outside this permission.
              Counts can be incomplete. Readiness doesn’t guarantee a Story will publish.
            </p>}
            {scope === "workspace:settings" && <p>
              Includes time zone, posts per day, posting hours, approval mode and timeout, reuse and skip periods,
              pause, dry run and API publishing. Individual accounts can override workspace defaults.
            </p>}
            {scope === "stories:history" && <p>
              Includes up to 199 planned and automatic Stories, their UTC slots, last change and evidence of posting.
              Results show the latest state only. A dry run or manual report doesn’t confirm publication.
              Pages can shift as Stories change. History can’t tell you whether a Story is still visible.
            </p>}
            <p className="break-words text-sm">{readTools(review, [scope]).map(tool => tool.name).join(", ")}</p>
          </li>)}
        </ul>
        <p>Return to <strong>{review.redirect_uri}</strong> by {timestamp(review.pending_until)}.</p>
        {review.redirect_uri.startsWith("http://127.0.0.1:") &&
          <p>Only allow this local callback if you started the request on this device.</p>}
        <p>This client may keep earlier results after you revoke access.</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" disabled={busy} onClick={() => decide("allow")}>Allow read access</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={() => decide("deny")}>Deny</Button>
        </div>
      </> : <>
        <p>Review <strong>{request.client_id}</strong> for <strong>{context.name}</strong> only.
          To use another workspace, <a className="underline" href="/workspaces">switch first</a> and start again from your client.</p>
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

function Panel({ userId, context: selected, profile, navigate, receiveRequest, holdPanel, rechecking }: Screen & Pick<Props, "profile" | "receiveRequest">) {
  const [detached, setDetached] = useState(false);
  const context = detached ? null : selected;
  const workspaceId = context?.workspaceId;
  const [page, setPage] = useState<OwnerPage | null | "loading">("loading");
  // On a return, deliver a new handoff with the refreshed list. Its heading
  // cannot receive focus while the previous list is still inert.
  const [consentProfile, setConsentProfile] = useState(profile);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [signedOut, setSignedOut] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [stoppedAt, setStoppedAt] = useState("");
  const [memoryOnly, setMemoryOnly] = useState(false);
  const epoch = useRef(0);
  const pageRequest = useRef(0);
  const currentCursor = useRef<string | undefined>(undefined);
  const storageKey = stopKey(profile.issuer, userId);
  const scope = useContext(PersonalStop);
  const personalStop = scope?.userId === userId && profile.issuer === OWNER_ISSUER ? scope : null;

  // A stale screen must neither act on another session nor deliver its callback.
  async function call(path: string, body?: Record<string, unknown>) {
    const ticket = epoch.current;
    // The stop and its receipt belong to the signed-in actor across workspaces.
    const personal = path === "/stop" || path === "/stop-status";
    if (!personal && (!workspaceId || !selectionIsCurrent(workspaceId))) {
      setDetached(true);
      return;
    }
    const response = await callOwner(userId, path, body);
    if (ticket !== epoch.current) return;
    if (response.status === 401) {
      epoch.current++;
      setSignedOut(true);
      return;
    }
    if (workspaceId && !selectionIsCurrent(workspaceId)) {
      setDetached(true);
      if (!personal) return;
    }
    return response.ok && response.status === 200 ? response.data : null;
  }

  async function refresh(cursor?: string, keepList = false) {
    if (!workspaceId) return;
    const ticket = ++pageRequest.current;
    if (!keepList) setPage("loading");
    currentCursor.current = cursor;
    setConfirm(null);
    const query = new URLSearchParams({ workspace_id: workspaceId });
    if (cursor) query.set("cursor", cursor);
    const data = await call("?" + query);
    if (data !== undefined && ticket === pageRequest.current) {
      setPage(isOwnerPage(data) ? data : null);
      setConsentProfile(profile);
    }
  }

  async function revoke(connection_ref: string) {
    if (!workspaceId) return;
    setConfirm(null);
    setPage("loading");
    const data = await call("/revoke", { workspace_id: workspaceId, connection_ref });
    if (data === undefined) return;
    setMessage(isOwnerRevoke(data) ? "Connection revoked." : "Revoke unconfirmed. Check the latest status.");
    void refresh();
  }

  async function checkStop(operation_id: string, mode: "check" | "submit" | "account" = "check") {
    if (mode === "account") {
      // Stay in this document. A full navigation can erase the only copy of the ID.
      setDetached(true);
      setConfirm(null);
    }
    setChecking(true);
    setPending(operation_id);
    personalStop?.remember(operation_id);
    let data = mode === "submit" ? await call("/stop", { operation_id }) : null;
    if (data === undefined) return;
    if (!isOwnerReceipt(data, operation_id)) data = await call("/stop-status", { operation_id });
    if (data === undefined) return;
    setChecking(false);
    // Leave an unconfirmed lookup available even when the list is empty.
    if (mode !== "account") void refresh();
    if (!isOwnerReceipt(data, operation_id)) return;
    setStoppedAt(timestamp(data.retired_at));
    setPending(null);
    personalStop?.remember(null);
    forgetStop(storageKey, operation_id);
  }

  function submitStop(operation: string) {
    // A confirmed stop always proceeds. Storage only enables reload recovery.
    pendingStops.delete(storageKey);
    try {
      sessionStorage.removeItem(storageKey);
      sessionStorage.setItem(storageKey, operation);
      const persisted = sessionStorage.getItem(storageKey) === operation;
      if (!persisted) pendingStops.set(storageKey, operation);
      setMemoryOnly(!persisted);
    } catch {
      pendingStops.set(storageKey, operation);
      setMemoryOnly(true);
    }
    epoch.current++;
    setConfirm(null);
    setMessage("");
    setStoppedAt("");
    setPage("loading");
    void checkStop(operation, "submit");
  }

  const open = useEffectEvent(() => {
    let saved;
    try { saved = sessionStorage.getItem(storageKey); } catch { /* Still allow ordinary reads. */ }
    const operation = pendingStops.get(storageKey) ?? personalStop?.operation;
    if (operation) {
      setMemoryOnly(saved !== operation);
      void checkStop(operation);
    } else if (isOwnerOperationId(saved)) void checkStop(saved);
    else void refresh(currentCursor.current, true);
  });
  // A second focus check must invalidate a slow list request, even before
  // the next profile arrives. Only a fresh profile starts a new list read.
  useLayoutEffect(() => {
    if (rechecking) epoch.current++;
  }, [rechecking]);
  useLayoutEffect(() => {
    const generation = epoch;
    const ticket = generation.current;
    queueMicrotask(() => {
      if (ticket === generation.current) open();
    });
    return () => { generation.current++; };
  }, [profile]);

  useLayoutEffect(() => {
    if (page !== "loading" || signedOut || !workspaceId || pending) holdPanel?.(false);
  }, [holdPanel, page, signedOut, workspaceId, pending]);

  if (signedOut) return <p role="alert">Sign in again and reopen Connections. {restart}</p>;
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
        {context
          ? <p>Assistants and CLI sessions for <strong>{context.name}</strong>. No media, captions, scheduling or publishing.</p>
          : <p>You can stop your assistants and CLI sessions across all workspaces without selecting one.</p>}
      </CardHeader>
      <CardContent className="space-y-4">
        {context && !checking && <>
          {!pending && confirm !== "stop" && <Consent context={context} profile={consentProfile} navigate={navigate}
            idle={!!page && page !== "loading" && !confirm}
            receiveRequest={receiveRequest} call={call} refresh={refresh} />}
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
                  const revocable = row.state !== "expired" && row.state !== "revoked";
                  const tone = !revocable || row.state === "blocked" ? "inert" : row.state === "verified" ? "active" : "attention";
                  const reads = readTools(row);
                  return <li key={row.connection_ref} className="flex flex-wrap items-center justify-between gap-3 py-4">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong>{row.client_id}</strong>
                        <Badge className={TONE_CLASS[tone]}>{row.state[0].toUpperCase() + row.state.slice(1)}</Badge>
                      </div>
                      <p>{row.audience.toUpperCase()} · {row.connection_ref.slice(0, 8)} · {row.scopes.map(s => fields[s]).join(" · ")}</p>
                      {row.state === "verified" || row.state === "unverified" ?
                        <details className="mt-1 break-words">
                          <summary className="cursor-pointer py-2 font-medium pointer-coarse:min-h-11">What can I read?</summary>
                          <ul className="space-y-2">
                            {reads.map(tool => <li key={tool.name}>
                              <code>{tool.name}</code> · {tool.description}
                            </li>)}
                          </ul>
                          {(row.scopes.includes("stories:planned") || row.scopes.includes("stories:history")) && <p className="mt-2 text-muted-foreground">
                            Use each read’s <code>next_offset</code> for the next page. If <code>truncated</code> is true,
                            more Stories exist beyond the read limit.
                          </p>}
                        </details> :
                        <p className="text-muted-foreground">
                          {row.state === "pending" ? "Requested reads" : "Reads on record"} · {reads.map(tool => tool.name).join(", ")}
                        </p>}
                      <p className="text-muted-foreground">
                        {row.last_read_at && <>Last verified read {timestamp(row.last_read_at)} · </>}
                        {row.state === "blocked" ? "Access unavailable. You can still revoke this connection."
                          : <>{revocable ? "Expires" : "Ended"} {timestamp(row.expires_at)}</>}
                      </p>
                    </div>
                    {revocable && (confirm === row.connection_ref ?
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
          {!context && message && <p role="status">{message}</p>}
          {context && profile.issuer === OWNER_ISSUER &&
            <p>Without a workspace, you can still {pending
              ? <button type="button" className="underline" disabled={checking}
                  onClick={() => checkStop(pending, "account")}>manage access for your account</button>
              : <a className="underline" href="/workspaces?context=connections">manage access for your account</a>}.</p>}
          {stoppedAt && <p role="status">Connections stopped at {stoppedAt}. New permissions granted later still apply.</p>}
          {pending && <p role="status">
            {checking ? "Checking stop…" : "Stop unconfirmed. Connections may still have access."}
            {memoryOnly && " Keep this page open to check the result. This browser can’t save the request for a reload."}
          </p>}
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

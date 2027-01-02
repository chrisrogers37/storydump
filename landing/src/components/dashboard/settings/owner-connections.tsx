"use client";

import { createContext, useCallback, useContext, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { LockKeyhole, RefreshCw } from "lucide-react";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { PortalScope } from "@/components/ui/portal-scope";
import {
  canManage, SUMMARY_SCOPES, usableScope, enrolled, isHostedProfile, isOwnerId, offers, OWNER_ISSUER, OWNER_WEB, synthetic, type OwnerProfile,
  isOwnerCallback, isOwnerOperationId, isOwnerPage, isOwnerReceipt, isOwnerReview, isOwnerRevoke,
  type OwnerConnection, type OwnerDecision, type OwnerPage, type OwnerRequest, type OwnerReview, type OwnerScope,
} from "@/lib/owner-connections";
import type { OwnerChange } from "@/lib/owner-changes";
import { hostedReads, inspectionReads, managementTools, planningReads, readinessReads } from "@/lib/owner-read-tools";
import { workspaceEditorKey, type WorkspaceContext } from "@/lib/workspace-context";
import { selectionIsCurrent } from "@/lib/workspace-selection";
import { OwnerChanges } from "./owner-changes";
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
  "stories:media": "Allow posted Story previews in chat",
  "changes:review": "Review requests, check outcomes and decline changes",
  "settings:change": "Change workspace and account settings",
  "stories:reschedule": "Move individual planned Stories",
  "stories:plan": "Schedule Stories and manage repeats",
  "workspace:insights": "Local forecast, content supply, account handles and activity",
  "workspace:controls": "Setup status and private Settings links",
  "workspace:rename": "Read and change the workspace name",
  "destinations:create": "Add a destination by handle without connecting Instagram",
  "team:manage": "Team · Check membership, manage invitations and remove members",
  "mix:change": "Adjust posting weights and turn connected sources on or off",
  "library:change": "Manage item eligibility, public links and automatic approval",
  "sources:change": "Manage Drive sync, approval and Instagram past-post rules",
  "stories:moderate": "Decide queue items and resolve reviews",
  "stories:publish": "Propose publishing a Story to Instagram",
  "stories:review-media": "Share proposed photos with this client",
  "publishing:control": "Allow changes that can start or speed up publishing",
  "changes:confirm": "Trust this client to confirm changes in chat",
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

function catalog(contract: OwnerProfile["contract"]) {
  if (contract === "sd6") return managementTools;
  if (contract === "sd5") return inspectionReads;
  if (contract === "sd4") return readinessReads;
  return contract === "sd3" ? planningReads : hostedReads;
}

function canRelay(scopes: readonly OwnerScope[]) {
  return scopes.includes("changes:confirm") && canManage(scopes) && (
    canManage(scopes.filter(scope => scope !== "mix:change" && scope !== "stories:publish"))
    || (scopes.includes("mix:change") && scopes.includes("publishing:control"))
    || usableScope("stories:review-media", scopes));
}

function permissionName(scope: OwnerScope, scopes: readonly OwnerScope[]) {
  if (scope === "mix:change" && !scopes.includes("publishing:control")) return "Inspect posting weights only";
  if (scope === "changes:confirm" && !canRelay(scopes)) return "No eligible changes for chat confirmation";
  return fields[scope];
}

function permittedTool(tool: { name: string; scope: OwnerScope }, scopes: readonly OwnerScope[]) {
  if (!usableScope(tool.scope, scopes)) return false;
  if (tool.name === "apply_change") return canRelay(scopes);
  if (tool.name === "preview_mix") return scopes.includes("publishing:control");
  if (tool.name === "change_targets") {
    return canManage(scopes.filter(scope => scope !== "workspace:rename" && scope !== "team:manage" && scope !== "destinations:create"));
  }
  return true;
}

function connectionTools(grant: OwnerReview | OwnerConnection, scope?: OwnerScope) {
  // Synthetic fixtures have the four planning reads without a wire marker.
  const tools = grant.resource.startsWith(OWNER_ISSUER + "/") ? catalog(grant.contract) : planningReads;
  return tools.filter(tool => (!scope || tool.scope === scope) && permittedTool(tool, grant.scopes));
}

type AccessChoice = {
  title: string;
  contract: NonNullable<OwnerProfile["contract"]>;
  access?: string;
  suffix: string;
  permissions?: readonly OwnerScope[];
};
const choices: readonly AccessChoice[] = [
  { title: "Planning only", contract: "sd3", suffix: "" },
  { title: "Planning and readiness", contract: "sd4", access: "planning-and-readiness", suffix: "ready" },
  { title: "Workspace settings only", contract: "sd5", access: "settings", suffix: "settings", permissions: ["workspace:settings"] },
  { title: "Story history only", contract: "sd5", access: "history", suffix: "history", permissions: ["stories:history"] },
  { title: "Forecast, content supply and activity", contract: "sd5", access: "insights", suffix: "insights", permissions: ["workspace:insights"] },
  { title: "Private Settings guidance", contract: "sd5", access: "controls", suffix: "controls", permissions: ["workspace:controls"] },
  { title: "All reads", contract: "sd5", access: "all-reads", suffix: "all", permissions: [...SUMMARY_SCOPES, "workspace:insights", "workspace:controls"] },
];

function clientSetup(client: OwnerProfile["clients"][number], profile: OwnerProfile, choice?: AccessChoice) {
  if (client.audience === "cli") {
    const alias = choice?.suffix ? "studio-" + choice.suffix : "studio";
    const access = choice?.access ? " --access " + choice.access : "";
    const media = choice?.permissions?.includes("stories:media") ? " --allow media" : "";
    return <><strong>CLI</strong> · With Storydump installed and your OS keychain available, use a fresh alias for each new connection.
      <p className="my-2"><code>storydump owner connect --alias {alias}{access}{media}</code></p>
      After approval, run <code>storydump owner list --workspace {alias}</code> with your alias to see your tools.</>;
  }
  if (client.client_id !== "storydump-codex" || profile.issuer !== OWNER_ISSUER) {
    return <>In {client.label}, open the Storydump connector and choose Connect.</>;
  }
  const server = choice?.suffix ? "storydump_" + choice.suffix : "storydump";
  const tools = catalog(choice?.contract ?? profile.contract).filter(tool =>
    choice?.permissions ? permittedTool(tool, choice.permissions) : tool.scope !== "stories:media");
  // Automatic publishing controls modify setting or move permissions.
  const scopes = [...new Set(choice?.permissions ?? tools.map(tool => tool.scope))].sort();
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

function PreviewTerms() {
  return <p>
    If this client explicitly requests a preview, it can receive an Instagram image or video thumbnail and may keep it after you revoke access.
    Storydump sends no captions or public links. Instagram must have confirmed the post, and a matching preview must be
    available from an active Instagram past posts source. Otherwise, use the original signed-in link to review the outcome.
  </p>;
}

function PermissionOption({ scope, checked, select, client }: {
  scope: OwnerScope; checked: boolean; select: (checked: boolean) => void; client?: string;
}) {
  return <label className="flex cursor-pointer items-start gap-3 py-2 pointer-coarse:min-h-11">
    <input type="checkbox" name={scope} className="mt-0.5 size-4 shrink-0 accent-tap-ink" checked={checked}
      onChange={event => select(event.target.checked)} />
    {fields[scope]}{client && " for " + client}
  </label>;
}

function ReadSetup({ profile, client, choice }: {
  profile: OwnerProfile; client: OwnerProfile["clients"][number]; choice?: AccessChoice;
}) {
  const [media, setMedia] = useState(false);
  if (!choice?.permissions?.includes("stories:history")) return clientSetup(client, profile, choice);
  return <>
    <PermissionOption scope="stories:media" checked={media} select={setMedia} client={client.label} />
    {clientSetup(client, profile, media ? { ...choice, permissions: [...choice.permissions, "stories:media"] } : choice)}
  </>;
}

function ClientInstructions({ profile, choice }: Pick<Props, "profile"> & { choice?: AccessChoice }) {
  return <>
    {choice?.permissions?.includes("stories:history") && <div className="mt-2 space-y-2">
      <p>Story history gives you a signed-in browser link by default. Previews are optional for each new connection.</p>
      <PreviewTerms />
    </div>}
    <ul className="mt-2 space-y-3 break-words text-muted-foreground">
      {profile.clients.map(client => <li key={client.client_id}>
        <ReadSetup profile={profile} client={client} choice={choice} />
      </li>)}
    </ul>
  </>;
}

function TeamTerms() {
  return <div className="space-y-1">
    <p>For an exact email address, this client can check membership, the latest invitation and whether an email was sent.
      It can propose inviting a member, withdrawing a pending invitation or removing a member’s workspace access.</p>
    <p>Email addresses appear in the client and the review record. The client may keep them after you withdraw access.
      Role upgrades, ownership and credentials stay private.</p>
  </div>;
}

function PublishTerms({ scopes }: { scopes: readonly OwnerScope[] }) {
  const images = usableScope("stories:review-media", scopes);
  const chat = scopes.includes("changes:confirm") && images;
  return <div className="space-y-1">
    <p>Choose one eligible Drive photo or a Story awaiting approval. Confirming can publish to Instagram.
      Withdrawing access does not cancel work already queued.</p>
    <p>{images
      ? "This client can request the proposed photo and may keep a copy after you revoke access."
      : "The proposed photo stays in Storydump."}</p>
    <p className="font-medium">{chat
      ? "Review the photo and destination in chat or Settings before confirming."
      : "To publish, review the photo and confirm in Settings. Chat approval requires both photo access and trusted chat confirmation."}</p>
  </div>;
}

function ManagementSetup({ profile, client }: { profile: OwnerProfile; client: OwnerProfile["clients"][number] }) {
  const [selected, setSelected] = useState<OwnerScope[]>([]);
  const permissions: OwnerScope[] = [...SUMMARY_SCOPES, "changes:review", ...selected];
  const flags: Partial<Record<OwnerScope, string>> = {
    "settings:change": "settings", "stories:reschedule": "reschedule", "stories:plan": "plan",
    "stories:moderate": "moderate", "library:change": "library", "sources:change": "sources",
    "mix:change": "mix", "workspace:rename": "rename", "destinations:create": "destinations", "team:manage": "team", "stories:publish": "publish",
    "stories:review-media": "review-media", "publishing:control": "publishing",
    "workspace:insights": "insights", "workspace:controls": "controls",
  };
  const publish = selected.includes("stories:publish");
  const publishing = selected.includes("publishing:control");
  const chat = selected.includes("changes:confirm");
  const access = "manage" + (Object.keys(flags) as OwnerScope[])
    .filter(scope => selected.includes(scope)).map(scope => " --allow " + flags[scope]).join("")
    + (chat ? " --confirm-in chat" : "");

  function option(scope: OwnerScope) {
    return <PermissionOption scope={scope} checked={selected.includes(scope)}
      select={checked => setSelected(checked ? [...selected, scope]
        : selected.filter(s => s !== scope && !(scope === "stories:publish" && s === "stories:review-media")))} />;
  }

  return <details className="rounded-xl border p-3">
    <summary className="cursor-pointer py-1 font-semibold pointer-coarse:min-h-11">{client.label} permissions</summary>
    <fieldset className="mt-3">
      <legend className="font-medium">What can {client.label} propose?</legend>
      {option("settings:change")}
      {option("stories:reschedule")}
      <p className="text-muted-foreground">This permission only moves non-repeating Stories.</p>
      {option("stories:plan")}
      <p className="text-muted-foreground">Choose library items and destinations, change timing and add or end a repeat rule.</p>
      {option("stories:moderate")}
      <p className="text-muted-foreground">Skip, reject, request cancellation or record the outcome of a Story. Some decisions are permanent.</p>
      {option("library:change")}
      <p className="text-muted-foreground">A public link you provide stays in the workspace history. Never use private links.</p>
      {option("sources:change")}
      <p className="text-muted-foreground">Syncing can add new items to rotation. Publishing controls also allow changes to Instagram past-post selection rules.</p>
      {option("mix:change")}
      {selected.includes("mix:change") && !publishing && <p className="text-muted-foreground">You can inspect weights. To change them or turn sources on or off, also allow publishing controls.</p>}
      {option("workspace:rename")}
      {option("destinations:create")}
      {selected.includes("destinations:create") && <p className="text-muted-foreground">The handle is unverified. Starting a schedule also requires publishing controls.</p>}
      {option("team:manage")}
      {selected.includes("team:manage") && <div className="text-muted-foreground"><TeamTerms /></div>}
      {option("stories:publish")}
      {publish && <div className="rounded-lg bg-muted/60 px-3 pb-3">
        {option("stories:review-media")}
        <PublishTerms scopes={permissions} />
      </div>}
    </fieldset>
    <fieldset className="my-3 border-t pt-2">
      <legend className="font-medium">Optional permissions</legend>
      {option("publishing:control")}
      <p className="text-muted-foreground">Includes changes like resuming automatic posting. A move alone never gives this permission.</p>
      {option("changes:confirm")}
      <p className="text-muted-foreground">{chat && !canRelay(permissions)
        ? "No selected action can be confirmed in chat."
        : chat ? "Only trust a client that shows the exact change, stops and waits for your next explicit reply. Storydump relies on the client to check your answer."
        : "You’ll need to sign in and apply each change here in Settings."}</p>
      {option("workspace:insights")}
      {option("workspace:controls")}
      {option("stories:media")}
      <div className="text-muted-foreground">
        <p>Story history gives you a signed-in browser link by default.</p>
        <PreviewTerms />
      </div>
    </fieldset>
    {canManage(permissions)
      ? <div className="space-y-2 border-t pt-3">
          {clientSetup(client, profile, { title: client.label, contract: "sd6", suffix: "manage", access, permissions })}
        </div>
      : <p className="font-medium">Choose at least one action to see the setup for {client.label}.</p>}
  </details>;
}

function ManagementChoices({ profile }: { profile: OwnerProfile }) {
  return <details className="mt-2">
    <summary className="cursor-pointer py-2 font-semibold pointer-coarse:min-h-11">Manage with review</summary>
    <div className="space-y-3">
      <p>Choose permissions separately for each new connection. Each includes all nine summary reads, account handles,
        settings summaries and references specific to that connection. The client can check and decline requests.</p>
      <p>Every change needs a separate decision. To reduce access, revoke the old connection and approve a new one with fewer permissions.</p>
      {profile.clients.map(client => <ManagementSetup key={client.client_id} client={client} profile={profile} />)}
    </div>
  </details>;
}

function ManagementTerms({ scopes }: { scopes: OwnerScope[] }) {
  const chat = canRelay(scopes);
  if (!canManage(scopes.filter(scope => scope !== "mix:change")) && !scopes.includes("publishing:control")) {
    return <p>This client can inspect posting weights. It cannot propose changes.</p>;
  }
  return <div className="space-y-2 rounded-lg border bg-background p-3">
    <p className="font-semibold">{chat ? "Settings or chat confirmation" : "Settings confirmation only"}</p>
    <p>{chat
      ? "You trust this client to show the exact change, stop and wait for your next explicit reply. It can then apply the change without a browser check. Storydump cannot verify who replied."
      : "This client can propose and decline changes. Only you can apply each change here in Settings after signing in."}</p>
    <p>{scopes.includes("publishing:control")
      ? "A change you approve can start or speed up automatic publishing."
      : "Changes that could start or speed up automatic publishing are excluded."}</p>
    {usableScope("team:manage", scopes) && <TeamTerms />}
    {usableScope("stories:publish", scopes) && <PublishTerms scopes={scopes} />}
  </div>;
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

  const management = review?.contract === "sd6";
  if (message) return <h3 tabIndex={-1} ref={heading} role="status">{message}</h3>;
  if (!profile.clients.length) return <p>New connections are unavailable for this workspace. You can still revoke access.</p>;
  if (!request) return <>
    <p>If sign-in interrupted your request, start again from your client.</p>
    <details>
      <summary className="cursor-pointer font-medium pointer-coarse:min-h-11">How to connect</summary>
      <p className="mt-2">Connect each client separately. You can add the other later. Only start a connection on your own device.</p>
      {profile.contract === "sd4" || "contracts" in profile ? <>
        <p className="mt-2">Planning is the default. Only workspace owners can approve additional permissions on a new connection. Existing connections keep their permissions.</p>
        {choices.filter(choice => offers(profile, choice.contract)).map(choice =>
          <details key={choice.title} className="mt-2">
            <summary className="cursor-pointer py-2 font-medium pointer-coarse:min-h-11">{choice.title}</summary>
            {choice.access === "all-reads" && <p>Includes thirteen reads covering planning, readiness, settings, Story history, setup, activity, content supply and local forecasts with account handles. This won’t let a client change settings or publish.</p>}
            <ClientInstructions profile={profile} choice={choice} />
          </details>)}
        {profile.contract === "sd6" && <ManagementChoices profile={profile} />}
      </> : <ClientInstructions profile={profile} />}
      <p className="mt-2">Sign in and check the workspace and permissions before approving. Run one listed read, then refresh here to verify access. Listing tools alone won’t verify it. Sessions expire and you can revoke individual connections at any time.</p>
    </details>
  </>;
  return (
    <section className="space-y-3 rounded-xl border bg-muted/40 p-4">
      <h3 ref={heading} tabIndex={-1} className="scroll-mt-8 font-semibold">
        {management ? "Review management access" : review ? "Review read access" : "Choose your workspace"}
      </h3>
      {review ? <>
        <p><strong>{review.client_id}</strong> · {review.audience.toUpperCase()} · {context.name} only</p>
        <p>{management ? "Connect to" : "Read from"} <strong>{review.resource}</strong> using your current Storydump session.</p>
        {management ? <>
          <p>Approve each client separately. Existing connections keep their permissions. Connecting alone makes no changes.</p>
          <ManagementTerms scopes={review.scopes} />
        </> : review.contract && <p>
          Approve each client separately. Existing connections keep their permissions. This client can only read. It cannot change settings or publish Stories.
        </p>}
        <ul className="space-y-2">
          {review.scopes.map(scope => <li key={scope}>
            {permissionName(scope, review.scopes)} <code className="text-xs text-muted-foreground">{scope}</code>
            {scope === "changes:review" && <p>Includes account handles, settings summaries and account and Story references specific to this connection.</p>}
            {scope === "settings:change" && <p>Includes posting defaults, approval policy, pause and account overrides. Publishing controls need separate permission.</p>}
            {scope === "stories:reschedule" && <p>Move one scheduled, non-repeating Story at a time.</p>}
            {scope === "stories:plan" && <p>Choose library items and destinations. Schedule a Story, move it or change its repeat rule.</p>}
            {scope === "stories:moderate" && <p>Skip, reject, request cancellation, stop a series or settle a review. Some outcomes are permanent. A cancellation request can arrive too late.</p>}
            {scope === "library:change" && <p>Change holds, restore rejected items, set public links and change item approval. Public links are recorded in the workspace history.</p>}
            {scope === "sources:change" && <p>Review Drive syncs and approval rules. With publishing controls, change minimum age, attribution or slides for Instagram past posts. New items may enter rotation.</p>}
            {scope === "workspace:insights" && <p>Includes local schedules, estimates, content supply, destination handles and counts of recorded outcomes. Predicted slots can change.</p>}
            {scope === "workspace:controls" && <p>Includes setup and membership counts. You complete sensitive account or access changes yourself after signing in.</p>}
            {scope === "destinations:create" && <p>The client can add an unverified handle without Instagram login. Starting its schedule also requires publishing controls.</p>}
            {scope === "workspace:rename" && <p>Workspace names will appear in this client and in the recorded decision.</p>}
            {scope === "mix:change" && <p>Changing weights or turning connected sources on or off requires publishing controls. Turning on past posts can resume Instagram reads. The enabled sources can reset to equal shares.</p>}
            {scope === "stories:publish" && <p>Includes eligible photo, account and approval references. A queued Story still needs confirmation from Instagram before it’s marked posted.</p>}
            {scope === "stories:review-media" && <p>Includes photos for this connection’s pending publications. Viewing posted photos needs separate permission.</p>}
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
              Each result includes a signed-in browser link to the outcome, without media or captions.
            </p>}
            {scope === "stories:media" && <PreviewTerms />}
            {scope !== "publishing:control" && <p className="break-words text-sm">{connectionTools(review, scope).map(tool => tool.name).join(", ")}</p>}
          </li>)}
        </ul>
        <p>Return to <strong>{review.redirect_uri}</strong> by {timestamp(review.pending_until)}.</p>
        {review.redirect_uri.startsWith("http://127.0.0.1:") &&
          <p>Only allow this local callback if you started the request on this device.</p>}
        <p>This client may keep earlier results after you revoke access.</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" disabled={busy} onClick={() => decide("allow")}>{management ? "Allow reviewed changes" : "Allow read access"}</Button>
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
  // A list refresh or withdrawal can remount the row during a decision.
  // Retain its exact preview only in this session's workspace panel.
  const [interrupted, setInterrupted] = useState<Record<string, OwnerChange | undefined>>({});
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
  const management = profile.contract === "sd6" || (page && page !== "loading"
    && page.connections.some(row => row.contract === "sd6"));
  return (
    <Card className="min-w-0 gap-4 rounded-2xl text-sm shadow-none [overflow-wrap:anywhere]">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="page-title flex items-center gap-2 text-lg sm:text-xl">
            <LockKeyhole aria-hidden className="size-5 text-tap-ink" />Agent connections
          </h2>
          <Badge variant="secondary">{management ? "Per-client permissions" : "Read only"}</Badge>
        </div>
        {context
          ? <p>Assistants and CLI sessions for <strong>{context.name}</strong>. {management
              ? "Review requests below each connection. Revoke a connection to withdraw access."
              : "No captions, scheduling or publishing."}</p>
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
                  const tools = connectionTools(row);
                  const managed = row.contract === "sd6";
                  const enabled = managed && canManage(row.scopes);
                  const active = row.state === "verified" || row.state === "unverified";
                  const permissions = row.scopes.filter(s => !active || usableScope(s, row.scopes))
                    .map(s => s === "stories:media" ? "Posted Story previews in chat" : permissionName(s, row.scopes));
                  return <li key={row.connection_ref} className="flex flex-wrap items-center justify-between gap-3 py-4">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong>{row.client_id}</strong>
                        <Badge className={TONE_CLASS[tone]}>{row.state[0].toUpperCase() + row.state.slice(1)}</Badge>
                      </div>
                      <p>{[row.audience.toUpperCase(), row.connection_ref.slice(0, 8), ...permissions].join(" · ")}</p>
                      {active && row.scopes.includes("stories:media") && !usableScope("stories:media", row.scopes) &&
                        <p>Story history access is missing. This client can’t request previews.</p>}
                      {managed && active && (enabled ? <ManagementTerms scopes={row.scopes} />
                        : <p>Change permissions are incomplete. Approve a new connection to request changes.</p>)}
                      {active ? tools.length > 0 &&
                        <details className="mt-1 break-words">
                          <summary className="cursor-pointer py-2 font-medium pointer-coarse:min-h-11">{enabled ? "What can this client do?" : "What can I read?"}</summary>
                          <ul className="space-y-2">
                            {tools.map(tool => <li key={tool.name}>
                              <code>{tool.name}</code> · {tool.description}
                            </li>)}
                          </ul>
                          {usableScope("stories:media", row.scopes) && <PreviewTerms />}
                          {(row.scopes.includes("stories:planned") || row.scopes.includes("stories:history")) && <p className="mt-2 text-muted-foreground">
                            Use each read’s <code>next_offset</code> for the next page. If <code>truncated</code> is true,
                            more Stories exist beyond the read limit.
                          </p>}
                        </details> :
                        <p className="text-muted-foreground">
                          {managed ? "Tools on record" : row.state === "pending" ? "Requested reads" : "Reads on record"} · {tools.map(tool => tool.name).join(", ")}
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
                    {managed && context.role === "owner" && row.state !== "pending" && !pending && !confirm &&
                      <OwnerChanges key={JSON.stringify([row.client_id, row.scopes, active])} context={context} connection={row} call={call}
                        interrupted={interrupted[row.connection_ref]}
                        remember={change => setInterrupted(previous => ({ ...previous, [row.connection_ref]: change }))} />}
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

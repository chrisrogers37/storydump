"use client";

import { useState } from "react";
import { CalendarDays, Check, CircleSlash, Eye, LockKeyhole, Terminal } from "lucide-react";
import { Button } from "@/components/ui/button";
import { CardTitle } from "@/components/ui/card";
import { TONE_CLASS } from "@/components/dashboard/tone";

const workspaces = { studio: "Studio", gallery: "Gallery" };
const clients = ["Claude", "Codex", "Storydump CLI"] as const;
const reads = {
  workspace_status: ["Workspace status", "Pause and dry-run settings", "workspace:status"],
  planned_stories: ["Planned Stories", "UTC times and review states only", "stories:planned"],
} as const;

type Workspace = keyof typeof workspaces;
type Read = keyof typeof reads;
type Client = (typeof clients)[number];
type Session = {
  id: number;
  workspace: Workspace;
  client: Client;
  scopes: Read[];
  state: "Unverified" | "Verified" | "Expired" | "Revoked" | "Read failed";
  last?: { read: Read; time: string };
};
type Proof = Record<
  Workspace,
  {
    workspace_status: { data: { paused: boolean; dry_run: boolean } };
    planned_stories: {
      data: { stories: { at: string; state: string }[]; next_offset: number | null; truncated: boolean };
    };
  }
>;

function active(session: Session) {
  return session.state !== "Revoked" && session.state !== "Expired";
}

function audience(client: Client) {
  return client === "Storydump CLI" ? "CLI" : "MCP";
}

function ReadResult({ session, proof }: { session: Session; proof: Proof }) {
  const last = session.last;
  if (!last) return null;
  const status = proof[session.workspace].workspace_status.data;
  const planned = proof[session.workspace].planned_stories.data;
  return (
    <div className="result">
      <small>
        Last verified read · {last.time} · {reads[last.read][0]}
      </small>
      {session.state === "Verified" &&
        (last.read === "workspace_status" ? (
          <p>
            Paused · {status.paused ? "Yes" : "No"}　 Dry run · {status.dry_run ? "On" : "Off"}
          </p>
        ) : planned.stories.length === 0 ? (
          <p>No matching planned Stories.</p>
        ) : (
          planned.stories.map((story, i) => (
            <div className="line" key={i}>
              <time>
                {story.at.slice(0, 10)} · {story.at.slice(11, 16)} UTC
              </time>
              <strong>{story.state === "scheduled" ? "Scheduled" : "Awaiting approval"}</strong>
            </div>
          ))
        ))}
    </div>
  );
}

/** Offline exercise only. No real sign-in, credential entry, network or persistence. */
export function OwnerReadsPreview({ proof }: { proof: Proof }) {
  const [workspace, select] = useState<Workspace | "">("");
  const [client, choose] = useState<Client>("Claude");
  const [scopes, allow] = useState<Read[]>(["workspace_status", "planned_stories"]);
  const [step, move] = useState<"choose" | "authorize" | "connecting">("choose");
  const [sessions, update] = useState<Session[]>([]);
  const [confirm, ask] = useState(false);
  const [notice, say] = useState("");
  const [tick, advance] = useState(0);
  const count = sessions.filter(active).length;
  const pending = step !== "choose";
  const title = workspace && workspaces[workspace];

  function reset() {
    move("choose");
    select("");
    ask(false);
  }

  function connect() {
    if (!workspace || scopes.length === 0 || step !== "connecting") return;
    update([{ id: sessions.length + 1, workspace, client, scopes, state: "Unverified" }, ...sessions]);
    say("Connection added. Choose a read below to verify access.");
    reset();
    requestAnimationFrame(() => document.getElementById("owner-connections")?.focus());
  }

  function change(session: Session, state: Session["state"], read?: Read) {
    if (!active(session) || (read && !session.scopes.includes(read))) return;
    const time = new Date(Date.UTC(2026, 11, 26, 9, tick)).toISOString().slice(11, 16) + " UTC";
    if (read) advance(tick + 1);
    update(
      sessions.map((s) =>
        s.id === session.id ? { ...s, state, last: read ? { read, time } : s.last } : s,
      ),
    );
    say(state === "Revoked" ? "Access revoked. The client may retain earlier answers." : "");
  }

  function stop() {
    update(sessions.map((s) => (active(s) ? { ...s, state: "Revoked" } : s)));
    reset();
    say("All your connections stopped. An earlier authorization cannot restore access.");
  }

  return (
    <main className="owner-preview surface-app">
      <header>
        <b>
          <span className="mark">s</span> storydump
        </b>
        <small>Offline preview · Sample data</small>
      </header>
      <div className="crumb">Settings　 /　 Personal access</div>
      <h1>Agent connections</h1>
      <p>Give an assistant or CLI session a read-only view of one workspace you belong to.</p>
      <div className="grid">
        <section className="panel">
          <div className="line">
            <CardTitle>New connection</CardTitle>
            <span className="pill">
              <LockKeyhole size={14} /> Read only
            </span>
          </div>
          <p className="intro">Nothing connects to a live service. Reload to reset this simulation.</p>
          {step === "choose" ? (
            <>
              <label htmlFor="workspace">Workspace</label>
              <select
                id="workspace"
                value={workspace}
                onChange={(e) => select(e.target.value as Workspace | "")}
              >
                <option value="">Choose one workspace</option>
                {Object.entries(workspaces).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
              <fieldset>
                <legend>Client</legend>
                <div className="choices">
                  {clients.map((c) => (
                    <Button
                      key={c}
                      variant="outline"
                      aria-pressed={client === c}
                      onClick={() => choose(c)}
                    >
                      {c}
                    </Button>
                  ))}
                </div>
              </fieldset>
              <fieldset>
                <legend>Allow these reads</legend>
                {(Object.keys(reads) as Read[]).map((key) => (
                  <label className="scope" key={key}>
                    <input
                      type="checkbox"
                      checked={scopes.includes(key)}
                      onChange={(e) =>
                        allow(e.target.checked ? [...scopes, key] : scopes.filter((s) => s !== key))
                      }
                    />
                    <span>
                      {reads[key][0]}
                      <small>{reads[key][1]}</small>
                    </span>
                  </label>
                ))}
              </fieldset>
              <Button
                disabled={!workspace || !scopes.length}
                onClick={() => {
                  say("");
                  move("authorize");
                }}
              >
                Simulate sign-in
              </Button>
            </>
          ) : (
            <>
              <h2>{step === "authorize" ? "Review access" : "Connecting…"}</h2>
              <p>
                <strong>{client}</strong> · {audience(client)} · {title} only
              </p>
              <p>Signed in as a current member. You’re sharing only the fields below.</p>
              {scopes.map((key) => (
                <div key={key} className="scope">
                  <Check size={18} />
                  <span>
                    {reads[key][1]}
                    <small>
                      {reads[key][2]} · {key}
                    </small>
                  </span>
                </div>
              ))}
              <p>Results go to {client}. It may keep what it reads after you revoke access.</p>
              <div className="actions">
                {step === "authorize" ? (
                  <Button onClick={() => move("connecting")}>Authorize read access</Button>
                ) : (
                  <Button onClick={connect}>Finish simulation</Button>
                )}
                <Button variant="outline" onClick={reset}>
                  Cancel
                </Button>
              </div>
            </>
          )}
          <div className="privacy">
            <Eye size={18} />
            <small>
              No media, captions or account details. Clients cannot approve, schedule or publish.
            </small>
          </div>
        </section>
        <div>
          <section className="panel" tabIndex={-1} id="owner-connections" aria-label="Your connections">
            <div className="line">
              <CardTitle>Your connections</CardTitle>
              <span className="pill">{count} active</span>
            </div>
            {notice && <p role="status">{notice}</p>}
            {sessions.length === 0 && (
              <div className="empty">
                <span>
                  <Terminal size={27} />
                </span>
                <h2>{pending ? "Setup in progress" : "No connections yet"}</h2>
                <p>
                  {pending
                    ? `${client} can read from ${title} only after you finish setup.`
                    : "Access is off until you authorize a client. Each connection has its own permissions."}
                </p>
              </div>
            )}
            {sessions.map((s) => (
              <article key={s.id} aria-label={s.client + " " + s.id}>
                <div className="line">
                  <strong>
                    {s.client} · {workspaces[s.workspace]}
                  </strong>
                  <span
                    className={
                      "badge " +
                      TONE_CLASS[
                        s.state === "Verified"
                          ? "active"
                          : s.state === "Read failed"
                            ? "problem"
                            : s.state === "Unverified"
                              ? "attention"
                              : "inert"
                      ]
                    }
                  >
                    {s.state}
                  </span>
                </div>
                <small>
                  {audience(s.client)} · Connection {s.id} ·{" "}
                  {s.scopes.map((key) => reads[key][0]).join(" and ")}
                </small>
                <ReadResult session={s} proof={proof} />
                {s.state === "Read failed" && (
                  <p role="alert">Read unavailable. Retry to check access.</p>
                )}
                {active(s) && (
                  <>
                    <div className="actions">
                      {s.scopes.map((key) => (
                        <Button key={key} variant="outline" onClick={() => change(s, "Verified", key)}>
                          {key === "planned_stories" ? <CalendarDays size={15} /> : <Eye size={15} />}
                          Read {reads[key][0].toLowerCase()}
                        </Button>
                      ))}
                    </div>
                    <div className="actions">
                      <Button variant="ghost" onClick={() => change(s, "Revoked")}>
                        Revoke
                      </Button>
                      <Button variant="ghost" onClick={() => change(s, "Expired")}>
                        Simulate expiry
                      </Button>
                      <Button variant="ghost" onClick={() => change(s, "Read failed")}>
                        Simulate error
                      </Button>
                    </div>
                  </>
                )}
              </article>
            ))}
            {(count > 0 || pending) &&
              (confirm ? (
                <div className="stop">
                  <p>
                    Revoke all your CLI and assistant connections across every workspace? This also
                    cancels pending setup. Other members keep their access.
                  </p>
                  <div className="actions">
                    <Button variant="destructive" onClick={stop}>
                      Confirm stop
                    </Button>
                    <Button variant="outline" onClick={() => ask(false)}>
                      Keep access
                    </Button>
                  </div>
                </div>
              ) : (
                <Button variant="ghost" onClick={() => ask(true)}>
                  <CircleSlash size={16} />
                  Stop all my connections
                </Button>
              ))}
          </section>
          <details className="panel">
            <summary>Try the local fixture</summary>
            <p>Simulated MCP resource</p>
            <code>https://fixture.invalid/mcp</code>
            <p>Simulated CLI resource</p>
            <code>https://fixture.invalid/owner</code>
            <p>
              These addresses work only in memory. Never register them. From the repository with test
              dependencies, run
            </p>
            <code>python -m tests.owner_reads.demo owner --help</code>
            <code>python -m tests.owner_reads.demo owner list --workspace studio --json</code>
            <code>python -m tests.owner_reads.demo owner planned_stories --workspace studio --json</code>
            <code>python -m tests.owner_reads.demo transcript</code>
            <p>
              The transcript compares CLI results with MCP discovery and tool calls. This screen uses the
              same sample results. Each run starts fresh.
            </p>
          </details>
        </div>
      </div>
    </main>
  );
}

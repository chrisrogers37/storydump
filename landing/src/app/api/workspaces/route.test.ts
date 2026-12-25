/**
 * `POST /api/workspaces` must send `Idempotency-Key`.
 *
 * `POST /workspaces` reaches the port through `_dispatch`, whose FIRST
 * statement refuses a keyless command (`v1.py:104-109`) before the body is
 * read, so a create without the header returns 400 and writes nothing. The
 * invariant is written down one route over
 * (`workspaces/[id]/commands/[command]/route.ts`: "`Idempotency-Key` rides on
 * EVERY call, not on the ones that look like they need it"), so the
 * assertion is that the header is SENT, not that the code looks a certain way.
 */

import { createHash } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { callBff, postJson } from "@/lib/bff";
import { createWorkspaceRefusalCopy } from "@/lib/refusal-copy";

const captured: Array<{ path: string; init?: Record<string, unknown> }> = [];

const CREATED = {
  ok: true,
  data: { id: "ws-1", name: "Northside", role: "owner", state: "active" },
} as const;

/** What the port answers a create, by what it was sent. A refusal is `{ ok: false, status, error }`. */
let portAnswer: unknown = CREATED;

vi.mock("@/lib/session", () => ({
  getSessionToken: async () => "tok-test",
  SESSION_COOKIE: "__Host-sd_session",
  WORKSPACE_COOKIE: "storydump_workspace",
}));

vi.mock("@/lib/target-api", () => ({
  targetFetch: async (path: string, _token: string | null, init?: Record<string, unknown>) => {
    captured.push({ path, init });
    return typeof portAnswer === "function" ? portAnswer(JSON.parse(String(init?.body))) : portAnswer;
  },
}));

const { POST } = await import("./route");

function req(body: unknown) {
  return new Request("https://storydump.app/api/workspaces", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }) as unknown as Parameters<typeof POST>[0];
}

describe("POST /api/workspaces", () => {
  beforeEach(() => {
    captured.length = 0;
  });

  it("sends an Idempotency-Key — the port refuses a keyless command", async () => {
    await POST(req({ name: "Northside" }));
    const headers = (captured[0]?.init?.headers ?? {}) as Record<string, string>;
    const keys = Object.keys(headers).map((k) => k.toLowerCase());
    expect(keys).toContain("idempotency-key");
    expect(headers["Idempotency-Key"]).toBeTruthy();
  });

  it("derives the key from the command and the trimmed name, via the ONE derivation", async () => {
    await POST(req({ name: "  Northside  " }));
    const headers = (captured[0].init!.headers ?? {}) as Record<string, string>;
    // `idempotencyKeyFor` is `${command}:${identity}`; the identity must be the
    // TRIMMED name's, or the same submission retried with stray whitespace would
    // key differently and create a second workspace.
    const hash = createHash("sha256").update("Northside").digest("hex");
    expect(headers["Idempotency-Key"]).toBe(`create_workspace:${hash}`);
  });

  it("keys differently for a different workspace, so distinct creates are not deduped", async () => {
    await POST(req({ name: "Northside" }));
    await POST(req({ name: "Southside" }));
    const k = (i: number) =>
      ((captured[i].init!.headers ?? {}) as Record<string, string>)["Idempotency-Key"];
    expect(k(0)).not.toBe(k(1));
  });

  it("still refuses a blank name locally, without reaching the port", async () => {
    const res = await POST(req({ name: "   " }));
    expect(res.status).toBe(400);
    expect(captured).toHaveLength(0);
  });
});

describe("POST /api/workspaces: the clock a new workspace starts on", () => {
  beforeEach(() => {
    captured.length = 0;
  });
  afterEach(() => {
    portAnswer = CREATED;
  });

  const sent = () => captured.map(({ init }) => JSON.parse(String(init?.body)));
  const refuses = (error: string, status: number) => ({ ok: false, status, error });

  it("sends the form's time zone, and answers with it", async () => {
    const res = await POST(req({ name: "Northside", tz: "Asia/Calcutta" }));
    expect(sent()).toEqual([{ name: "Northside", tz: "Asia/Calcutta" }]);
    expect(res.status).toBe(201);
    expect(await res.json()).toEqual({ ...CREATED.data, tz: "Asia/Calcutta" });
  });

  it("asks again without a time zone the database doesn't know, and answers UTC", async () => {
    portAnswer = ({ tz }: { tz?: string }) => tz ? refuses("invalid_args", 400) : CREATED;
    const res = await POST(req({ name: "Northside", tz: "Mars/Olympus" }));
    expect(sent()).toEqual([{ name: "Northside", tz: "Mars/Olympus" }, { name: "Northside" }]);
    // One submission: the refused try wrote nothing, its key included.
    expect(new Set(captured.map(({ init }) => (init!.headers as Record<string, string>)["Idempotency-Key"])).size).toBe(1);
    expect(res.status).toBe(201);
    expect(await res.json()).toEqual({ ...CREATED.data, tz: "UTC" });
  });

  it.each([undefined, null, 5, ""])("leaves out a time zone of %j, and answers UTC", async (tz) => {
    const res = await POST(req({ name: "Northside", tz }));
    expect(sent()).toEqual([{ name: "Northside" }]);
    expect(await res.json()).toMatchObject({ tz: "UTC" });
  });

  it.each([
    // It may have been created: a second try could make two.
    ["a try without an answer", "America/New_York", refuses("target_router_unreachable", 503)],
    ["a refusal that no time zone is part of", undefined, refuses("invalid_args", 400)],
  ])("asks once after %s", async (_case, tz, answer) => {
    portAnswer = answer;
    const res = await POST(req({ name: "Northside", tz }));
    expect(captured).toHaveLength(1);
    expect(res.status).toBe(answer.status);
  });
});

/**
 * The sentence a failed create shows is often the only artifact a report
 * carries, so each refusal this route gives must render a sentence of its own.
 * Driven through the browser's own wrapper (`callBff`) and the form's own table
 * (`createWorkspaceRefusalCopy`), with only the network hop replaced by a call
 * to the handler, so what is compared is what a person would see.
 */
describe("POST /api/workspaces — a refusal names its exit", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", (input: string, init?: RequestInit) =>
      POST(
        new Request(new URL(input, "https://storydump.app"), init) as unknown as Parameters<
          typeof POST
        >[0],
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    portAnswer = CREATED;
  });

  async function refusal(init: RequestInit) {
    const result = await callBff("/api/workspaces", init);
    if (result.ok) throw new Error("expected the create to be refused");
    return {
      error: result.error,
      status: result.status,
      sentence: createWorkspaceRefusalCopy(result.error, result.status),
    };
  }

  it.each([
    ["a body that is not JSON", '{"name":'],
    ["a body of null", "null"],
  ])("renders %s apart from a refusal relayed from the port", async (_case, body) => {
    // Declared JSON, so what refuses it is the parse and not the type check.
    const unreadable = await refusal({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
    // A port refusal whose body carries no `reason`, which `readError` reports
    // as `http_<status>`. Same status as the local refusal, so only the reason
    // can separate the two.
    portAnswer = { ok: false, status: 400, error: "http_400" };
    const relayed = await refusal(postJson({ name: "Northside" }));

    expect(unreadable).toMatchObject({ error: "malformed_body", status: 400 });
    expect(relayed).toMatchObject({ error: "http_400", status: 400 });
    expect(unreadable.sentence).not.toBe(relayed.sentence);
  });
});

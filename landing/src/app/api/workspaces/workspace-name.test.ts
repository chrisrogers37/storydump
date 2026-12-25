/**
 * A workspace's name on its way to the API, through the real `targetFetch` and a
 * real request. `route.test.ts` replaces `targetFetch`, so it can't see a header
 * that can't be built: one takes no character above U+00FF, and a phone types
 * the apostrophe in "Maya’s Coffee" by itself.
 */

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";

vi.mock("@/lib/session", () => ({ getSessionToken: async () => "tok-test" }));

const received: { key?: string; name: string }[] = [];
let api: Server;
let POST: typeof import("./route").POST;

beforeAll(async () => {
  api = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk as Buffer);
    received.push({
      key: req.headers["idempotency-key"] as string | undefined,
      name: JSON.parse(Buffer.concat(chunks).toString("utf8")).name,
    });
    res.writeHead(201, { "Content-Type": "application/json" }).end('{"outcome":"executed","workspace_id":"ws-1"}');
  });
  await new Promise<void>((resolve) => api.listen(0, "127.0.0.1", resolve));
  vi.stubEnv("VERCEL", "");
  vi.stubEnv("TARGET_API_URL", `http://127.0.0.1:${(api.address() as AddressInfo).port}`);
  vi.resetModules();
  ({ POST } = await import("./route"));
});

afterAll(async () => {
  vi.unstubAllEnvs();
  api.closeAllConnections();
  await new Promise<void>((resolve) => api.close(() => resolve()));
});

beforeEach(() => { received.length = 0; });

const create = (name: string) => POST(new Request("https://storydump.app/api/workspaces", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name }),
}) as unknown as Parameters<typeof POST>[0]);

it.each([
  "Northside Coffee", "Café Zoë", "Maya’s Coffee", "Łódź", "珈琲店", "☕ Northside", "👩‍🍳 Kitchen",
  "店".repeat(100), "’".repeat(100),
])("creates %j, and sends the name whole", async (name) => {
  expect((await create(name)).status).toBe(201);
  expect(received).toEqual([{ key: expect.stringMatching(/^create_workspace:[!-~]+$/), name }]);
  // The API takes 200 (`IDEMPOTENCY_KEY_MAX`).
  expect(received[0].key!.length).toBeLessThanOrEqual(200);
});

it("keeps one key for one name, and another for every other", async () => {
  for (const name of ["Maya’s Coffee", "  Maya’s Coffee ", "Maya's Coffee", "Mayas Coffee"]) await create(name);
  const [first, again, ...others] = received.map(({ key }) => key);
  expect(again).toBe(first);
  expect(new Set([first, ...others]).size).toBe(3);
});

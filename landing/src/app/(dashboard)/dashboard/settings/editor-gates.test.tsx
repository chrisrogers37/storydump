/**
 * Exercise the Settings page's own reads, schedule owner and General tab.
 * Like approvals-card.test.ts, drive returned controls without a DOM. Keep
 * the provider's state and pending transitions even when the tab disappears.
 * Calling Save directly also exercises its guard independently of disabled.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isValidElement, type ReactElement } from "react";

const env = vi.hoisted(() => ({
  guard: vi.fn(),
  workspaceFetch: vi.fn(),
  refresh: vi.fn(),
  editor: undefined as unknown,
  inProvider: false,
  provider: [] as unknown[],
  latest: { current: null as unknown },
  tab: [] as unknown[],
  slot: 0,
  restart: false,
  providerPending: 0,
  transitions: [] as Promise<unknown>[],
}));

vi.mock("@/lib/page-guards", () => ({ requireWorkspacePage: env.guard }));
vi.mock("@/lib/workspaces", () => ({ workspaceFetch: env.workspaceFetch }));
vi.mock("@/lib/target-api", () => ({ targetFetch: async () => ({ ok: true, data: { tokens: [] } }) }));
vi.mock("@/lib/session", () => ({ isUuid: () => false, getSessionToken: async () => null }));
vi.mock("next/navigation", () => ({ useSearchParams: () => null, useRouter: () => ({ refresh: env.refresh }) }));
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useContext: () => env.editor,
  useRef: () => env.latest,
  useLayoutEffect: (commit: () => void) => commit(),
  useState: (initial: unknown) => {
    const slots = env.inProvider ? env.provider : env.tab;
    const slot = env.slot++;
    if (!(slot in slots)) slots[slot] = typeof initial === "function" ? initial() : initial;
    return [slots[slot], (next: unknown) => {
      slots[slot] = typeof next === "function" ? next(slots[slot]) : next;
      env.restart = true;
    }];
  },
  useTransition: () => {
    // Only transitions started by the persistent owner survive a tab remount.
    const owner = env.inProvider;
    return [owner && env.providerPending > 0, (action: () => unknown) => {
      if (owner) env.providerPending++;
      env.transitions.push(Promise.resolve(action()).finally(() => {
        if (owner) env.providerPending--;
      }));
    }];
  },
}));

import SettingsPage from "./page";
import { OwnerStopScope } from "@/components/dashboard/settings/owner-connections";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { MixDrafts } from "@/components/dashboard/settings/mix-drafts";
import { SettingsEditorReads } from "@/components/dashboard/settings/editor-read-state";
import { AccountsTab } from "@/components/dashboard/settings/accounts-tab";
import { IntegrationsTab } from "@/components/dashboard/settings/integrations-tab";
import { GeneralTab } from "@/components/dashboard/settings/general-tab";
import { RetrySettings, ScheduleDraftProvider } from "@/components/dashboard/settings/schedule-draft";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

const saved = { posts_per_day: 3, posting_hours_start: 0, posting_hours_end: 6, tz: "UTC" };
const proxy = vi.fn();

beforeEach(() => {
  env.provider = [];
  env.transitions.length = 0;
  env.providerPending = 0;
  env.tab = [];
  vi.clearAllMocks();
  vi.stubGlobal("fetch", proxy.mockImplementation(async () => Response.json({ outcome: "executed" })));
});
afterEach(() => { vi.unstubAllGlobals(); });

function* walk(tree: unknown): Generator<ReactElement<Record<string, unknown>>> {
  if (Array.isArray(tree)) {
    for (const child of tree) yield* walk(child);
  } else if (isValidElement<Record<string, unknown>>(tree)) {
    yield tree;
    yield* walk(tree.props.children);
  }
}

function text(tree: unknown): string {
  if (Array.isArray(tree)) return tree.map(text).join("");
  if (isValidElement<{ children: unknown }>(tree)) return text(tree.props.children);
  return typeof tree === "string" || typeof tree === "number" ? String(tree) : "";
}

type Read = {
  config?: Record<string, unknown>;
  failed?: string;
  actor?: string;
  workspace?: string;
  role?: string;
  membership?: string;
};

// Match React's render-time state adjustment before exposing children.
function render<T>(component: () => T): T {
  const draw = () => {
    env.slot = 0;
    env.restart = false;
    return component();
  };
  const initial = draw();
  return env.restart ? draw() : initial;
}

async function page({
  config, failed, actor = "person", workspace = "ws", role = "admin", membership = workspace,
}: Read = {}) {
  env.guard.mockResolvedValue({
    workspaceId: workspace,
    context: { userId: actor, workspaceId: workspace, name: "WS", role, state: "active" },
    session: {
      userId: actor,
      workspaces: [{ id: membership, role }],
    },
  });
  env.workspaceFetch.mockImplementation(async (path: string) => {
    if (path === failed) return { ok: false, status: 503 };
    const lists = { accounts: { accounts: [] }, sources: { sources: [] }, stats: { media_by_state: {} } };
    const data = path === "" ? { id: workspace, state: "active", ...saved, ...config } : lists[path as keyof typeof lists] ?? {};
    return { ok: true, data };
  });

  const account = await SettingsPage({ searchParams: Promise.resolve({}) });
  expect(account.type).toBe(OwnerStopScope);
  expect(account.key).toBe(actor);
  expect(account.props.userId).toBe(actor);
  const page = account.props.children;
  expect(page.type).toBe(WorkspacePageScope);
  expect(page.props.scope.workspaceId).toBe(workspace);
  const root = page.props.children;
  expect(root.type).toBe(ScheduleDraftProvider);
  expect(root.key).toBeNull();
  env.inProvider = true;
  env.editor = render(() => ScheduleDraftProvider(root.props).props.value);
  env.inProvider = false;
  const mix = root.props.children;
  expect(mix.type).toBe(MixDrafts);
  const settings = mix.props.children;
  expect(settings.type).toBe(SettingsEditorReads);
  return [...walk(failed !== undefined ? settings.props.fallback : settings.props.children)];
}

async function card(read?: Read) {
  const general = (await page(read)).find((el) => el.type === GeneralTab)!;
  const tree = render(() => GeneralTab(general.props as Parameters<typeof GeneralTab>[0]));
  const nodes = [...walk(tree)];
  const frequency = nodes.find((el) => el.type === Input && el.props.id === "posts-per-day")?.props;
  const choices = nodes.filter((el) => el.type === Select).map((el) => el.props);
  const button = (label: string) => nodes.find((el) => el.type === Button && text(el) === label)!.props;
  const invoke = (label: string) => {
    const { onClick, type } = button(label);
    expect(type).toBe("button");
    (onClick as () => void)();
  };
  const click = async (label: string) => {
    invoke(label);
    await Promise.all(env.transitions);
  };
  return {
    text: text(tree),
    values: [frequency, ...choices].map((control) => control?.value),
    editable: !!frequency && [frequency, ...choices].every((control) => !control.disabled),
    type: (value: string) => (frequency!.onChange as (e: unknown) => void)({ target: { value } }),
    choose: (index: number, value: string) => (choices[index].onValueChange as (v: string) => void)(value),
    saveDisabled: button(text(tree).includes("Saving...") ? "Saving..." : "Save Schedule").disabled,
    invoke,
    click,
  };
}

async function blocked(read?: Read) {
  const view = await card(read);
  expect(view.saveDisabled).toBe(true);
  await view.click("Save Schedule");
  expect(proxy).not.toHaveBeenCalled();
  return view;
}

describe("Settings schedule eligibility", () => {
  it.each([
    ["owner", true],
    ["admin", true],
    ["member", false],
  ] as const)("uses the same membership for %s as the other admin reads", async (role, allowed) => {
    const view = await card({ role });
    expect(view.editable).toBe(allowed);
    expect(view.saveDisabled).toBe(!allowed);
    const asked = env.workspaceFetch.mock.calls.map(([path]) => path);
    for (const resource of ["tokens", "invitations"]) expect(asked.includes(resource)).toBe(allowed);
    await view.click("Save Schedule");
    expect(proxy).toHaveBeenCalledTimes(allowed ? 1 : 0);
  });

  it.each([["owner", true], ["admin", true], ["member", false]] as const)(
    "offers Settings account and grant management only to an authorized %s",
    async (role, isAdmin) => {
      const view = await page({ role });
      expect(view.find((node) => node.type === AccountsTab)?.props.isAdmin).toBe(isAdmin);
      const integrations = view.find((node) => node.type === IntegrationsTab)?.props;
      expect(integrations?.isAdmin).toBe(isAdmin);
      // A known member retains the read eligibility used by Sync Now.
      expect(integrations?.canSync).toBe(true);
    },
  );

  it("requires a known actor, a membership here and the right config", async () => {
    await blocked({ actor: " " });
    await blocked({ membership: "elsewhere" });
    await blocked({ config: { id: "elsewhere" } });
  });

  it.each(Object.keys(saved))("never fills in missing %s", async (key) => {
    for (const value of [null, undefined, "", " ", false]) {
      const view = await blocked({ config: { [key]: value } });
      expect(view.editable).toBe(false);
      expect(view.text).not.toContain("Posts go out at");
    }
  });

  it.each([
    { posts_per_day: 0 }, { posts_per_day: 51 }, { posts_per_day: 2.5 },
    { posting_hours_end: 24 }, { posting_hours_start: -1 }, { posting_hours_start: "0" },
    { tz: "Not/AZone" }, { tz: "+02:00" },
  ])("rejects malformed schedule reads %o", async (config) => { await blocked({ config }); });

  it("checks the raw fields again on Save, before coercing anything", async () => {
    for (const value of ["", " ", "0", "51", "1e1", "1.2", "5x"]) {
      (await card()).type(value);
      expect((await blocked()).values[0]).toBe(value);
    }
    (await card()).type("4");
    for (const [index, original] of ["0", "6", "UTC"].entries()) {
      (await card()).choose(index, "");
      (await blocked()).choose(index, original);
    }
    (await card()).choose(2, "Unknown/Zone");
    await blocked();
  });

  it("adopts all four refreshed values while clean and sends sourced midnight in one command", async () => {
    expect((await card()).values).toEqual(["3", "0", "6", "UTC"]);
    const read = { config: { posts_per_day: 5, posting_hours_start: 22, posting_hours_end: 0, tz: "Asia/Tokyo" } };
    const updated = await card(read);
    expect(updated.values).toEqual(["5", "22", "0", "Asia/Tokyo"]);
    updated.type("08");
    await (await card(read)).click("Save Schedule");
    expect(proxy).toHaveBeenCalledOnce();
    const [url, init] = proxy.mock.calls[0];
    expect(url).toBe("/api/workspaces/ws/commands/settings_change");
    expect(JSON.parse(init.body).settings).toEqual({ ...read.config, posts_per_day: 8 });
  });
});

describe("Settings schedule drafts across refreshes", () => {
  it.each(["", "accounts", "sources", "stats"])("hides the tab on failed '%s' and holds even an unchanged recovery", async (failed) => {
    (await card()).type("07");
    const beforeFailure = await card();
    const fallback = await page({ failed });
    expect(fallback.some((el) => el.type === RouterUnavailable)).toBe(true);
    expect(fallback.some((el) => el.type === GeneralTab)).toBe(false);
    expect(fallback.some((el) => el.type === RetrySettings)).toBe(true);
    // Even if an old activation reached the handler after the page changed,
    // it cannot send the draft from before the failed read.
    await beforeFailure.click("Save Schedule");
    expect(proxy).not.toHaveBeenCalled();
    RetrySettings().props.onClick();
    expect(env.refresh).toHaveBeenCalledOnce();
    const recovered = await blocked();
    expect(recovered.values).toEqual(["07", "0", "6", "UTC"]);
    await recovered.click("Keep my edits");
    expect(proxy).not.toHaveBeenCalled();
    await (await card()).click("Save Schedule");
    expect(proxy).toHaveBeenCalledOnce();
    expect(JSON.parse(proxy.mock.calls[0][1].body).settings).toEqual({ ...saved, posts_per_day: 7 });
  });

  it.each([
    { posts_per_day: 5 }, { posting_hours_start: 23 }, { posting_hours_end: 0 }, { tz: "Asia/Tokyo" },
  ])("holds a draft after observing %o even if the original tuple returns", async (config) => {
    (await card()).type("4");
    expect((await card()).saveDisabled).toBe(false);
    await blocked({ config });
    const held = await blocked();
    expect(held.values[0]).toBe("4");
    await held.click("Reload saved schedule");
    expect((await card()).values[0]).toBe("3");
    expect(proxy).not.toHaveBeenCalled();
  });

  it("shows the new schedule, keeps raw edits on review and requires review again on another change", async () => {
    (await card()).type("04");
    const changed = { config: { tz: "Asia/Tokyo" } };
    const held = await blocked(changed);
    expect(held.text).toContain("3 per day · 12 AM to 6 AM (Asia/Tokyo)");
    expect(held.values).toEqual(["04", "0", "6", "UTC"]);
    await held.click("Keep my edits");
    const reviewed = await card(changed);
    expect(reviewed.values).toEqual(held.values);
    expect(reviewed.saveDisabled).toBe(false);
    const newer = { config: { ...changed.config, posting_hours_end: 12 } };
    const heldAgain = await blocked(newer);
    await reviewed.click("Save Schedule");
    expect(proxy).not.toHaveBeenCalled();
    await heldAgain.click("Reload saved schedule");
    expect((await card(newer)).values).toEqual(["3", "0", "12", "Asia/Tokyo"]);
    expect(proxy).not.toHaveBeenCalled();
  });

  it("hides an unfinished draft on an incomplete read and revalidates after review", async () => {
    (await card()).type("1.");
    expect((await blocked({ config: { tz: null } })).values).not.toContain("1.");
    const held = await blocked();
    expect(held.values[0]).toBe("1.");
    await held.click("Keep my edits");
    expect((await blocked()).values[0]).toBe("1.");
  });

  it.each([{ actor: "another" }, { workspace: "another" }, { role: "member" }])(
    "discards the draft when identity or confirmed access changes %o", async (change) => {
      (await card()).type("7");
      expect((await card(change)).values[0]).toBe("3");
      expect((await card()).values[0]).toBe("3");
    },
  );
});

describe("Settings schedule saves", () => {
  const refusal = "You do not have permission to change this.";
  const forbidden = () => Response.json({ detail: "forbidden" }, { status: 403 });

  it("keeps the write locked after General unmounts, then shows the refusal on the returning tab", async () => {
    const write = Promise.withResolvers<Response>();
    proxy.mockReturnValueOnce(write.promise);
    (await card()).type("07");
    const before = await card();
    before.invoke("Save Schedule");
    before.invoke("Save Schedule"); // Before the first pending render.
    env.tab = [];
    const remounted = await card();
    expect(remounted.values[0]).toBe("07");
    expect(remounted.editable).toBe(false);
    expect(remounted.saveDisabled).toBe(true);
    remounted.type("5");
    remounted.invoke("Saving...");
    expect(proxy).toHaveBeenCalledOnce();
    expect((await card()).values[0]).toBe("07");
    write.resolve(forbidden());
    await Promise.all(env.transitions);
    const rejected = await card();
    expect(rejected.saveDisabled).toBe(false);
    expect(rejected.text).toContain(refusal);
    expect(env.refresh).not.toHaveBeenCalled();
    rejected.type("08");
    expect((await card()).text).not.toContain(refusal);
  });

  it.each([{ actor: "another" }, { workspace: "another" }, { role: "member" }])(
    "drops both visible and delayed refusals on context change %o", async (change) => {
      proxy.mockResolvedValueOnce(forbidden());
      await (await card()).click("Save Schedule");
      expect((await card()).text).toContain(refusal);
      expect((await card(change)).text).not.toContain(refusal);
      expect((await card()).text).not.toContain(refusal);

      const write = Promise.withResolvers<Response>();
      proxy.mockReturnValueOnce(write.promise);
      (await card()).type("07");
      (await card()).invoke("Save Schedule");
      await card(change);
      write.resolve(forbidden());
      await Promise.all(env.transitions);
      expect((await card(change)).text).not.toContain(refusal);
      expect((await card()).text).not.toContain(refusal);
    },
  );

  it("retains a review hold if the read changes during a save", async () => {
    const write = Promise.withResolvers<Response>();
    proxy.mockReturnValueOnce(write.promise);
    (await card()).type("07");
    (await card()).invoke("Save Schedule");
    const changed = { config: { tz: "Asia/Tokyo" } };
    const pending = await card(changed);
    pending.invoke("Keep my edits");
    pending.invoke("Reload saved schedule");
    write.resolve(Response.json({ outcome: "executed" }));
    await Promise.all(env.transitions);
    const recovered = await card(changed);
    expect(recovered.values[0]).toBe("07");
    expect(recovered.saveDisabled).toBe(true);
    expect(recovered.text).not.toContain("Schedule saved.");
    expect(proxy).toHaveBeenCalledOnce();
  });

  it.each([
    { config: { posts_per_day: 7 } },
    { config: { tz: "Asia/Tokyo" } },
    { workspace: "another" },
    { actor: "another" },
    { role: "member" },
  ])("retires a saved confirmation when the next read changes %o", async (change: Read) => {
    (await card()).type("04");
    await (await card()).click("Save Schedule");
    const confirmed = { config: { posts_per_day: 4 } };
    expect((await card(confirmed)).text).toContain("Schedule saved.");
    const next = { ...change, config: { ...confirmed.config, ...change.config } };
    expect((await card(next)).text).not.toContain("Schedule saved.");
    expect((await card(confirmed)).text).not.toContain("Schedule saved.");
  });
});

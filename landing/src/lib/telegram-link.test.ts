/**
 * Linking a Telegram identity, browser half (#1172; #1157).
 *
 * The link is NAVIGATED TO, so its guard sits at the navigation: only
 * `https://t.me/<bot>?start=link-…` may be opened, never an arbitrary URL the
 * proxy happened to return.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  isTelegramLink,
  requestTelegramLink,
  identityFrom,
  telegramLinkRefusalCopy,
  isTelegramGroupLink,
  requestTelegramGroupLink,
  telegramGroupLinkRefusalCopy,
  removeTelegramGroup,
  removeTelegramGroupRefusalCopy,
  telegramUnlinkRefusalCopy,
  unlinkTelegram,
} from "./telegram-link";

let captured: { url: string; init: RequestInit }[];

function stubFetch(body: unknown, status = 200) {
  captured = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      captured.push({ url, init });
      return {
        ok: status >= 200 && status < 300,
        status,
        json: async () => body,
      } as unknown as Response;
    }),
  );
}

beforeEach(() => vi.unstubAllGlobals());

describe("isTelegramLink", () => {
  it("accepts a t.me deep link carrying a link- start payload", () => {
    expect(isTelegramLink("https://t.me/storydump_app_bot?start=link-abc123")).toBe(true);
  });

  it("pins the product's bot when the site knows it", () => {
    expect(
      isTelegramLink("https://t.me/storydump_app_bot?start=link-abc", "storydump_app_bot"),
    ).toBe(true);
    expect(isTelegramLink("https://t.me/evil_bot?start=link-abc", "storydump_app_bot")).toBe(
      false,
    );
    expect(isTelegramLink("https://t.me/@storydump_app_bot?start=link-abc", "storydump_app_bot")).toBe(
      false,
    );
  });

  it.each([
    "http://t.me/storydump_app_bot?start=link-abc",
    "https://t.me.evil.example/storydump_app_bot?start=link-abc",
    "https://evil-t.me/storydump_app_bot?start=link-abc",
    "https://t.me:8443/storydump_app_bot?start=link-abc",
    "https://t.me/storydump_app_bot?start=inv-abc",
    "https://t.me/storydump_app_bot",
    "not a url",
  ])("refuses %s", (value) => {
    expect(isTelegramLink(value)).toBe(false);
  });
});

describe("requestTelegramLink", () => {
  it("asks the proxy for a link and returns it with its lifetime", async () => {
    stubFetch({ link: "https://t.me/storydump_app_bot?start=link-abc", expiresInSeconds: 900 });
    const result = await requestTelegramLink();
    expect(captured[0].url).toBe("/api/me/telegram/link");
    expect(captured[0].init.method).toBe("POST");
    expect(result).toEqual({
      ok: true,
      link: "https://t.me/storydump_app_bot?start=link-abc",
      expiresInSeconds: 900,
    });
  });

  it("refuses a link that is not a Telegram deep link, at the line before navigation", async () => {
    stubFetch({ link: "https://evil.example/?start=link-abc", expiresInSeconds: 900 });
    const result = await requestTelegramLink();
    expect(result).toEqual({ ok: false, error: "malformed_link", status: 200 });
  });

  it("carries the proxy's refusal by name", async () => {
    stubFetch({ error: "unauthenticated" }, 401);
    const result = await requestTelegramLink();
    expect(result).toEqual({ ok: false, error: "unauthenticated", status: 401 });
  });

  it("reports an unreachable app as such", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
    expect(await requestTelegramLink()).toEqual({ ok: false, error: "unreachable", status: 0 });
  });
});

describe("telegramLinkRefusalCopy", () => {
  it("says the bot is not set up when the API refuses 503", () => {
    expect(telegramLinkRefusalCopy("http_503")).toMatch(/not set up/i);
  });

  it("has a sentence for the unknown case that promises nothing", () => {
    expect(telegramLinkRefusalCopy("mystery")).toMatch(/nothing changed/i);
  });
});

describe("identityFrom", () => {
  it("names the attached Telegram identity", () => {
    expect(identityFrom([{ provider: "telegram", display_name: "Sam R" }], "telegram")).toEqual({
      displayName: "Sam R",
    });
  });

  it("is linked-without-a-name when the identity carries none", () => {
    expect(identityFrom([{ provider: "telegram" }], "telegram")).toEqual({ displayName: null });
  });

  it("distinguishes an absent identity from an unreadable list", () => {
    expect(identityFrom([{ provider: "google" }], "telegram")).toBeNull();
    expect(identityFrom(undefined, "telegram")).toBeUndefined();
  });
});

describe("isTelegramGroupLink — the group picker link, pinned to our bot", () => {
  const BOT = "storydump_app_bot";
  it("accepts the startgroup link with a bind- payload for our bot", () => {
    expect(isTelegramGroupLink(`https://t.me/${BOT}?startgroup=bind-abc`, BOT)).toBe(true);
  });
  it("refuses a link- payload, another bot, http, another host, and no payload", () => {
    expect(isTelegramGroupLink(`https://t.me/${BOT}?startgroup=link-abc`, BOT)).toBe(false);
    expect(isTelegramGroupLink("https://t.me/other_bot?startgroup=bind-abc", BOT)).toBe(false);
    expect(isTelegramGroupLink(`http://t.me/${BOT}?startgroup=bind-abc`, BOT)).toBe(false);
    expect(isTelegramGroupLink(`https://evil.example/${BOT}?startgroup=bind-abc`, BOT)).toBe(false);
    expect(isTelegramGroupLink(`https://t.me/${BOT}?startgroup=bind-`, BOT)).toBe(false);
    expect(isTelegramGroupLink(`https://t.me/${BOT}?start=bind-abc`, BOT)).toBe(false);
  });
});

describe("requestTelegramGroupLink", () => {
  const WS = "11111111-1111-4111-8111-111111111111";
  let captured: { url: string; init: RequestInit }[] = [];
  function stub(body: unknown, status = 200) {
    captured = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        captured.push({ url, init });
        return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
      }),
    );
  }
  it("asks the workspace's proxy and returns the link and its lifetime", async () => {
    stub({ link: "https://t.me/storydump_app_bot?startgroup=bind-abc", expiresInSeconds: 900 });
    const result = await requestTelegramGroupLink(WS);
    expect(captured[0].url).toBe(`/api/workspaces/${WS}/telegram/bind-link`);
    expect(captured[0].init.method).toBe("POST");
    expect(result).toEqual({
      ok: true,
      link: "https://t.me/storydump_app_bot?startgroup=bind-abc",
      expiresInSeconds: 900,
    });
  });
  it("carries the proxy's refusal by name", async () => {
    stub({ error: "insufficient_role" }, 403);
    expect(await requestTelegramGroupLink(WS)).toEqual({ ok: false, error: "insufficient_role", status: 403 });
  });
});

describe("telegramGroupLinkRefusalCopy", () => {
  it("names the admin floor on a role refusal", () => {
    expect(telegramGroupLinkRefusalCopy("insufficient_role")).toMatch(/admin/i);
    expect(telegramGroupLinkRefusalCopy("http_403")).toMatch(/admin/i);
  });
  it("says the deployment is not set up on a 503", () => {
    expect(telegramGroupLinkRefusalCopy("http_503")).toMatch(/not set up/i);
  });
  it("sends a person whose Telegram was unlinked since the page loaded to a reload first", () => {
    expect(telegramGroupLinkRefusalCopy("link_telegram_first")).toBe(
      "Your Telegram account is no longer linked to your Storydump account. Reload this page, link it, then add the group.",
    );
  });
  it("does not read a 409 without a name as that", () => {
    expect(telegramGroupLinkRefusalCopy("http_409")).toBe(telegramGroupLinkRefusalCopy("something_unforeseen"));
  });
});

describe("removeTelegramGroup", () => {
  const WS = "11111111-1111-4111-8111-111111111111";
  const BINDING = "44444444-4444-4444-8444-444444444444";
  it("sends a DELETE to the workspace's binding route", async () => {
    stubFetch({ bindingId: BINDING, state: "revoked" });
    expect(await removeTelegramGroup(WS, BINDING)).toEqual({ ok: true });
    expect(captured[0].url).toBe(`/api/workspaces/${WS}/bindings/${BINDING}`);
    expect(captured[0].init.method).toBe("DELETE");
  });
  it.each([
    { body: undefined, status: 204 },
    { body: {}, status: 200 },
    { body: { bindingId: BINDING }, status: 200 },
    { body: { bindingId: WS, state: "revoked" }, status: 200 },
    { body: { bindingId: BINDING, state: "active" }, status: 200 },
    { body: { error: "malformed_response" }, status: 502 },
  ])("requires a matching revocation from the proxy ($status, $body)", async ({ body, status }) => {
    stubFetch(body, status);
    expect(await removeTelegramGroup(WS, BINDING)).toEqual({ ok: false, error: "malformed_response", status });
  });
  it("carries the proxy's refusal by name", async () => {
    stubFetch({ error: "http_404" }, 404);
    expect(await removeTelegramGroup(WS, BINDING)).toEqual({
      ok: false,
      error: "http_404",
      status: 404,
    });
  });
});

describe("unlinkTelegram", () => {
  it("sends a DELETE to the person's own Telegram proxy", async () => {
    stubFetch({ outcome: "unlinked" });
    expect(await unlinkTelegram()).toEqual({ ok: true });
    expect(captured[0].url).toBe("/api/me/telegram");
    expect(captured[0].init.method).toBe("DELETE");
  });

  it("carries the proxy's refusal by name", async () => {
    stubFetch({ error: "last_identity" }, 409);
    expect(await unlinkTelegram()).toEqual({
      ok: false,
      error: "last_identity",
      status: 409,
    });
  });
});

describe("removeTelegramGroupRefusalCopy", () => {
  it("names the admin floor on a role refusal, and that nothing changed", () => {
    for (const reason of ["insufficient_role", "http_403"]) {
      expect(removeTelegramGroupRefusalCopy(reason)).toMatch(/admin/i);
      expect(removeTelegramGroupRefusalCopy(reason)).toMatch(/nothing changed/i);
    }
  });
  it("sends a gone group back to a reload", () => {
    expect(removeTelegramGroupRefusalCopy("http_404")).toMatch(/reload/i);
  });
  it("falls back to a sentence that says nothing changed", () => {
    expect(removeTelegramGroupRefusalCopy("http_500")).toMatch(/nothing changed/i);
  });
});

describe("telegramUnlinkRefusalCopy", () => {
  it("says why the only identity stays linked", () => {
    expect(telegramUnlinkRefusalCopy("last_identity")).toMatch(/stays linked/i);
  });
  it("says it is still linked on anything else", () => {
    expect(telegramUnlinkRefusalCopy("http_500")).toMatch(/still linked/i);
  });
  it("does not read a 409 without a name as the only identity", () => {
    expect(telegramUnlinkRefusalCopy("http_409")).toBe(telegramUnlinkRefusalCopy("something_unforeseen"));
  });
});

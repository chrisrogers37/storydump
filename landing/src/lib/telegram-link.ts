import { callBff, postJson } from "./bff";
import { isHttpsUrlOnHost } from "./redirect-guard";
import { notAuthenticatedCopy, unreachableCopy } from "./refusal-copy";
import { botName } from "./telegram-bot";

/**
 * Linking a Telegram identity, browser side.
 *
 * The API mints a one-shot `t.me/<bot>?start=link-<state>` link for the
 * signed-in user (`POST /api/v1/me/telegram/link`); tapping it in Telegram
 * sends `/start link-<state>` to the bot, which names that user's account and
 * asks for a Confirm. Only the Confirm, pressed in the person's own private
 * chat with the bot, attaches their Telegram account to that user. This
 * module asks for the link, guards it before it is opened, and reads
 * "already linked" off the session's identities.
 */

/** The one host a link from this flow may point at. */
const TELEGRAM_HOST = "t.me";
const LINK_PREFIX = "link-";

/**
 * HTTPS, Telegram's short host exactly (equality on `host`, so a lookalike or
 * a non-default port is refused), the PRODUCT'S bot when the site knows it
 * (`NEXT_PUBLIC_TELEGRAM_BOT_NAME` — a link to some other bot must not be
 * opened from a control labelled "link your account"), and a `start` payload
 * of THIS flow's kind — an invitation link (`inv-`) is a different door.
 */
export function isTelegramLink(value: string, bot: string | undefined = botName): boolean {
  if (!isHttpsUrlOnHost(value, TELEGRAM_HOST)) return false;
  const parsed = new URL(value);
  if (bot && parsed.pathname !== `/${bot}`) return false;
  const start = parsed.searchParams.get("start") ?? "";
  return start.startsWith(LINK_PREFIX) && start.length > LINK_PREFIX.length;
}

/**
 * The API's `STATE_TTL_SECONDS`, mirrored — the fallback when a response
 * omits `expires_in_seconds`, never `0`.
 *
 * The sentence a person reads ("expires after 15 minutes") derives from it
 * (`LINK_TTL_MINUTES_FALLBACK`): two numbers for one fact is how the sentence
 * and the link come to disagree about when the link dies.
 */
export const LINK_TTL_SECONDS_FALLBACK = 900;

/** The same span, as the sentence on the Integrations card says it. */
export const LINK_TTL_MINUTES_FALLBACK = LINK_TTL_SECONDS_FALLBACK / 60;

export type TelegramLinkResult =
  | { ok: true; link: string; expiresInSeconds: number }
  | { ok: false; error: string; status: number };

/** Ask for a fresh link. Returns it rather than opening it: the caller owns
 * the navigation, so a refusal renders instead of a page that did nothing. */
export async function requestTelegramLink(): Promise<TelegramLinkResult> {
  const result = await callBff("/api/me/telegram/link", postJson({}));
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }

  const link = result.data.link;
  if (typeof link !== "string" || !isTelegramLink(link)) {
    return { ok: false, error: "malformed_link", status: result.status };
  }
  const expiresInSeconds =
    typeof result.data.expiresInSeconds === "number"
      ? result.data.expiresInSeconds
      : 0;
  return { ok: true, link, expiresInSeconds };
}

/** A sentence for a refusal. Every branch says what happened to the data. */
export function telegramLinkRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "http_503":
      return "Telegram linking is not set up on this deployment yet. Nothing changed.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "malformed_link":
      return "Storydump could not produce a Telegram link. Nothing changed — report this if it repeats.";
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not start Telegram linking. Nothing changed — try again shortly.";
}

export type TelegramUnlinkResult =
  | { ok: true }
  | { ok: false; error: string; status: number };

/**
 * Remove the signed-in user's own Telegram identity (`fn_identity_unlink`). Nothing
 * linked answers ok too: the account ends with no Telegram either way.
 */
export async function unlinkTelegram(): Promise<TelegramUnlinkResult> {
  const result = await callBff("/api/me/telegram", { method: "DELETE" });
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  if (result.data.outcome !== "unlinked" && result.data.outcome !== "not_linked") {
    return { ok: false, error: "malformed_response", status: result.status };
  }
  return { ok: true };
}

/** A sentence for an unlink refusal. Every branch says what happened. */
export function telegramUnlinkRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "last_identity":
      return "This Telegram account is the only way into your Storydump account, so it stays linked.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not unlink Telegram. It is still linked — try again shortly.";
}

/**
 * One provider's identity in `/me`'s list. Only a complete list can establish
 * absence (null). An unreadable list (undefined) cannot confirm an unlink. A
 * linked identity can be nameless.
 */
export function identityFrom(
  identities: unknown,
  wanted: "google" | "telegram",
): { displayName: string | null } | null | undefined {
  if (!Array.isArray(identities)) return undefined;
  const providers = new Set<string>();
  let found = null;
  for (const row of identities) {
    const provider = row?.provider;
    if ((provider !== "google" && provider !== "telegram") || providers.has(provider)) return undefined;
    providers.add(provider);
    const name = row.display_name;
    if (name != null && typeof name !== "string") return undefined;
    if (provider === wanted) found = { displayName: name?.trim() || null };
  }
  return found;
}

// --- Telegram groups: the workspace-level bind link --------------------------

const BIND_PREFIX = "bind-";

/**
 * Our bot's `startgroup` link with a `bind-` payload — the link that opens
 * Telegram's group picker and binds the chosen group to a workspace. Pinned to
 * the configured bot for the same reason `isTelegramLink` is.
 */
export function isTelegramGroupLink(value: string, bot: string | undefined = botName): boolean {
  if (!isHttpsUrlOnHost(value, TELEGRAM_HOST)) return false;
  const parsed = new URL(value);
  if (bot && parsed.pathname !== `/${bot}`) return false;
  const start = parsed.searchParams.get("startgroup") ?? "";
  return start.startsWith(BIND_PREFIX) && start.length > BIND_PREFIX.length;
}

export async function requestTelegramGroupLink(workspaceId: string): Promise<TelegramLinkResult> {
  const result = await callBff(
    `/api/workspaces/${workspaceId}/telegram/bind-link`,
    postJson({}),
  );
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  const link = result.data.link;
  if (typeof link !== "string" || !isTelegramGroupLink(link)) {
    return { ok: false, error: "malformed_link", status: result.status };
  }
  const expiresInSeconds =
    typeof result.data.expiresInSeconds === "number"
      ? result.data.expiresInSeconds
      : 0;
  return { ok: true, link, expiresInSeconds };
}

/**
 * The command a person can send IN the group when Telegram did not deliver
 * the picker's `/start` (the bot was already a member): `/start@<bot> <payload>`.
 * The door parses the `@bot` suffix Telegram appends in groups.
 */
export function startCommandFor(groupLink: string, bot: string | undefined = botName): string {
  const payload = new URL(groupLink).searchParams.get("startgroup") ?? "";
  return bot ? `/start@${bot} ${payload}` : `/start ${payload}`;
}

export function telegramGroupLinkRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "link_telegram_first":
      // The button shows only while the page has the person as linked, so the page is out of date.
      return "Your Telegram account is no longer linked to your Storydump account. Reload this page, link it, then add the group.";
    case "insufficient_role":
    case "http_403":
      return "You need to be an admin of this workspace to add a Telegram group.";
    case "http_503":
      return "Telegram is not set up on this deployment yet. Nothing changed.";
  }
  return telegramLinkRefusalCopy(reason);
}

// --- Removing a Telegram group -----------------------------------------------

export type RemoveTelegramGroupResult =
  | { ok: true }
  | { ok: false; error: string; status: number };

/**
 * Remove a bound group from the workspace — a revoke on the API side, never a
 * delete: cards still queued for it are dropped, and a fresh bind link brings
 * it back.
 */
export async function removeTelegramGroup(
  workspaceId: string,
  bindingId: string,
): Promise<RemoveTelegramGroupResult> {
  const result = await callBff(
    `/api/workspaces/${workspaceId}/bindings/${bindingId}`,
    { method: "DELETE" },
  );
  if (!result.ok) {
    return { ok: false, error: result.error, status: result.status };
  }
  if (result.data.bindingId !== bindingId || result.data.state !== "revoked") {
    return { ok: false, error: "malformed_response", status: result.status };
  }
  return { ok: true };
}

export function removeTelegramGroupRefusalCopy(reason: unknown): string {
  switch (reason) {
    case "not found":
    case "http_404":
      return "That group is no longer bound here. Reload the page.";
    case "insufficient_role":
    case "http_403":
      return "You need to be an admin of this workspace to remove a Telegram group. Nothing changed.";
    case "unauthenticated":
    case "http_401":
      return notAuthenticatedCopy("Nothing changed.");
    case "unreachable":
    case "target_router_unreachable":
      return unreachableCopy("Nothing changed");
  }
  return "Could not remove that group. Nothing changed — try again shortly.";
}

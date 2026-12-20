"use client";

import { Send } from "lucide-react";

import { useState } from "react";
import { TELEGRAM_ID } from "@/lib/fragment-scroll";
import { CopyButton } from "@/components/setup/copy-button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Notice } from "@/components/ui/notice";
import {
  LINK_TTL_MINUTES_FALLBACK,
  removeTelegramGroup,
  removeTelegramGroupRefusalCopy,
  requestTelegramGroupLink,
  requestTelegramLink,
  startCommandFor,
  telegramGroupLinkRefusalCopy,
  telegramLinkRefusalCopy,
  telegramUnlinkRefusalCopy,
  unlinkTelegram,
} from "@/lib/telegram-link";
import type { ChannelBinding } from "@/lib/types";
import { TONE_CLASS } from "@/components/dashboard/tone";

/**
 * Telegram — the IDENTITY link and the GROUP links, on one card.
 *
 * The two halves look alike and are not the same thing. The identity link is
 * about the PERSON: it attaches a Telegram account to a
 * Storydump user, once, across every workspace. The group link is about THIS
 * WORKSPACE: it binds a chat that this workspace's approval cards
 * go to. That is why they mint through different functions, say different
 * sentences, and why only the group half has an error slot of its own.
 *
 * ── Why these stay two blocks and not one component ──────────────────────
 *
 * A shared `OneShotLinkBlock` would carry everything that differs
 * between them: the anchor label, the resting button's label AND its class,
 * the wrapper's class, the instructions (including a copyable group
 * command), the error slot, and where
 * the TTL sentence goes — the identity half states it up front, before any
 * link exists, and the group half states it inside the explanation
 * afterwards. Seven props is the same duplication with indirection in front
 * of it, so they stay two blocks.
 *
 * ── Removing a group ─────────────────────────────────────────────────────
 *
 * An admin can remove a bound group. It asks first, inline under
 * the row, because the one thing a person is likely to get wrong is what
 * removal does NOT do: cards already posted stay in the group, and the bot is
 * not made to leave it. The API revokes the binding and drops the cards still
 * queued for it; adding the group again brings it back.
 */
import { SettingWriteStatus, useSettingsWrite } from "./editor-read-state";

/** Whole minutes a minted link lasts; the fallback when the reply gave none. */
function ttlMinutes(seconds = 0) {
  return Math.round(seconds / 60) || LINK_TTL_MINUTES_FALLBACK;
}

export function TelegramCard({
  workspaceId,
  telegramLinked,
  telegramDisplayName,
  bindings,
  canRemoveGroups,
  onError,
  onNotice,
}: {
  workspaceId: string;
  /** Personal identity status, or null when the session could not read it. */
  telegramLinked: boolean | null;
  /** Who that identity is, so a link tapped by the wrong person is visible. */
  telegramDisplayName: string | null;
  /** The Telegram chats this WORKSPACE's cards go to; null = could not be loaded. */
  bindings: ChannelBinding[] | null;
  /** Admin or owner: removing a group is an admin act, like binding one. */
  canRemoveGroups: boolean;
  /** The tab owns the banner both cards speak through. */
  onError: (message: string | null) => void;
  onNotice: (message: string | null) => void;
}) {
  const [telegramLink, setTelegramLink] = useState<{
    link: string;
    expiresInSeconds: number;
  } | null>(null);
  const [linkingTelegram, setLinkingTelegram] = useState(false);
  const [confirmingUnlink, setConfirmingUnlink] = useState(false);
  const [groupLink, setGroupLink] = useState<{
    link: string;
    expiresInSeconds: number;
    pickerOpened: boolean;
  } | null>(null);
  const [mintingGroupLink, setMintingGroupLink] = useState(false);
  const [groupLinkError, setGroupLinkError] = useState<string | null>(null);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const boundGroups = (bindings ?? []).filter((b) => b.state === "active");
  const bindingIds = boundGroups.map(({ id }) => id).sort();
  const groupWrite = useSettingsWrite("telegram-bindings", bindings === null ? undefined : bindingIds.join(","));
  const identityWrite = useSettingsWrite("telegram-identity", telegramLinked ?? undefined);
  const groupStartHeld = confirmingUnlink || identityWrite.blocked || groupWrite.blocked;


  /**
   * Mint the Telegram deep link and SHOW it rather than navigate: the tap has
   * to happen inside Telegram, on whatever device the person has it on, so a
   * same-tab `location.assign` to `t.me` would strand a desktop browser on
   * Telegram's web landing page. An anchor opens it where Telegram is
   * installed; the raw link is there to copy to a phone.
   */
  async function linkTelegram() {
    if (telegramLinked !== false || identityWrite.blocked || linkingTelegram) return;
    onError(null);
    onNotice(null);
    setLinkingTelegram(true);
    const result = await requestTelegramLink();
    setLinkingTelegram(false);
    if (!result.ok) {
      onError(telegramLinkRefusalCopy(result.error));
      return;
    }
    setTelegramLink({
      link: result.link,
      expiresInSeconds: result.expiresInSeconds,
    });
  }

  /**
   * Remove the person's own Telegram identity (`fn_identity_unlink`), after the
   * confirm step has said what it costs. Memberships stay; the API keeps an
   * identity that is the account's only one and says so.
   */
  async function unlinkOwnTelegram() {
    if (!confirmingUnlink || !telegramLinked || identityWrite.blocked || mintingGroupLink) return;
    onError(null);
    onNotice(null);
    setTelegramLink(null);
    setGroupLink(null);
    setGroupLinkError(null);
    const result = await identityWrite.submit(false, async () => {
      const reply = await unlinkTelegram();
      return reply.ok ? { ok: true, data: { outcome: "executed" } } : reply;
    }, {
      sessionValue(user) {
        const linked = (user as { telegramLinked?: unknown } | null)?.telegramLinked;
        return typeof linked === "boolean" ? linked : undefined;
      },
    });
    setConfirmingUnlink(false);
    if (result && !result.ok) onError(telegramUnlinkRefusalCopy(result.error));
  }

  /** Mint the group-picker link and SHOW it, like the identity link. */
  async function addTelegramGroup() {
    if (!canRemoveGroups || !telegramLinked || groupStartHeld || mintingGroupLink) return;
    setGroupLinkError(null);
    setMintingGroupLink(true);
    const result = await requestTelegramGroupLink(workspaceId);
    setMintingGroupLink(false);
    if (!result.ok) {
      setGroupLinkError(telegramGroupLinkRefusalCopy(result.error));
      return;
    }
    setGroupLink({
      link: result.link,
      expiresInSeconds: result.expiresInSeconds,
      pickerOpened: false,
    });
  }

  /** Revoke one bound chat, after the inline confirm. */
  async function removeGroup(bindingId: string) {
    if (!canRemoveGroups || groupWrite.blocked || !bindingIds.includes(bindingId)) return;
    onError(null);
    onNotice(null);
    setConfirmingId(null);
    const expected = bindingIds.filter((id) => id !== bindingId).join(",");
    const result = await groupWrite.submit(expected, async () => {
      const response = await removeTelegramGroup(workspaceId, bindingId);
      return response.ok ? { ok: true, data: { outcome: "executed" } } : response;
    });
    if (result && !result.ok) onError(removeTelegramGroupRefusalCopy(result.error));
  }

  return (
    <Card>
      <CardHeader>
        <h2 id={TELEGRAM_ID} tabIndex={-1} className="page-title flex scroll-mt-6 items-center gap-2 text-lg leading-tight sm:text-xl">
          <Send aria-hidden className="size-5 text-tap-ink" />Telegram
        </h2>
      </CardHeader>
      <CardContent className="space-y-3">
        {telegramLinked == null ? (
          <p className="text-sm text-muted-foreground">
            Telegram link status is unavailable. Reload to check again.
          </p>
        ) : telegramLinked ? (
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Badge variant="secondary" className={TONE_CLASS.active}>
                Linked
              </Badge>
              <p className="text-sm text-muted-foreground">
                {telegramDisplayName
                  ? `Telegram account "${telegramDisplayName}" is linked to your Storydump account.`
                  : "A Telegram account is linked to your Storydump account."}{" "}
                If that is not you, unlink it.
              </p>
            </div>
            {confirmingUnlink ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm">
                  Unlink this Telegram account? Your taps on approval cards and
                  your messages in Telegram groups stop counting as you until
                  you link again, and a workspace that sends cards to this
                  Telegram account&apos;s private chat stops sending them there
                  until then. Your workspaces stay as they are.
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={unlinkOwnTelegram}
                    disabled={identityWrite.blocked || mintingGroupLink}
                  >
                    {identityWrite.sending ? "Unlinking..." : "Unlink Telegram"}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmingUnlink(false)}
                    disabled={identityWrite.blocked || mintingGroupLink}
                  >
                    Keep it linked
                  </Button>
                </div>
              </div>
            ) : (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setConfirmingUnlink(true)}
                disabled={identityWrite.blocked || mintingGroupLink}
              >
                Unlink
              </Button>
            )}
          </div>
        ) : (
          <>
            <p className="text-sm text-muted-foreground">
              Link your Telegram account to approve posts and receive
              notifications there. Linking is per person, not per workspace, and
              the link below works once and expires after{" "}
              {ttlMinutes(telegramLink?.expiresInSeconds)}{" "}
              minutes.
            </p>
            {telegramLink ? (
              <div className="space-y-2">
                <Button asChild>
                  <a
                    href={telegramLink.link}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Open Telegram to finish linking
                  </a>
                </Button>
                <p className="break-all font-mono text-xs text-muted-foreground">
                  {telegramLink.link}
                </p>
                <p className="text-xs text-muted-foreground">
                  <strong>Do not share this link.</strong> Whoever confirms it
                  links their Telegram to your account. Tap Start in the chat
                  that opens: the bot names this account and asks you to
                  confirm. Tap Confirm, then reload this page; it shows Linked
                  once you have confirmed. Asking for a new link retires this
                  one.
                </p>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={linkTelegram}
                  disabled={linkingTelegram || identityWrite.blocked}
                >
                  {linkingTelegram ? "Preparing link..." : "Get a new link"}
                </Button>
              </div>
            ) : (
              <Button
                variant="outline"
                onClick={linkTelegram}
                disabled={linkingTelegram || identityWrite.blocked}
              >
                {linkingTelegram ? "Preparing link..." : "Link Telegram"}
              </Button>
            )}
          </>
        )}
        {identityWrite.confirmed
          ? <p role="status" className="text-sm">Telegram unlinked. Link it again here whenever you like.</p>
          : <SettingWriteStatus write={identityWrite} />}
        <div className="border-t pt-3">
          <p className="text-sm font-medium">Telegram groups</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Every group listed here receives this workspace&apos;s approval cards
            and notices.
          </p>
          {canRemoveGroups && (
            <p className="mt-2 text-sm">
              <strong>Used this group in another workspace?</strong> Choose a
              different group. Removing a group won’t transfer it, even if you
              own both workspaces.
            </p>
          )}
          {bindings === null ? (
            <p className="mt-2 text-sm text-muted-foreground">
              Bound groups could not be loaded just now. Reload to try again.
            </p>
          ) : boundGroups.length > 0 ? (
            <ul className="mt-2 space-y-2 text-sm">
              {boundGroups.map((b) => (
                <li key={b.id} className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant="secondary"
                      className={TONE_CLASS.active}
                    >
                      Bound
                    </Badge>
                    <span className="min-w-0 break-all text-muted-foreground">
                      {b.channel === "telegram_dm" ? "Direct chat" : "Group chat"}{" "}
                      · id {b.external_ref}
                    </span>
                    {canRemoveGroups && confirmingId !== b.id && (
                      <Button
                        variant="outline"
                        size="sm"
                        className="ml-auto"
                        onClick={() => {
                          onError(null);
                          setConfirmingId(b.id);
                        }}
                        disabled={groupWrite.blocked}
                      >
                        Remove
                      </Button>
                    )}
                  </div>
                  {canRemoveGroups && confirmingId === b.id && (
                    <div className="space-y-2 rounded-md border border-red-200 bg-red-50 p-3">
                      {b.channel === "telegram_dm" ? (
                        <>
                          <p className="text-sm font-medium">
                            Remove this direct chat from the workspace?
                          </p>
                          <p className="text-xs text-muted-foreground">
                            Approval cards and notices stop going to this
                            private chat, and any still waiting to be sent are
                            dropped. Cards already sent stay in the chat.
                          </p>
                        </>
                      ) : (
                        <>
                          <p className="text-sm font-medium">
                            Remove this group from the workspace?
                          </p>
                          <p className="text-xs text-muted-foreground">
                            Approval cards and notices stop going to it, and
                            any still waiting to be sent are dropped. Cards
                            already posted stay in the group&apos;s history,
                            and the bot stays in the group — remove it in
                            Telegram if you want it gone. Adding the group again
                            brings it back to this workspace; it cannot then be
                            added to another one.
                          </p>
                        </>
                      )}
                      <div className="flex flex-wrap gap-2">
                        <Button
                          variant="destructive"
                          size="sm"
                          onClick={() =>
                            removeGroup(b.id)
                          }
                          disabled={groupWrite.blocked}
                        >
                          {groupWrite.sending
                            ? "Removing..."
                            : b.channel === "telegram_dm"
                              ? "Remove chat"
                              : "Remove group"}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => setConfirmingId(null)}
                          disabled={groupWrite.blocked}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-muted-foreground">
              No Telegram group is connected to this workspace yet.
            </p>
          )}
          <SettingWriteStatus write={groupWrite} />
          {groupLinkError && (
            <p className="mt-2 text-sm text-red-700">{groupLinkError}</p>
          )}
          {!canRemoveGroups || !telegramLinked || bindings === null ? (
            <p className="mt-3 text-sm text-muted-foreground">
              {!canRemoveGroups
                ? "Only an admin can add a Telegram group."
                : telegramLinked == null
                  ? "Check your Telegram link status before adding a group."
                  : !telegramLinked
                    ? "Link your Telegram account before adding a group."
                    : "Check the current groups before adding another."}
            </p>
          ) : groupLink && !confirmingUnlink ? (
            <div className="mt-3 space-y-3" inert={groupStartHeld || mintingGroupLink}>
              <div className="space-y-2 rounded-lg border p-3">
                <p className="text-sm font-semibold">Bot already in the group?</p>
                <p className="text-sm text-muted-foreground">
                  Copy this command and paste it into the group from your linked
                  account. Check that it includes the <code>bind-</code> code
                  before sending.
                </p>
                <CopyButton
                  key={groupLink.link}
                  value={startCommandFor(groupLink.link)}
                  label="Copy command"
                  className="w-full"
                />
              </div>
              <p className="text-sm font-semibold">Need to add the bot?</p>
              <Button asChild>
                <a
                  href={groupLink.link}
                  onClick={() => setGroupLink({ ...groupLink, pickerOpened: true })}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  Open Telegram to choose a group
                </a>
              </Button>
              {groupLink.pickerOpened && (
                <Notice>
                  <strong>No confirmation from Storydump?</strong> Select{" "}
                  <strong>Get a new link</strong> before retrying. If this group
                  was connected to another workspace, use a different group.
                  If the bot is already in the group you want, copy and send the
                  new command from your linked account.
                </Notice>
              )}
              <p className="select-all break-all font-mono text-xs text-muted-foreground">{groupLink.link}</p>
              <p className="text-sm text-muted-foreground">
                The link and command share a single-use code that expires after{" "}
                {ttlMinutes(groupLink.expiresInSeconds)} minutes.
                Once the bot confirms in the group, reload this page.
              </p>
              <Button
                variant="ghost"
                size="sm"
                onClick={addTelegramGroup}
                disabled={mintingGroupLink || groupStartHeld}
              >
                {mintingGroupLink ? "Preparing link..." : "Get a new link"}
              </Button>
            </div>
          ) : (
            <Button
              variant="outline"
              className="mt-3"
              onClick={addTelegramGroup}
              disabled={mintingGroupLink || groupStartHeld}
            >
              {mintingGroupLink ? "Preparing link..." : "Add a Telegram group"}
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

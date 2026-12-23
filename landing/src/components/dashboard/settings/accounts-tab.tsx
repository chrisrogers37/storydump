"use client";

import { Instagram } from "lucide-react";

import { createContext, useContext, useState, type ReactNode } from "react";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { TONE_CLASS } from "@/components/dashboard/tone";
import { BeingDeleted } from "@/components/dashboard/being-deleted";
import { Notice } from "@/components/ui/notice";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogClose,
} from "@/components/ui/dialog";
import { disableAccountRefusalCopy, submitDisableAccount } from "@/lib/command-client";
import {
  connectControlFor,
  destinationConnectionCaption,
  destinationHandle,
  destinationName,
  destinationStateBadge,
} from "@/lib/destination";
import { RESOLVED_IN } from "@/lib/conditions";
import { PROVIDER_SETTINGS } from "@/lib/provider-settings";
import type { Destination } from "@/lib/types";
import { SettingWriteStatus, useSettingsWrite } from "./editor-read-state";
import { EndingConnection } from "./ending-connection";
import { useCheckSchedule } from "./settings-tabs";
import { ConnectChoiceDialog } from "./connect-choice-dialog";
import { CHECK_CONNECTION_ACCOUNTS_COPY, useAccountConnection } from "./use-account-connection";

const AccountConnectionContext = createContext<ReturnType<typeof useAccountConnection> | null>(null);

/** Keep recovery mounted inside Connections so leaving the panel pauses handoffs. */
export function AccountConnectionScope({ workspaceId, children }: {
  workspaceId: string;
  children: ReactNode;
}) {
  const connection = useAccountConnection(workspaceId);
  return <AccountConnectionContext.Provider value={connection}>{children}</AccountConnectionContext.Provider>;
}

/** The existing Add and per-row connection and removal controls. */
interface AccountsTabProps {
  accounts: Destination[];
  workspaceId: string;
  isAdmin: boolean;
}

export function AccountsTab({ accounts, workspaceId, isAdmin }: AccountsTabProps) {
  const accountIds = accounts.map(({ id }) => id).sort();
  const removal = useSettingsWrite("instagram-removal", accountIds.join(","));
  const [error, setError] = useState<string | null>(null);
  const [removingDialogOpen, setRemovingDialogOpen] = useState<string | null>(null);
  const connection = useContext(AccountConnectionContext);
  const openSchedule = useCheckSchedule();
  const beingDeleted = useContext(BeingDeleted);
  if (!connection) throw new Error("Missing Settings account connection scope");
  if (beingDeleted) return <EndingConnection provider="instagram" names={accounts.map(destinationName)} />;
  const { choice, issue } = connection;
  const canConnect = (accountId: string | null) =>
    isAdmin && !removal.blocked && (accountId === null || accountIds.includes(accountId));
  const connectHeld = !canConnect(null) || connection.loadingAction !== null || issue !== null;
  const retryHeld = issue?.kind === "retry" && (!canConnect(issue.target.accountId) || connection.loadingAction !== null);
  const openConnection = (accountId: string | null, button: HTMLElement) => {
    if (connectHeld || !canConnect(accountId)) return;
    setError(null);
    void connection.open({ workspaceId, accountId }, button);
  };
  const showAccounts = issue === null || issue.kind === "retry";

  /**
   * Remove = the port's `disable_account`. The row
   * leaves the list; connecting the same account again brings it back.
   */
  async function removeAccount(accountId: string) {
    if (connectHeld || choice || !accountIds.includes(accountId)) return;
    setError(null);
    const next = accountIds.filter((id) => id !== accountId).join(",");
    const result = await removal.submit(next, () => submitDisableAccount(workspaceId, accountId));
    setRemovingDialogOpen(null);
    if (result && !result.ok) setError(disableAccountRefusalCopy(result.error, result.status));
  }

  return (
    <div className="space-y-5">
      {error && (
        <Notice tone="error" className="mb-4" onDismiss={() => setError(null)}>
          {error}
        </Notice>
      )}
      {issue && (
        <Notice tone={issue.kind === "retry" || issue.kind === "return_retry" ? "error" : "info"}>
          <div className="space-y-2">
            {issue.kind === "retry" ? (
              <>
                <p>{issue.message}</p>
                <Button type="button" size="sm" onClick={() => { if (!retryHeld) connection.retry(); }} disabled={retryHeld}>
                  {issue.label}
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={connection.cancelRetry} disabled={connection.loadingAction !== null}>
                  Cancel
                </Button>
              </>
            ) : issue.kind === "checking" ? (
              <p role="status">Checking Instagram accounts and publishing settings…</p>
            ) : issue.kind === "workspace" ? (
              <>
                <p>We can’t confirm the selected workspace. {CHECK_CONNECTION_ACCOUNTS_COPY}</p>
                <a href="/workspaces" className="underline underline-offset-2">Choose workspace</a>
              </>
            ) : (
              <>
                <p>{issue.kind === "return_retry"
                  ? "We don’t know yet whether Instagram connected. Choose Retry status to check again."
                  : issue.changed
                    ? "Instagram access is now active in this workspace. Open Connections to see the current account."
                    : "No new Instagram connection was found. Open Connections to see your accounts or try again."}</p>
                <div className="flex flex-wrap gap-3">
                  {issue.kind === "return_retry" ? (
                    <Button type="button" size="sm" onClick={connection.retry}>Retry status</Button>
                  ) : (
                    <a href={RESOLVED_IN.accounts.href} className="underline underline-offset-2"
                      onClick={(event) => { if (!connection.checkScope()) event.preventDefault(); }}>Open Connections</a>
                  )}
                  <a href="/workspaces" className="underline underline-offset-2">Choose workspace</a>
                </div>
              </>
            )}
          </div>
        </Notice>
      )}
      {showAccounts && <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
          <h2 id={PROVIDER_SETTINGS.instagram.id} tabIndex={-1} className="page-title flex scroll-mt-6 items-center gap-2 text-lg leading-tight sm:text-xl">
            <Instagram aria-hidden className="size-5 text-tap-ink" />Instagram accounts
          </h2>
          {/*
            A destination is ADDED by connecting.
            Nothing is typed: Instagram says which account signed in, and the
            callback lands it on the row it already has here or on a new,
            scheduled one — one source of truth for the handle.
          */}
          {isAdmin && (
            <Button
              type="button"
              size="sm"
              ref={connection.retryOpenerRef(null)}
              onClick={(event) => openConnection(null, event.currentTarget)}
              disabled={connectHeld}
            >
              {connection.loadingAction === "connect-new" ? "Checking choices..." : "Connect Instagram"}
            </Button>
          )}
        </CardHeader>
        <CardContent>
          <SettingWriteStatus write={removal} />
          {accounts.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center">
              No Instagram account connected yet. {isAdmin
                ? "Use Connect Instagram to review the permissions and source choices for this workspace."
                : "Ask an admin to connect an account."}
            </p>
          ) : (
            <div className="space-y-3">
              {accounts.map((account) => {
                const handleText = destinationHandle(account.handle);
                const stateBadge = destinationStateBadge(account.state);
                const connectControl = connectControlFor(account.credential_status);
                return (
                <div
                  key={account.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3 sm:p-4"
                >
                  <div className="min-w-0 flex-[1_1_10rem]">
                    <div className="flex items-center gap-2">
                      <p className="font-medium truncate">
                        {destinationName(account)}
                      </p>
                      {/* Unconditional. A row that renders at all states what
                          it is: a non-active value with NO badge would look
                          like a not-yet-loaded row or a thrown component
                          (#1121). */}
                      <Badge
                        variant="secondary"
                        className={TONE_CLASS[stateBadge.tone]}
                      >
                        {stateBadge.label}
                      </Badge>
                    </div>
                    {handleText && (
                      <p className="wrap-anywhere text-sm text-muted-foreground">@{handleText}</p>
                    )}
                    {/* The credential is a separate fact from the schedule
                        state above it: a destination can be scheduled and
                        never connected, which is every manual-mode row. */}
                    <p className="text-xs text-muted-foreground">
                      {destinationConnectionCaption(account.credential_status)}
                    </p>
                  </div>
                  {isAdmin && <div className="flex items-center gap-2">
                    {connectControl && (
                      <Button
                        variant={connectControl.kind === "reconnect" ? "default" : "outline"}
                        size="sm"
                        ref={connection.retryOpenerRef(account.id)}
                        onClick={(event) => openConnection(account.id, event.currentTarget)}
                        disabled={connectHeld}
                      >
                        {connection.loadingAction === `connect-${account.id}`
                          ? "Checking choices..."
                          : connectControl.label}
                        {/* The row's handle, for a list of identical buttons. */}
                        {handleText && <span className="sr-only"> @{handleText}</span>}
                      </Button>
                    )}
                      <Dialog open={removingDialogOpen === account.id} onOpenChange={(open) => setRemovingDialogOpen(open ? account.id : null)}>
                        <DialogTrigger asChild>
                          <Button
                            variant="outline"
                            className="text-alarm"
                            size="sm"
                            disabled={connectHeld || choice !== null}
                          >
                            Remove
                          </Button>
                        </DialogTrigger>
                        <DialogContent>
                          <DialogHeader>
                            <DialogTitle>Remove Account</DialogTitle>
                            <DialogDescription>
                              Remove{" "}
                              {handleText ? `@${handleText}` : "this destination"} from this
                              workspace? Its schedule stops and posts waiting for approval are cancelled.
                              This workspace loses access. To withdraw permission at Instagram,
                              the account owner must remove Storydump there. That also affects
                              other workspaces using the same Instagram account.
                            </DialogDescription>
                          </DialogHeader>
                          <DialogFooter>
                            <DialogClose asChild>
                              <Button variant="outline">Cancel</Button>
                            </DialogClose>
                            <Button
                              variant="destructive"
                              onClick={() => removeAccount(account.id)}
                              disabled={connectHeld || choice !== null}
                            >
                              {removal.sending
                                ? "Removing..."
                                : "Remove"}
                            </Button>
                          </DialogFooter>
                        </DialogContent>
                      </Dialog>
                  </div>}
                </div>
                );
              })}
            </div>
          )}

        </CardContent>
      </Card>}
      <ConnectChoiceDialog
        state={choice && canConnect(choice.target.accountId) ? choice : null}
        returnFocusTo={connection.opener}
        scheduleInPlace={openSchedule !== undefined}
        on={{
          toggle: connection.toggle,
          confirm: () => {
            if (choice && canConnect(choice.target.accountId)) void connection.continueToInstagram();
          },
          cancel: connection.cancel,
          checkSchedule: (event) => {
            if (!connection.checkScope()) {
              event.preventDefault();
              return;
            }
            connection.cancel();
            if (openSchedule && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
              event.preventDefault();
              openSchedule.open();
            }
          },
        }}
      />
    </div>
  );
}

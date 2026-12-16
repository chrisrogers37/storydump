"use client";

import { createContext, useContext, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { TONE_CLASS } from "@/components/dashboard/tone";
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
import type { Destination } from "@/lib/types";
import { useCheckSchedule } from "./settings-tabs";
import { ConnectChoiceDialog } from "./connect-choice-dialog";
import { CHECK_CONNECTION_ACCOUNTS_COPY, useAccountConnection } from "./use-account-connection";

const AccountConnectionContext = createContext<ReturnType<typeof useAccountConnection> | null>(null);

/** Radix unmounts inactive panels. Keep pending grants and return checks at Settings scope. */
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
}

export function AccountsTab({ accounts, workspaceId }: AccountsTabProps) {
  const router = useRouter();
  const [loadingAction, setLoadingAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [removingDialogOpen, setRemovingDialogOpen] = useState<string | null>(null);
  const connection = useContext(AccountConnectionContext);
  const openSchedule = useCheckSchedule();
  if (!connection) throw new Error("Missing Settings account connection scope");
  const { choice, issue } = connection;
  const connectHeld = loadingAction !== null || connection.loadingAction !== null || issue !== null;
  const showAccounts = issue === null || issue.kind === "retry";

  /**
   * Remove = the port's `disable_account`. The row
   * leaves the list; connecting the same account again brings it back.
   */
  async function removeAccount(accountId: string) {
    setError(null);
    setLoadingAction(`remove-${accountId}`);
    try {
      const result = await submitDisableAccount(workspaceId, accountId);
      if (!result.ok) {
        // The banner lives outside the dialog; close the dialog first so the
        // refusal is what the person sees, not a spinner that stopped.
        setRemovingDialogOpen(null);
        setError(disableAccountRefusalCopy(result.error, result.status));
        return;
      }
      setRemovingDialogOpen(null);
      router.refresh();
    } finally {
      setLoadingAction(null);
    }
  }

  return (
    <div className="space-y-6 pt-4">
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
                <Button type="button" size="sm" onClick={connection.retry} disabled={connection.loadingAction !== null}>
                  {issue.label}
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={connection.cancelRetry} disabled={connection.loadingAction !== null}>
                  Cancel
                </Button>
              </>
            ) : issue.kind === "checking" ? (
              <p role="status">Checking Accounts and publishing settings…</p>
            ) : issue.kind === "workspace" ? (
              <>
                <p>We can’t confirm the selected workspace. {CHECK_CONNECTION_ACCOUNTS_COPY}</p>
                <a href="/workspaces" className="underline underline-offset-2">Choose workspace</a>
              </>
            ) : (
              <>
                <p>{issue.kind === "returned" && issue.changed
                  ? "Instagram access is now active in this workspace. Open Accounts to see the current account."
                  : CHECK_CONNECTION_ACCOUNTS_COPY}</p>
                <div className="flex flex-wrap gap-3">
                  {issue.kind === "return_retry" ? (
                    <Button type="button" size="sm" onClick={connection.retry}>Retry status</Button>
                  ) : (
                    <a href={RESOLVED_IN.accounts.href} className="underline underline-offset-2"
                      onClick={(event) => { if (!connection.checkScope()) event.preventDefault(); }}>Open Accounts</a>
                  )}
                  <a href="/workspaces" className="underline underline-offset-2">Choose workspace</a>
                </div>
              </>
            )}
          </div>
        </Notice>
      )}
      {showAccounts && <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4">
          <CardTitle>Instagram accounts</CardTitle>
          {/*
            A destination is ADDED by connecting.
            Nothing is typed: Instagram says which account signed in, and the
            callback lands it on the row it already has here or on a new,
            scheduled one — one source of truth for the handle.
          */}
          <Button
            type="button"
            size="sm"
            ref={connection.retryOpenerRef(null)}
            onClick={(event) => connection.open({ workspaceId, accountId: null }, event.currentTarget)}
            disabled={connectHeld}
          >
            {connection.loadingAction === "connect-new" ? "Checking choices..." : "Connect Instagram"}
          </Button>
        </CardHeader>
        <CardContent>
          {accounts.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center">
              No Instagram account connected yet. Use Connect Instagram to review
              the permissions and source choices for this workspace.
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
                  className="flex items-center justify-between gap-4 rounded-lg border p-4"
                >
                  <div className="min-w-0 flex-1">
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
                      <p className="text-sm text-muted-foreground">@{handleText}</p>
                    )}
                    {/* The credential is a separate fact from the schedule
                        state above it: a destination can be scheduled and
                        never connected, which is every manual-mode row. */}
                    <p className="text-xs text-muted-foreground">
                      {destinationConnectionCaption(account.credential_status)}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    {connectControl && (
                      <Button
                        variant={connectControl.kind === "reconnect" ? "default" : "outline"}
                        size="sm"
                        ref={connection.retryOpenerRef(account.id)}
                        onClick={(event) => connection.open({ workspaceId, accountId: account.id }, event.currentTarget)}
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
                            variant="destructive"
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
                              disabled={loadingAction === `remove-${account.id}`}
                            >
                              {loadingAction === `remove-${account.id}`
                                ? "Removing..."
                                : "Remove"}
                            </Button>
                          </DialogFooter>
                        </DialogContent>
                      </Dialog>
                  </div>
                </div>
                );
              })}
            </div>
          )}

        </CardContent>
      </Card>}
      <ConnectChoiceDialog
        state={choice}
        returnFocusTo={connection.opener}
        on={{
          toggle: connection.toggle,
          confirm: connection.continueToInstagram,
          cancel: connection.cancel,
          checkSchedule: (event) => {
            if (!connection.checkScope()) {
              event.preventDefault();
              return;
            }
            connection.cancel();
            if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey &&
                openSchedule(RESOLVED_IN.schedule.href)) event.preventDefault();
          },
        }}
      />
    </div>
  );
}

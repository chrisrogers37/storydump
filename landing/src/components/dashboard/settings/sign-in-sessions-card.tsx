import { SignOutButton } from "@/components/auth/sign-out-button";
import { buttonVariants } from "@/components/ui/button";

/**
 * Sign out of all devices — the person's, not the workspace's.
 *
 * Every live session of this person, this browser's included, and every API
 * token that acts as them is revoked at the API
 * (`owner_connections.sign_out_counts`), so the button lands on `/login` like the
 * header's sign-out. It is the same
 * `SignOutButton` — a button that POSTs, never a link
 * (`signout-never-a-link-contract.test.ts`) — with `everywhere` set.
 *
 * The copy says what happens and nothing more: there is no list of devices
 * here, because the API does not record which device holds which session.
 */
export function SignInSessions() {
  return (
    <details>
      <summary className="cursor-pointer font-medium">Signed-in devices</summary>
      <div className="mt-3 space-y-3">
        <p className="text-sm text-muted-foreground">
          Signed in on a shared computer, or a phone you no longer have? This
          signs you out of Storydump on every device and browser, including
          this one. A linked Telegram account stays linked until you unlink it
          in Settings › Connections.
        </p>
        <p className="text-sm text-muted-foreground">
          This also revokes your personal API tokens and stops your read
          connections across all workspaces. Scripts and agents using your
          tokens will need new ones. Workspace service identities keep working.
        </p>
        <SignOutButton everywhere className={buttonVariants({ variant: "outline" })}>
          Sign out of all devices
        </SignOutButton>
      </div>
    </details>
  );
}

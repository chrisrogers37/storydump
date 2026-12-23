import Link from "next/link";
import { SIGNED_UP, STUCK, WAITLIST_HREF } from "../content";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/design/page-header";
import { Screen } from "@/design/screen";
import { noindexMetadata } from "@/lib/seo";

export const metadata = { title: "Verify your email", ...noindexMetadata };

export default async function MailboxPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string }>;
}) {
  const { error } = await searchParams;
  if (error === "unavailable") {
    return (
      <Screen>
        <PageHeader
          title="Email verification is pending"
          description="We couldn’t send a verification code. You can continue using your account and verify your email later to accept an invitation."
        />
        <a href="/welcome?continue=account" className="underline">Continue to Storydump</a>
        <a href="/auth/google?verify=mailbox" className="underline">Try email verification again</a>
      </Screen>
    );
  }
  return (
    <Screen>
      <PageHeader
        title="Check your email"
        description="If your account is eligible, we’ll email an eight-digit code to your Google account’s address. The code expires in 10 minutes."
      />
      <Card className="p-6">
        <form action="/auth/google/mailbox" method="post" className="space-y-4">
          <Label htmlFor="code">Verification code</Label>
          <Input
            id="code"
            name="code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]{8}"
            maxLength={8}
            required
          />
          {error === "code" && (
            <p role="alert" className="text-sm text-destructive">
              That code could not be verified. Enter the latest code in the browser where you started signing in.
            </p>
          )}
          <Button type="submit" className="w-full">Verify email</Button>
        </form>
      </Card>
      <p className="text-sm text-muted-foreground">
        No email after a few minutes, not even in spam? This address may not have a spot, or your link may no longer work.<br />
        Did the link come to another address? <Link href="/login" className="underline">Sign in</Link> with that one.<br />
        {SIGNED_UP}<br />
        New here? <a href={WAITLIST_HREF} className="underline">Join the waitlist</a>.<br />
        {STUCK.lead}<a href={STUCK.href} className="underline">{STUCK.link}</a>{STUCK.tail}
      </p>
      <p className="text-sm text-muted-foreground">
        If your code has expired, reopen your invitation or sign-up link. For a regular sign-in,{" "}
        <a href="/auth/google?verify=mailbox" className="underline">request a new code</a>.
      </p>
    </Screen>
  );
}
